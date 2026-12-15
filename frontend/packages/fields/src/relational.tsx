// SPDX-License-Identifier: Apache-2.0
/** Widgets of Many2one, Many2many and One2many fields, on the component library. */

import { type ArchNode, call, registry } from "@modora/core";
import { evalFlag, type Scope } from "@modora/expr";
import {
  Avatar,
  Combobox,
  type ComboExtra,
  type ComboOption,
  ExternalIcon,
  IconButton,
  PencilIcon,
  PlusIcon,
  RecordTable,
  SearchIcon,
  TagInput,
  tone,
} from "@modora/ui";
import { type ComponentType, useRef } from "react";
import { labelOf } from "./basic";
import { formatValue } from "./format";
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
        label: `Create "${typed}"`,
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
        label: typed ? `Create and edit "${typed}"…` : "Create and edit…",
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
        label: "Search more…",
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
            label={`Open ${text}`}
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

let newKey = 0;

function columnsOf(list: ArchNode | undefined): ArchNode[] {
  return (list?.children ?? []).filter((node) => node.tag === "field");
}

/** Default values of a new line (`default_get` of the comodel), Many2one values with names. */
async function lineDefaults(
  model: string,
  fields: Record<string, { type: string; relation?: string }>,
  names: string[],
  context: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  if (!model || !names.length) return {};
  const values = await call<Record<string, unknown>>(model, "default_get", { args: [names], context });
  const result: Record<string, unknown> = {};
  for (const [name, value] of Object.entries(values ?? {})) {
    const info = fields[name];
    if (!info || info.type.endsWith("2many") || value === null || value === undefined) continue;
    if (info.type === "many2one") {
      if (typeof value !== "number" || !info.relation) continue;
      const [found] = await call<{ id: number; display_name: string }[]>(info.relation, "read", {
        ids: [value],
        args: [["display_name"]],
      });
      if (found) result[name] = { id: found.id, display_name: found.display_name };
    } else {
      result[name] = value;
    }
  }
  return result;
}

/** One2many (or a Many2many without the tags widget) as an editable table of its list
 * subview: rows are added, edited in place, removed and, with a `handle` column, moved by
 * dragging or with the keyboard; saved as commands. */
export function X2manyListField(props: FieldProps) {
  const { value, readonly, onChange, field, models, subviews, record, name, mode, context } = props;
  const rows: Row[] = (Array.isArray(value) ? value : []).filter((row: Row) => row && typeof row === "object");
  const latest = useRef(rows);
  latest.current = rows;
  const fields = models[field.relation ?? ""] ?? {};
  const list = subviews.list;
  const columns = columnsOf(list).filter(
    (node) => fields[node.attrs.name] && !evalFlag(node.attrs.column_invisible, record.scope),
  );
  if (mode !== "form") return <span className="md-readout">{formatValue(field, value)}</span>;
  if (!list) {
    return <span className="md-readout md-readout-field">{rows.filter((r) => r.__state !== "removed").length} records</span>;
  }
  const label = labelOf(props);
  const handle = columns.find((column) => column.attrs.widget === "handle")?.attrs.name as string | undefined;
  const shown = columns.filter((column) => column.attrs.widget !== "handle");
  const editable = !readonly;
  const changed = (row: Row, changes: Record<string, unknown>): Row => ({
    ...row,
    ...changes,
    __state: row.__state === "new" ? "new" : "changed",
  });
  const update = (row: Row, changes: Record<string, unknown>) =>
    onChange(rows.map((r) => (r === row ? changed(r, changes) : r)));
  const remove = (row: Row) =>
    onChange(
      row.__state === "new" ? rows.filter((r) => r !== row) : rows.map((r) => (r === row ? { ...r, __state: "removed" } : r)),
    );
  const visible = rows.filter((row) => row.__state !== "removed");
  /** Moves a line: the visible lines get ascending sequence numbers, only the changed ones
   * are written. */
  const move = (from: number, to: number) => {
    if (!handle) return;
    const order = [...visible];
    const [moved] = order.splice(from, 1);
    order.splice(to, 0, moved);
    const base = Math.min(...order.map((row) => (typeof row[handle] === "number" ? row[handle] : 0)), 0);
    const renumbered = new Map(order.map((row, i) => [row, base + i + 1]));
    const removed = rows.filter((row) => row.__state === "removed");
    onChange([
      ...order.map((row) => (row[handle] === renumbered.get(row) ? row : changed(row, { [handle]: renumbered.get(row) }))),
      ...removed,
    ]);
  };
  const add = () => {
    const key = `new_${++newKey}`;
    const blank: Row = { id: 0, __key: key, __state: "new" };
    for (const column of columns) {
      const info = fields[column.attrs.name];
      blank[column.attrs.name] = info.type.endsWith("2many") ? [] : info.type === "boolean" ? false : null;
    }
    if (handle) {
      const last = Math.max(0, ...visible.map((row) => (typeof row[handle] === "number" ? row[handle] : 0)));
      blank[handle] = last + 1;
    }
    onChange([...rows, blank]);
    // then the comodel's defaults, for the cells still empty
    lineDefaults(field.relation ?? "", fields, Object.keys(blank).filter((n) => !n.startsWith("__") && n !== "id"), context)
      .then((defaults) => {
        if (!Object.keys(defaults).length) return;
        onChange(
          latest.current.map((row) => {
            if (row.__key !== key) return row;
            const filled = { ...row };
            for (const [fieldName, fieldValue] of Object.entries(defaults)) {
              if (filled[fieldName] === null || filled[fieldName] === undefined) filled[fieldName] = fieldValue;
            }
            return filled;
          }),
        );
      })
      .catch(() => undefined);
  };
  const parent = record.scope.values ?? {};
  return (
    <div data-field={name}>
      <RecordTable<Row>
        label={label}
        rows={visible}
        rowKey={(row) => row.id || (row.__key as string)}
        rowName="line"
        readOnly={!editable}
        onMove={editable && handle ? move : undefined}
        onRemove={editable ? (row) => remove(row) : undefined}
        onAdd={editable ? add : undefined}
        addLabel="Add a line"
        columns={shown.map((column) => {
          const info = fields[column.attrs.name];
          const numeric = ["integer", "float", "monetary"].includes(info.type);
          return {
            key: column.attrs.name,
            header: column.attrs.string ?? info.string,
            align: numeric ? "end" : "start",
            cell: (row: Row) => {
              const scope: Scope = { ...record.scope, values: normalize(row), parent };
              if (evalFlag(column.attrs.invisible, scope)) return null;
              const cellReadonly = !editable || info.readonly || evalFlag(column.attrs.readonly, scope);
              const Widget = (registry.fields.get(column.attrs.widget) ??
                registry.fields.get(info.type) ??
                registry.fields.get("char")) as ComponentType<FieldProps>;
              return (
                <Widget
                  {...props}
                  name={column.attrs.name}
                  value={row[column.attrs.name]}
                  field={info}
                  attrs={column.attrs}
                  readonly={cellReadonly}
                  required={info.required}
                  invalid={false}
                  mode="list"
                  record={{ model: field.relation ?? "", id: row.id || null, values: row, scope }}
                  subviews={{}}
                  domain={[]}
                  context={{}}
                  onChange={(next: unknown) => update(row, { [column.attrs.name]: next })}
                />
              );
            },
          };
        })}
      />
    </div>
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
