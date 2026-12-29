// SPDX-License-Identifier: Apache-2.0
/** Widgets of Many2one and Many2many fields, on the component library. The lines of One2many
 * fields open in forms and boards: their widget is with the views (`@modora/views`). */

import { t } from "@modora/i18n";
import { call } from "@modora/core";
import {
  Avatar,
  Combobox,
  type ComboExtra,
  type ComboOption,
  ExternalIcon,
  IconButton,
  PencilIcon,
  PlusIcon,
  SearchIcon,
  TagInput,
  tone,
} from "@modora/ui";
import { labelOf } from "./basic";
import { type NamedRecord, useRecordServices } from "./services";
import type { FieldProps, Row } from "./types";

type Pair = [number, string];

/** How many matches a search while typing shows; "Search more…" finds the rest. */
const LIMIT = 8;

/** The picture of a record when the node names its image field (`options.image`), so no
 * address is asked for that has no picture behind it. */
function pictureOf(model: string, id: number, attrs: Record<string, any>): string | null {
  const image = attrs.options?.image;
  return typeof image === "string" && image ? `/web/content/${model}/${id}/${image}` : null;
}

/** Matches for `text` with `name_search` (as before: one call per search). */
async function search(model: string, text: string, domain: unknown[], context: Record<string, unknown>, exclude: number[] = []) {
  const found = await call<Pair[]>(model, "name_search", {
    kwargs: { name: text, domain, limit: LIMIT + exclude.length },
    context,
  });
  return found.filter(([id]) => !exclude.includes(id)).slice(0, LIMIT);
}

/** The rows after the matches: create the typed text, create and edit it, search more. */
function useExtras(
  props: FieldProps,
  pick: (records: NamedRecord[]) => void,
  options: { multiple?: boolean; exclude?: number[] } = {},
) {
  const services = useRecordServices();
  const { field, attrs, domain, context } = props;
  const model = field.relation ?? "";
  const label = labelOf(props);
  const noCreate = Boolean(attrs.options?.no_create);
  return (text: string, matches: ComboOption[]): ComboExtra[] => {
    const typed = text.trim();
    const extras: ComboExtra[] = [];
    const exact = matches.some((option) => option.label.toLowerCase() === typed.toLowerCase());
    if (typed && !noCreate && !attrs.options?.no_quick_create && !exact) {
      extras.push({
        key: "create",
        label: t("Create \"{typed}\"", { typed }),
        icon: PlusIcon,
        onSelect: async () => {
          const [id, name] = await call<Pair>(model, "name_create", { args: [typed], context });
          pick([{ id, display_name: name }]);
        },
      });
    }
    if (services && !noCreate) {
      extras.push({
        key: "create-edit",
        label: typed ? t("Create and edit \"{typed}\"…", { typed }) : t("Create and edit…"),
        icon: PencilIcon,
        onSelect: async () => {
          const created = await services.editRecord(model, null, { name: typed, title: `New: ${label}`, context });
          if (created) pick([created]);
        },
      });
    }
    if (services && matches.length >= LIMIT) {
      extras.push({
        key: "search",
        label: t("Search more…"),
        icon: SearchIcon,
        onSelect: async () => {
          const picked = await services.searchRecords(model, {
            title: `Search: ${label}`,
            text: typed,
            domain,
            multiple: options.multiple,
            exclude: options.exclude,
            context,
          });
          if (picked.length) pick(picked);
        },
      });
    }
    return extras;
  };
}

export function Many2oneField(props: FieldProps) {
  const { value, readonly, onChange, field, attrs, domain, context, name, invalid, mode } = props;
  const services = useRecordServices();
  const model = field.relation ?? "";
  const label = labelOf(props);
  const text = value ? String(value.display_name ?? "") : "";
  const avatar = attrs.widget === "many2one_avatar";
  const canOpen = Boolean(services && value?.id && !attrs.options?.no_open);
  const extras = useExtras(props, ([record]) => onChange(record));
  const face = value?.id && avatar ? <Avatar name={text} src={pictureOf(model, value.id, attrs)} size={24} /> : null;

  if (readonly) {
    if (!value) return <span className={mode === "form" ? "md-readout md-readout-field" : "md-readout"} />;
    const content = (
      <>
        {face}
        <span className="md-readout-text">{text}</span>
      </>
    );
    // a form opens the record; lists and cards open their own row instead
    if (canOpen && mode === "form") {
      return (
        <button type="button" className="md-readout md-readout-field md-readout-link md-relation-link" onClick={() => services?.openRecord(model, value.id)}>
          {content}
        </button>
      );
    }
    return <span className={`md-readout md-relation-link${mode === "form" ? " md-readout-field" : ""}`}>{content}</span>;
  }
  return (
    <Combobox
      name={name}
      label={label}
      value={text}
      placeholder={attrs.placeholder}
      invalid={invalid}
      load={async (typed) =>
        (await search(model, typed, domain, context)).map(([id, display]) => ({
          key: id,
          label: display,
          avatar: avatar ? { name: display, src: pictureOf(model, id, attrs) } : undefined,
        }))
      }
      extras={extras}
      onSelect={(option) => onChange(option ? { id: Number(option.key), display_name: option.label } : null)}
      suffix={
        canOpen ? (
          <IconButton
            icon={ExternalIcon}
            label={t("Open {text}", { text })}
            className="md-combobox-open"
            onClick={async () => {
              // edited in a dialog, so the edits of this form stay
              const saved = await services?.editRecord(model, value.id, { title: text, context });
              if (saved && saved.display_name !== text) onChange(saved);
            }}
          />
        ) : null
      }
    />
  );
}

/** Many2many as coloured tags (`options.color_field` names the comodel's colour, an index
 * of the tag tones) with a search to add more. */
export function Many2manyTagsField(props: FieldProps) {
  const { value, readonly, onChange, field, attrs, domain, context, name, invalid } = props;
  const model = field.relation ?? "";
  const tags: Row[] = (Array.isArray(value) ? value : []).filter((tag: Row) => tag && typeof tag === "object");
  const colour: string | undefined = attrs.options?.color_field;
  const ids = tags.map((tag) => tag.id);
  const add = (records: NamedRecord[]) => {
    const fresh = records.filter((record) => !ids.includes(record.id));
    if (fresh.length) onChange([...tags, ...fresh.map((record) => ({ id: record.id, display_name: record.display_name }))]);
  };
  const extras = useExtras(props, add, { multiple: true, exclude: ids });
  return (
    <TagInput
      name={name}
      label={labelOf(props)}
      readOnly={readonly}
      invalid={invalid}
      placeholder={attrs.placeholder}
      tags={tags.map((tag) => ({ key: tag.id, label: String(tag.display_name ?? ""), tone: colour ? tone(Number(tag[colour] ?? 0)) : undefined }))}
      load={async (typed) => (await search(model, typed, domain, context, ids)).map(([id, display]) => ({ key: id, label: display }))}
      extras={extras}
      onAdd={(option) => add([{ id: Number(option.key), display_name: option.label }])}
      onRemove={(key) => onChange(tags.filter((tag) => tag.id !== key))}
    />
  );
}

/** Values as expressions see them: Many2one → id or false, x2many → ids. */
export function normalize(values: Record<string, unknown>): Record<string, unknown> {
  const result: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(values)) {
    if (key.startsWith("__")) continue;
    if (Array.isArray(value)) {
      result[key] = value
        .filter((item) => !(item && typeof item === "object" && (item as Row).__state === "removed"))
        .map((item) => (item && typeof item === "object" ? ((item as Row).id ?? 0) : item));
    } else if (value && typeof value === "object" && "id" in (value as object)) {
      result[key] = (value as { id: number }).id;
    } else {
      result[key] = value ?? false;
    }
  }
  return result;
}
