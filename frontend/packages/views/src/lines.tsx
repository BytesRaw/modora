// SPDX-License-Identifier: Apache-2.0
/** The lines of a record: One2many fields, and Many2many fields that show a list (ARCHITECTURE
 * §10). Lines are edited in place (`editable`) or in their form, added, removed and moved; all
 * of it stays in the form of the record, which saves its lines with itself. */

import { type Action, type ArchNode, call, type Fields, registry, today, useSession, useUserSetting } from "@modora/core";
import { evalFlag, type Scope } from "@modora/expr";
import { type FieldProps, formatValue, type LineParent, normalize, type Row, widgetFor } from "@modora/fields";
import { Button, KanbanIcon, ListIcon, RecordCards, RecordTable, SegmentedControl, useMedia, useToast } from "@modora/ui";
import { type ComponentType, type SyntheticEvent, useMemo, useRef, useState } from "react";
import { bothSpecs, fieldNodes, lineViews, readSpec, type Spec, unsavedValues, writeValues } from "./arch";
import { CardLayout } from "./kanban";
import { type LineAnswer, LineDialog } from "./line";
import { changedRow, editedNames, sameLine } from "./line-record";
import { isEmpty } from "./list";
import { askChange, blanks, onchangeNames, type Values } from "./record";
import { useRunning } from "./running";

let newKey = 0;

const NO_FORM: ArchNode = { tag: "form", attrs: {}, children: [] };

/** The form of lines whose model has none: a group of the fields the list (or board) shows. */
export function formOfColumns(view: ArchNode): ArchNode {
  const columns = fieldNodes(view).filter((node) => node.attrs.widget !== "handle" && node.attrs.column_invisible !== true);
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

function useLines(props: FieldProps, views: ArchNode[]): Lines {
  const { value, onChange, field, models, record, name, context } = props;
  const model = field.relation ?? "";
  const fields = models[model] ?? NO_FIELDS;
  const session = useSession();
  const all: Row[] = (Array.isArray(value) ? value : []).filter((row: Row) => row && typeof row === "object");
  // edits follow each other faster than renders: each starts from the last
  const latest = useRef(all);
  latest.current = all;
  const spec = useMemo(() => views.map((view) => readSpec(view, fields, models)).reduce(bothSpecs, {}), [views, fields, models]);
  const names = onchangeNames(spec, fields);
  const handle = useMemo(() => views.flatMap(fieldNodes).find((node) => node.attrs.widget === "handle" && fields[node.attrs.name])?.attrs.name as string | undefined, [views, fields]);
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

const SWITCH = { list: { label: "List", icon: ListIcon }, kanban: { label: "Board", icon: KanbanIcon } };

export function LinesField(props: FieldProps) {
  const { value, field, readonly, subviews, record, name, mode, context, models, attrs } = props;
  const node = useMemo<ArchNode>(() => ({ tag: "field", attrs, children: Object.values(subviews).filter((view): view is ArchNode => Boolean(view)) }), [attrs, subviews]);
  const views = useMemo(() => lineViews(node), [node]);
  const lines = useLines(props, views);
  const [opened, setOpened] = useState<Row | null>(null);
  // how the user looks at these lines, in every record
  const [chosen, choose] = useUserSetting<string | null>(`lines.${record.model}.${name}`, null);
  const phone = useMedia("(max-width: 600px)");
  const columnsFrom = subviews.list ?? views[0];
  const form = useMemo(() => subviews.form ?? (columnsFrom ? formOfColumns(columnsFrom) : NO_FORM), [subviews.form, columnsFrom]);
  if (mode !== "form") return <span className="md-readout">{formatValue(field, value)}</span>;
  // cards read better than a table on a phone: the board, or the columns of the list as cards
  const view = phone ? (views.find((one) => one.tag === "kanban") ?? views[0]) : (views.find((one) => one.tag === chosen) ?? views[0]);
  if (!view) return <span className="md-readout md-readout-field">{lines.rows.length} records</span>;

  const label = String(attrs.string ?? field.string ?? name);
  const inPlace = view.tag === "list" && Boolean(view.attrs.editable) && !phone;
  const may = (what: "create" | "edit" | "delete") => !readonly && view.attrs[what] !== false;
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
  const columns = fieldNodes(view).filter((one) => lines.fields[one.attrs.name] && one.attrs.widget !== "handle" && !evalFlag(one.attrs.column_invisible, record.scope));
  const common = {
    label,
    rows: lines.rows,
    rowKey: (row: Row) => row.id || (row.__key as string),
    rowName: "line",
    readOnly: readonly,
    onMove: may("edit") && lines.handle ? lines.move : undefined,
    onRemove: may("delete") ? lines.remove : undefined,
    // edited in place: the form is worth a button when it is another than the list's columns
    onOpen: inPlace && !subviews.form ? undefined : setOpened,
    onAdd: may("create") ? (inPlace ? lines.add : () => setOpened(lines.blank())) : undefined,
    addLabel: "Add a line",
  };
  const cell = (column: ArchNode, row: Row, editable = false) => <LineCell node={column} row={row} lines={lines} field={props} editable={editable} />;
  const headerOf = (column: ArchNode) => column.attrs.string ?? lines.fields[column.attrs.name].string;
  const nameOf = (row: Row) => {
    const [first] = columns;
    return String(row.display_name || (first && formatValue(lines.fields[first.attrs.name], row[first.attrs.name])) || "new");
  };
  return (
    <div data-field={name}>
      {views.length > 1 && !phone ? (
        <SegmentedControl
          size="sm"
          className="md-lines-switch"
          label={`View of ${label}`}
          value={view.tag}
          options={views.map((one) => ({ value: one.tag, iconOnly: true, ...SWITCH[one.tag as keyof typeof SWITCH] }))}
          onChange={(tag) => choose(tag === views[0].tag ? null : tag)}
        />
      ) : null}
      {view.tag === "kanban" ? (
        <RecordCards<Row>
          {...common}
          nameOf={nameOf}
          card={(row) => (
            <CardLayout
              model={lines.model}
              arch={view}
              fields={lines.fields}
              models={models}
              record={row}
              scope={lines.scope(row)}
              button={(button, key) => <LineButton key={key} node={button} row={row} lines={lines} field={props} />}
            />
          )}
        />
      ) : phone ? (
        <RecordCards<Row>
          {...common}
          nameOf={nameOf}
          card={(row) => {
            const [first, ...others] = columns;
            return (
              <>
                {first ? <div className="md-card-title">{cell(first, row)}</div> : null}
                <dl className="md-line-card-values">
                  {others
                    .filter((column) => !evalFlag(column.attrs.invisible, lines.scope(row)) && !isEmpty(row[column.attrs.name]))
                    .map((column) => (
                      <div key={column.attrs.name}>
                        <dt>{headerOf(column)}</dt>
                        <dd>{cell(column, row)}</dd>
                      </div>
                    ))}
                </dl>
              </>
            );
          }}
        />
      ) : (
        <RecordTable<Row>
          {...common}
          openRow={!inPlace || !may("edit")}
          columns={columns.map((column) => ({
            key: column.attrs.name,
            header: headerOf(column),
            align: ["integer", "float", "monetary"].includes(lines.fields[column.attrs.name].type) ? "end" : "start",
            cell: (row: Row) => cell(column, row, inPlace && may("edit")),
          }))}
        />
      )}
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

/** A button on the card of a line: it works on the line as it is saved. */
function LineButton({ node, row, lines, field }: { node: ArchNode; row: Row; lines: Lines; field: FieldProps }) {
  const toast = useToast();
  const { running, run } = useRunning<ArchNode>();
  const { link } = field.record;
  const press = async () => {
    if (node.attrs.type === "action") return void link?.onAction?.(node.attrs.name);
    try {
      const result = await call<unknown>(lines.model, node.attrs.name, { ids: [row.id], context: field.context });
      if (result && typeof result === "object" && "type" in result) link?.onAction?.(result as Action);
      await link?.reload();
    } catch (err) {
      toast.show({ message: err instanceof Error ? err.message : String(err), tone: "danger" });
    }
  };
  return (
    <Button size="sm" className={node.attrs.class} loading={running !== null} disabled={!row.id || Boolean(row.__state)} onClick={() => void run(node, press)}>
      {node.attrs.string ?? node.attrs.name}
    </Button>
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
