// SPDX-License-Identifier: Apache-2.0
/** Widgets of Many2one, Many2many and One2many fields. */

import { type ArchNode, call, registry } from "@modora/core";
import { evalFlag, type Scope } from "@modora/expr";
import { type ComponentType, useEffect, useId, useRef, useState } from "react";
import { formatValue } from "./format";
import type { FieldProps, Row } from "./types";

type Pair = [number, string];

/** `name_search` suggestions for `text`, debounced. */
function useSuggestions(model: string | undefined, text: string, open: boolean, domain: unknown[]) {
  const [items, setItems] = useState<Pair[]>([]);
  const key = JSON.stringify(domain);
  useEffect(() => {
    if (!open || !model) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      call<Pair[]>(model, "name_search", { kwargs: { name: text, domain: JSON.parse(key), limit: 8 } })
        .then((result) => {
          if (!cancelled) setItems(result);
        })
        .catch(() => setItems([]));
    }, 150);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [model, text, open, key]);
  return items;
}

function Autocomplete({
  model,
  label,
  initial,
  domain,
  exclude = [],
  onPick,
  placeholder,
}: {
  model: string | undefined;
  label: string;
  initial: string;
  domain: unknown[];
  exclude?: number[];
  onPick: (item: Pair | null) => void;
  placeholder?: string;
}) {
  const [text, setText] = useState(initial);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const listId = useId();
  useEffect(() => setText(initial), [initial]);
  const items = useSuggestions(model, text === initial ? "" : text, open, domain).filter(
    ([id]) => !exclude.includes(id),
  );
  const pick = (item: Pair | null) => {
    setOpen(false);
    onPick(item);
  };
  return (
    <div className="md-autocomplete">
      <input
        className="md-input"
        role="combobox"
        aria-label={label}
        aria-expanded={open}
        aria-controls={listId}
        placeholder={placeholder}
        value={text}
        onFocus={() => setOpen(true)}
        onChange={(event) => {
          setText(event.target.value);
          setActive(0);
          setOpen(true);
        }}
        onBlur={() =>
          setTimeout(() => {
            setOpen(false);
            if (!text) onPick(null);
            else setText(initial);
          }, 150)
        }
        onKeyDown={(event) => {
          if (event.key === "ArrowDown") setActive((i) => Math.min(i + 1, items.length - 1));
          else if (event.key === "ArrowUp") setActive((i) => Math.max(i - 1, 0));
          else if (event.key === "Enter" && open && items[active]) {
            event.preventDefault();
            pick(items[active]);
          } else if (event.key === "Escape") setOpen(false);
        }}
      />
      {open && items.length > 0 ? (
        <ul className="md-dropdown" id={listId} role="listbox">
          {items.map((item, i) => (
            <li
              key={item[0]}
              role="option"
              aria-selected={i === active}
              className={i === active ? "md-active" : undefined}
              onMouseDown={(event) => {
                event.preventDefault();
                pick(item);
              }}
            >
              {item[1]}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

export function Many2oneField({ value, readonly, onChange, field, attrs, domain }: FieldProps) {
  const text = value ? String(value.display_name ?? "") : "";
  if (readonly) return <span className="md-value">{text}</span>;
  return (
    <Autocomplete
      model={field.relation}
      label={attrs.string ?? field.string}
      initial={text}
      domain={domain}
      placeholder={attrs.placeholder}
      onPick={(item) => onChange(item ? { id: item[0], display_name: item[1] } : null)}
    />
  );
}

/** Many2many as removable tags with an autocomplete to add more. */
export function Many2manyTagsField({ value, readonly, onChange, field, attrs, domain }: FieldProps) {
  const tags: Row[] = (Array.isArray(value) ? value : []).filter(
    (tag: Row) => tag && typeof tag === "object",
  );
  return (
    <div className="md-tags">
      {tags.map((tag) => (
        <span key={tag.id} className="md-tag">
          {tag.display_name}
          {readonly ? null : (
            <button
              type="button"
              aria-label={`Remove ${tag.display_name}`}
              onClick={() => onChange(tags.filter((t) => t.id !== tag.id))}
            >
              ×
            </button>
          )}
        </span>
      ))}
      {readonly ? null : (
        <Autocomplete
          model={field.relation}
          label={attrs.string ?? field.string}
          initial=""
          domain={domain}
          exclude={tags.map((tag) => tag.id)}
          placeholder="Add…"
          onPick={(item) => {
            if (item) onChange([...tags, { id: item[0], display_name: item[1] }]);
          }}
        />
      )}
    </div>
  );
}

let newKey = 0;

function columnsOf(list: ArchNode | undefined): ArchNode[] {
  return (list?.children ?? []).filter((node) => node.tag === "field");
}

/** One2many (or a Many2many without the tags widget) as an editable table of its list
 * subview: rows are added, edited in place and removed, then saved as commands. */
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

export function X2manyListField(props: FieldProps) {
  const { value, readonly, onChange, field, models, subviews, record, name, mode, context } = props;
  const rows: Row[] = (Array.isArray(value) ? value : []).filter(
    (row: Row) => row && typeof row === "object",
  );
  const latest = useRef(rows);
  latest.current = rows;
  const fields = models[field.relation ?? ""] ?? {};
  const list = subviews.list;
  const columns = columnsOf(list).filter((node) => fields[node.attrs.name]);
  if (mode !== "form") return <span className="md-value">{formatValue(field, value)}</span>;
  if (!list) {
    return <span className="md-value">{rows.filter((r) => r.__state !== "removed").length} records</span>;
  }
  const update = (row: Row, changes: Record<string, unknown>) =>
    onChange(
      rows.map((r) =>
        r === row ? { ...r, ...changes, __state: r.__state === "new" ? "new" : "changed" } : r,
      ),
    );
  const remove = (row: Row) =>
    onChange(
      row.__state === "new"
        ? rows.filter((r) => r !== row)
        : rows.map((r) => (r === row ? { ...r, __state: "removed" } : r)),
    );
  const add = () => {
    const key = `new_${++newKey}`;
    const blank: Row = { id: 0, __key: key, __state: "new" };
    for (const column of columns) {
      const info = fields[column.attrs.name];
      blank[column.attrs.name] = info.type.endsWith("2many") ? [] : info.type === "boolean" ? false : null;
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
            for (const [field, value] of Object.entries(defaults)) {
              if (filled[field] === null || filled[field] === undefined) filled[field] = value;
            }
            return filled;
          }),
        );
      })
      .catch(() => undefined);
  };
  const parent = record.scope.values ?? {};
  const visible = rows.filter((row) => row.__state !== "removed");
  const editable = !readonly;
  return (
    <div className="md-x2many">
      <table className="md-table md-subtable">
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.attrs.name}>{column.attrs.string ?? fields[column.attrs.name].string}</th>
            ))}
            {editable ? <th aria-label="Actions" /> : null}
          </tr>
        </thead>
        <tbody>
          {visible.map((row, index) => {
            const scope: Scope = { ...record.scope, values: normalize(row), parent };
            return (
              <tr key={row.id || row.__key} data-row={index}>
                {columns.map((column) => {
                  const info = fields[column.attrs.name];
                  const cellReadonly =
                    !editable || info.readonly || evalFlag(column.attrs.readonly, scope);
                  const Widget = (registry.fields.get(column.attrs.widget) ??
                    registry.fields.get(info.type) ??
                    registry.fields.get("char")) as ComponentType<FieldProps>;
                  if (evalFlag(column.attrs.column_invisible, record.scope)) return null;
                  return (
                    <td key={column.attrs.name}>
                      {evalFlag(column.attrs.invisible, scope) ? null : (
                        <Widget
                          {...props}
                          name={column.attrs.name}
                          value={row[column.attrs.name]}
                          field={info}
                          attrs={column.attrs}
                          readonly={cellReadonly}
                          required={info.required}
                          mode="form"
                          record={{ model: field.relation ?? "", id: row.id || null, values: row, scope }}
                          subviews={{}}
                          domain={[]}
                          context={{}}
                          onChange={(next: unknown) => update(row, { [column.attrs.name]: next })}
                        />
                      )}
                    </td>
                  );
                })}
                {editable ? (
                  <td className="md-row-actions">
                    <button type="button" aria-label={`Delete line ${index + 1}`} onClick={() => remove(row)}>
                      ×
                    </button>
                  </td>
                ) : null}
              </tr>
            );
          })}
        </tbody>
      </table>
      {editable ? (
        <button type="button" className="md-link" onClick={add} data-field={name}>
          Add a line
        </button>
      ) : null}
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
