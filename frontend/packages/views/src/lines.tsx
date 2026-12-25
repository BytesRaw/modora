// SPDX-License-Identifier: Apache-2.0
/** The lines of a record: One2many fields, and Many2many fields that show a list (ARCHITECTURE
 * §10). Lines are edited in place (`editable`) or in their form, added, removed and moved; all
 * of it stays in the form of the record, which saves its lines with itself. */

import { type ArchNode, type Fields, registry, useSession, today } from "@modora/core";
import { evalFlag, type Scope } from "@modora/expr";
import { type FieldProps, formatValue, type LineParent, normalize, type Row, widgetFor } from "@modora/fields";
import { RecordTable } from "@modora/ui";
import { type ComponentType, type SyntheticEvent, useMemo, useRef, useState } from "react";
import { fieldNodes, readSpec, type Spec, unsavedValues, writeValues } from "./arch";
import { type LineAnswer, LineDialog } from "./line";
import { changedRow, editedNames, sameLine } from "./line-record";
import { askChange, blanks, onchangeNames, type Values } from "./record";

let newKey = 0;

const NO_FORM: ArchNode = { tag: "form", attrs: {}, children: [] };

/** The form of lines whose model has none: a group of the list's columns. */
export function formOfList(list: ArchNode): ArchNode {
  const columns = fieldNodes(list).filter((node) => node.attrs.widget !== "handle" && node.attrs.column_invisible !== true);
  const group: ArchNode = { tag: "group", attrs: {}, children: columns };
  return { tag: "form", attrs: {}, children: [{ tag: "sheet", attrs: {}, children: [group] }] };
}

/** The lines of a field and what can be done to them. */
export interface Lines {
  model: string;
  fields: Fields;
  /** Those shown: a removed one is kept aside until the record is saved. */
  rows: Row[];
  spec: Spec;
  handle?: string;
  scope: (row: Row) => Scope;
  update: (row: Row, changes: Values) => void;
  remove: (row: Row) => void;
  move: (from: number, to: number) => void;
  /** Adds an empty line, with its defaults. */
  add: () => void;
  /** A line that is not among the others yet, for its form. */
  blank: () => Row;
  /** Puts a line in the place it has, or after the others. */
  put: (row: Row) => void;
  /** The record of the lines as `onchange` takes it, when `row` is the one that changes. */
  parentFor: (row: Row) => LineParent | undefined;
}

function useLines(props: FieldProps, list: ArchNode | undefined): Lines {
  const { value, onChange, field, models, record, name, context } = props;
  const model = field.relation ?? "";
  const fields = models[model] ?? NO_FIELDS;
  const session = useSession();
  const all: Row[] = (Array.isArray(value) ? value : []).filter((row: Row) => row && typeof row === "object");
  // edits follow each other faster than renders: each starts from the last
  const latest = useRef(all);
  latest.current = all;
  const spec = useMemo(() => (list ? readSpec(list, fields, models) : {}), [list, fields, models]);
  const names = onchangeNames(spec, fields);
  const handle = useMemo(() => (list ? fieldNodes(list) : []).find((node) => node.attrs.widget === "handle" && fields[node.attrs.name])?.attrs.name as string | undefined, [list, fields]);
  const edits = useRef(new Map<string, number>()); // "line field" → the count of its last edit
  const count = useRef(0);
  const visible = all.filter((row) => row.__state !== "removed");
  const parentValues = record.scope.values ?? {};

  const set = (rows: Row[]) => {
    latest.current = rows;
    onChange(rows);
  };
  const parentFor = (row: Row): LineParent | undefined => {
    const own = models[record.model];
    if (!field.relation_field || !own) return undefined;
    // a line that exists takes its place among the others; a new one joins them
    const others = { ...record.values, [name]: latest.current.filter((other) => other.id || !sameLine(other, row)) };
    const values = unsavedValues(record.id, others, Object.keys(record.values).filter((n) => own[n]?.type !== "binary"), own, models);
    return { field: field.relation_field, id: record.id, values, ...(record.link?.parent ? { parent: record.link.parent } : {}) };
  };
  const key = (row: Row, column: string) => `${row.id || row.__key} ${column}`;

  /** Asks what a change of `row` (or being new) brings with it, and enters it. */
  const follow = (row: Row, changed: string[]) => {
    const started = count.current;
    const given = changed.length ? unsavedValues(row.id || null, row, names, fields, models, changed[0]) : writeValues(row, editedNames(row, fields), fields, models);
    const line = { model, id: row.id || null, fields, models, spec, context, parent: parentFor(row) };
    const work = askChange(line, given, changed, changed.length ? row : {}).then((found) => {
      const now = latest.current.find((other) => sameLine(other, row));
      if (!now || now.__state === "removed") return;
      for (const column of Object.keys(found)) {
        if (changed.includes(column) || column === handle || (edits.current.get(key(row, column)) ?? 0) > started) delete found[column];
      }
      if (Object.keys(found).length) set(latest.current.map((other) => (other === now ? changedRow(now, found) : other)));
    });
    // a line that is not complete yet may be refused: saving it says so
    if (record.link) record.link.pending(work);
    else void work.catch(() => undefined);
  };
  const blank = (): Row => {
    const row: Row = { id: 0, __key: `new_${++newKey}`, __state: "new", __changes: [] };
    if (handle) {
      row[handle] = Math.max(0, ...latest.current.filter((other) => other.__state !== "removed").map((other) => (typeof other[handle] === "number" ? other[handle] : 0))) + 1;
      row.__changes = [handle];
    }
    return row;
  };
  return {
    model,
    fields,
    rows: visible,
    spec,
    handle,
    parentFor,
    blank,
    scope: (row) => ({ ...record.scope, values: normalize(row), parent: parentValues, uid: session.uid, today: today(session.tz) }),
    update: (row, changes) => {
      const now = latest.current.find((other) => sameLine(other, row));
      if (!now) return;
      const next = changedRow(now, changes);
      count.current += 1;
      for (const column of Object.keys(changes)) edits.current.set(key(row, column), count.current);
      set(latest.current.map((other) => (other === now ? next : other)));
      const asks = Object.keys(changes).filter((column) => fields[column]?.on_change);
      if (asks.length) follow(next, asks);
    },
    remove: (row) =>
      set(
        row.__state === "new"
          ? latest.current.filter((other) => !sameLine(other, row))
          : latest.current.map((other) => (sameLine(other, row) ? { ...other, __state: "removed" as const } : other)),
      ),
    /** The visible lines get ascending sequence numbers, only the changed ones are written. */
    move: (from, to) => {
      if (!handle) return;
      const order = [...visible];
      const [moved] = order.splice(from, 1);
      order.splice(to, 0, moved);
      const base = Math.min(...order.map((row) => (typeof row[handle] === "number" ? row[handle] : 0)), 0);
      set([...order.map((row, i) => (row[handle] === base + i + 1 ? row : changedRow(row, { [handle]: base + i + 1 }))), ...latest.current.filter((row) => row.__state === "removed")]);
    },
    add: () => {
      const row = blank();
      for (const [column, empty] of Object.entries(blanks({}, Object.keys(spec), fields))) {
        // null, not false: a required column left so takes the server's default
        if (!(column in row)) row[column] = empty === false && fields[column]?.type !== "boolean" ? null : empty;
      }
      set([...latest.current, row]);
      follow(row, []);
    },
    put: (row) => set(latest.current.some((other) => sameLine(other, row)) ? latest.current.map((other) => (sameLine(other, row) ? row : other)) : [...latest.current, row]),
  };
}

const NO_FIELDS: Fields = {};

const stop = (event: SyntheticEvent) => event.stopPropagation();

export function LinesField(props: FieldProps) {
  const { value, field, readonly, subviews, record, name, mode, context, models } = props;
  const { list } = subviews;
  const lines = useLines(props, list);
  const [opened, setOpened] = useState<Row | null>(null);
  const form = useMemo(() => subviews.form ?? (list ? formOfList(list) : NO_FORM), [subviews.form, list]);
  if (mode !== "form") return <span className="md-readout">{formatValue(field, value)}</span>;
  if (!list) return <span className="md-readout md-readout-field">{lines.rows.length} records</span>;

  const label = String(props.attrs.string ?? field.string ?? name);
  const inPlace = Boolean(list.attrs.editable);
  const may = (what: "create" | "edit" | "delete") => !readonly && list.attrs[what] !== false;
  const columns = fieldNodes(list).filter((node) => lines.fields[node.attrs.name] && node.attrs.widget !== "handle" && !evalFlag(node.attrs.column_invisible, record.scope));
  const answer = (given: LineAnswer) => {
    const row = opened;
    setOpened(null);
    if (!row) return;
    if ("remove" in given) lines.remove(row);
    else if ("reload" in given) {
      void record.link?.reload();
      if (given.action) record.link?.onAction?.(given.action);
    } else {
      if (given.row !== row) lines.put(given.row);
      if (given.another) setOpened(lines.blank());
    }
  };
  return (
    <div data-field={name}>
      <RecordTable<Row>
        label={label}
        rows={lines.rows}
        rowKey={(row) => row.id || (row.__key as string)}
        rowName="line"
        readOnly={readonly}
        onMove={may("edit") && lines.handle ? lines.move : undefined}
        onRemove={may("delete") ? lines.remove : undefined}
        // edited in place: the form is worth a button when it is another than the list's columns
        onOpen={inPlace && !subviews.form ? undefined : setOpened}
        openRow={!inPlace || !may("edit")}
        onAdd={may("create") ? (inPlace ? lines.add : () => setOpened(lines.blank())) : undefined}
        addLabel="Add a line"
        columns={columns.map((column) => {
          const info = lines.fields[column.attrs.name];
          return {
            key: column.attrs.name,
            header: column.attrs.string ?? info.string,
            align: ["integer", "float", "monetary"].includes(info.type) ? "end" : "start",
            cell: (row: Row) => <LineCell node={column} row={row} lines={lines} field={props} editable={inPlace && may("edit")} />,
          };
        })}
      />
      {opened ? (
        // events of the dialog's form are not those of the form around the lines
        <div className="md-contents" onSubmit={stop} onInput={stop} onBlur={stop} onKeyDown={stop}>
          <LineDialog
            key={opened.__key ?? opened.id}
            model={lines.model}
            row={opened}
            label={label}
            arch={form}
            fields={lines.fields}
            models={models}
            context={context}
            shown={lines.spec}
            parent={lines.parentFor(opened)}
            parentValues={record.scope.values ?? {}}
            readonly={!(opened.__state === "new" ? may("create") || may("edit") : may("edit")) || (form.attrs.edit === false && Boolean(opened.id))}
            removable={may("delete") && lines.rows.some((row) => sameLine(row, opened))}
            onAnswer={answer}
            onClose={() => setOpened(null)}
          />
        </div>
      ) : null}
    </div>
  );
}

/** One field of a line, in a column of the list. */
function LineCell({ node, row, lines, field, editable }: { node: ArchNode; row: Row; lines: Lines; field: FieldProps; editable: boolean }) {
  const { attrs } = node;
  const scope = lines.scope(row);
  if (evalFlag(attrs.invisible, scope)) return null;
  const info = lines.fields[attrs.name];
  const Widget = widgetFor(attrs.widget, info.type) as ComponentType<FieldProps>;
  return (
    <Widget
      {...field}
      name={attrs.name}
      value={row[attrs.name]}
      field={info}
      attrs={attrs}
      readonly={!editable || info.readonly || evalFlag(attrs.readonly, scope)}
      required={info.required}
      invalid={false}
      mode="list"
      record={{ model: lines.model, id: row.id || null, values: row, scope }}
      subviews={{}}
      domain={[]}
      context={{}}
      onChange={(next: unknown) => lines.update(row, { [attrs.name]: next })}
    />
  );
}

registry.fields.add("one2many", LinesField);
registry.fields.add("many2many_list", LinesField);
