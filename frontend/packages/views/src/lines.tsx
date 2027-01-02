// SPDX-License-Identifier: Apache-2.0
/** The lines of a record: One2many fields, and Many2many fields that show a list (ARCHITECTURE
 * §10). Lines are edited in place (`editable`) or in their form, added, removed and moved; all
 * of it stays in the form of the record, which saves its lines with itself. */

import { plural, t } from "@modora/i18n";
import { type Action, type ArchNode, call, type Fields, registry, today, useSession, useUserSetting } from "@modora/core";
import { evalFlag, type Scope } from "@modora/expr";
import { attrsOf, type FieldProps, formatValue, type LineParent, normalize, type Row, widgetFor } from "@modora/fields";
import { type Column, KanbanIcon, ListIcon, RecordCards, RecordTable, SegmentedControl, Skeleton, useMedia, useToast } from "@modora/ui";
import { type ComponentType, type SyntheticEvent, useEffect, useMemo, useRef, useState } from "react";
import { bothSpecs, fieldNodes, linesAtOnce, lineViews, readSpec, type Spec, unsavedValues, writeValues } from "./arch";
import { chosenColumns, ColumnChooser, useColumnChoice } from "./columns";
import { CardLayout } from "./kanban";
import { type LineAnswer, LineDialog } from "./line";
import { changedRow, editedNames, sameLine } from "./line-record";
import { isEmpty, Pager } from "./list";
import { Turns } from "./turns";
import { askChange, blanks, onchangeNames, type Values } from "./record";
import { RowButton, RowButtons, rowButtons } from "./row-button";

let newKey = 0;

const NO_FORM: ArchNode = { tag: "form", attrs: {}, children: [] };

/** The form of lines whose model has none: a group of the fields the list (or board) shows. */
export function formOfColumns(view: ArchNode): ArchNode {
  const columns = fieldNodes(view).filter((node) => node.attrs.widget !== "handle" && node.attrs.column_invisible !== true);
  const group: ArchNode = { tag: "group", attrs: {}, children: columns };
  return { tag: "form", attrs: {}, children: [{ tag: "sheet", attrs: {}, children: [group] }] };
}

/** A line of the field's value: a row, or only its id until it is looked at. */
type Line = Row | number;

const isLine = (line: Line, row: Row) => (typeof line === "number" ? line === row.id : sameLine(line, row));
const isRemoved = (line: Line) => typeof line !== "number" && line.__state === "removed";

/** The lines of a field and what can be done to them. */
export interface Lines {
  model: string;
  fields: Fields;
  /** Those on the page shown; null while they are read. */
  rows: Row[] | null;
  /** How many there are, without the removed ones (kept aside until the record is saved). */
  count: number;
  page: { offset: number; limit: number };
  goTo: (offset: number, limit: number) => void;
  /** Why the page could not be read. */
  error: string | null;
  /** The totals over every line, as they are now (`subtotal:sum`). */
  totals: Record<string, number | null>;
  spec: Spec;
  handle?: string;
  scope: (row: Row) => Scope;
  update: (row: Row, changes: Values) => void;
  /** The user types in a column of a line (null: no longer), which is entered only after it. */
  typing: (row: Row, column: string | null) => void;
  remove: (row: Row) => void;
  /** Moves a line within the page. */
  move: (from: number, to: number) => void;
  /** Adds an empty line, with its defaults, or with `given` values. */
  add: (given?: Values) => void;
  /** A line that is not among the others yet, for its form. */
  blank: (given?: Values) => Row;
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
  const all: Line[] = (Array.isArray(value) ? value : []).filter((line: Line) => typeof line === "number" || (line && typeof line === "object"));
  // edits follow each other faster than renders: each starts from the last
  const latest = useRef(all);
  latest.current = all;
  const spec = useMemo(() => views.map((view) => readSpec(view, fields, models, [NO_FORM])).reduce(bothSpecs, {}), [views, fields, models]);
  const names = onchangeNames(spec, fields);
  const handle = useMemo(() => views.flatMap(fieldNodes).find((node) => node.attrs.widget === "handle" && fields[node.attrs.name])?.attrs.name as string | undefined, [views, fields]);
  const edits = useRef(new Map<string, number>()); // "line field" → the count of its last edit
  const count = useRef(0);
  const typingIn = useRef<string | null>(null); // the "line field" typed in, before it is entered
  const turns = useRef(new Map<string, Turns>()); // of each line: one question after the other
  const holder = useRef(record); // a question asked later is about the record as it is then
  holder.current = record;
  const parentValues = record.scope.values ?? {};
  const totals = (record.values.__totals?.[name] ?? {}) as Record<string, number | null>;

  // the lines past those read with the record are read when their page shows, and kept beside
  // the value: reading is not a change of the record
  const size = linesAtOnce(views);
  const [page, setPage] = useState({ offset: 0, limit: size });
  const reads = record.link?.reads ?? 0;
  const [kept, setKept] = useState<{ reads: number; rows: Map<number, Row> }>({ reads, rows: new Map() });
  const read = kept.reads === reads ? kept.rows : NO_ROWS;
  const [error, setError] = useState<string | null>(null);
  const visible = all.filter((line) => !isRemoved(line));
  const last = Math.max(0, Math.ceil(visible.length / page.limit) - 1) * page.limit;
  const offset = Math.min(page.offset, last);
  /** A line with all it shows; undefined when it is not read. */
  const whole = (line: Line): Row | undefined => {
    if (typeof line === "number") return read.get(line);
    if (!line.__partial) return line;
    const found = read.get(line.id);
    return found && { ...found, ...line };
  };
  const shown = visible.slice(offset, offset + page.limit);
  const rows = shown.map(whole);
  const missing = shown.flatMap((line, i) => (rows[i] ? [] : [typeof line === "number" ? line : line.id]));
  const wanted = missing.join();
  useEffect(() => {
    if (!wanted) return;
    let live = true;
    call<Row[]>(model, "read_spec", { ids: wanted.split(",").map(Number), args: [spec], context })
      .then((found) => {
        if (!live) return;
        setError(null);
        setKept((now) => ({ reads, rows: new Map([...(now.reads === reads ? now.rows : []), ...found.map((row): [number, Row] => [row.id, row])]) }));
      })
      .catch((err) => live && setError(err instanceof Error ? err.message : String(err)));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wanted, reads, model]);

  const set = (lines: Line[]) => {
    latest.current = lines;
    onChange(lines);
  };
  const parentFor = (row: Row): LineParent | undefined => {
    const { current: record } = holder;
    const own = models[record.model];
    if (!field.relation_field || !own) return undefined;
    // a line that exists takes its place among the others; a new one joins them
    const others = { ...record.values, [name]: latest.current.filter((other) => typeof other === "number" || other.id || !sameLine(other, row)) };
    const values = unsavedValues(record.id, others, Object.keys(record.values).filter((n) => own[n]?.type !== "binary"), own, models);
    return { field: field.relation_field, id: record.id, values, ...(record.link?.parent ? { parent: record.link.parent } : {}) };
  };
  const key = (row: Row, column: string) => `${row.id || row.__key} ${column}`;

  /** Asks what a change of `row` (or being new) brings with it, and enters it. */
  const follow = (row: Row, changed: string[]) => {
    const started = count.current;
    /** The line as it is by now; undefined when it is gone, or no longer edited. */
    const edited = () => {
      const now = latest.current.find((other) => isLine(other, row));
      return !now || typeof now === "number" || !now.__state || now.__state === "removed" ? undefined : now;
    };
    const own = String(row.id || row.__key);
    const queue = turns.current.get(own) ?? new Turns();
    turns.current.set(own, queue);
    const work = queue.ask(changed.join(), async () => {
      const then = edited();
      if (!then) return;
      const asked = whole(then) ?? { ...row, ...then };
      const given = changed.length ? unsavedValues(row.id || null, asked, names, fields, models, changed[0]) : writeValues(asked, editedNames(asked, fields), fields, models);
      const line = { model, id: row.id || null, fields, models, spec, context, parent: parentFor(asked) };
      const found = await askChange(line, given, changed, changed.length ? asked : {});
      const now = edited();
      if (!now) return;
      for (const column of Object.keys(found)) {
        // what was entered while it computed stays, and so does what is being typed
        const cell = key(row, column);
        if (changed.includes(column) || column === handle || cell === typingIn.current || (edits.current.get(cell) ?? 0) > started) delete found[column];
      }
      if (Object.keys(found).length) set(latest.current.map((other) => (other === now ? changedRow(now, found) : other)));
    });
    // a line that is not complete yet may be refused: saving it says so
    if (record.link) record.link.pending(work);
    else void work.catch(() => undefined);
  };
  const placeOf = (line: Line): number | undefined => {
    const place = handle ? whole(line)?.[handle] : undefined;
    return typeof place === "number" ? place : undefined;
  };
  const blank = (given: Values = {}): Row => {
    const row: Row = { ...given, id: 0, __key: `new_${++newKey}`, __state: "new", __changes: Object.keys(given) };
    if (handle) {
      // after the last line, which may not be read
      const places = latest.current.filter((line) => !isRemoved(line)).map((line) => placeOf(line) ?? 0);
      row[handle] = places.reduce((most, place) => Math.max(most, place), totals[`${handle}:max`] ?? 0) + 1;
      row.__changes = [...(row.__changes ?? []), handle];
    }
    return row;
  };
  const toEnd = (lines: Line[]) => setPage((now) => ({ ...now, offset: Math.floor((lines.filter((line) => !isRemoved(line)).length - 1) / now.limit) * now.limit }));
  const append = (row: Row) => {
    const lines = [...latest.current, row];
    set(lines);
    toEnd(lines);
  };
  return {
    model,
    fields,
    rows: missing.length ? null : (rows as Row[]),
    count: visible.length,
    page: { offset, limit: page.limit },
    goTo: (offset, limit) => setPage({ offset, limit }),
    error,
    totals,
    spec,
    handle,
    parentFor,
    blank,
    scope: (row) => ({ ...record.scope, values: normalize(row), parent: parentValues, uid: session.uid, today: today(session.tz) }),
    update: (row, changes) => {
      const now = latest.current.find((other) => isLine(other, row));
      if (!now) return;
      const next = changedRow(whole(now) ?? row, changes);
      count.current += 1;
      for (const column of Object.keys(changes)) edits.current.set(key(row, column), count.current);
      set(latest.current.map((other) => (other === now ? next : other)));
      const asks = Object.keys(changes).filter((column) => fields[column]?.on_change);
      if (asks.length) follow(next, asks);
    },
    typing: (row, column) => {
      typingIn.current = column && key(row, column);
    },
    remove: (row) =>
      set(
        row.__state === "new"
          ? latest.current.filter((other) => !isLine(other, row))
          : latest.current.map((other) => (isLine(other, row) ? { ...row, __state: "removed" as const } : other)),
      ),
    move: (from, to) => {
      if (!handle) return;
      const lines = latest.current.filter((line) => !isRemoved(line));
      const [low, high] = [Math.min(from, to) + offset, Math.max(from, to) + offset];
      const places = lines.slice(low, high + 1).map(placeOf);
      const order = [...lines];
      const [moved] = order.splice(from + offset, 1);
      order.splice(to + offset, 0, moved);
      const put = (line: Line, place: number): Line => {
        const row = whole(line);
        if (row) return row[handle] === place ? line : changedRow(row, { [handle]: place });
        return { ...changedRow(typeof line === "number" ? { id: line } : line, { [handle]: place }), __partial: true };
      };
      if (places.every((place, i) => place !== undefined && (i === 0 || place > (places[i - 1] ?? 0)))) {
        // the lines between the two places take each other's numbers: no other line is written
        for (let i = low; i <= high; i++) order[i] = put(order[i], places[i - low] as number);
      } else {
        // numbers that say no order (all equal): new ones from here, until the rest is after them
        let next = (places[0] ?? 0) + (low ? 1 : 0);
        for (let i = low; i < order.length; i++, next++) {
          if (i > high && (placeOf(order[i]) ?? next - 1) >= next) break;
          order[i] = put(order[i], next);
        }
      }
      set([...order, ...latest.current.filter(isRemoved)]);
    },
    add: (given) => {
      const row = blank(given);
      for (const [column, empty] of Object.entries(blanks({}, Object.keys(spec), fields))) {
        // null, not false: a required column left so takes the server's default
        if (!(column in row)) row[column] = empty === false && fields[column]?.type !== "boolean" ? null : empty;
      }
      append(row);
      follow(row, []);
    },
    put: (row) => {
      if (latest.current.some((other) => isLine(other, row))) set(latest.current.map((other) => (isLine(other, row) ? row : other)));
      else append(row);
    },
  };
}

const NO_ROWS = new Map<number, Row>();
const NO_FIELDS: Fields = {};

const stop = (event: SyntheticEvent) => event.stopPropagation();

/** The rows of a list that hold a text across the table (`text_rows`): headings and notes. */
interface TextRows {
  by: string;
  text: string;
  headings?: string[];
  notes?: string[];
}

const SWITCH = { list: { label: t("List"), icon: ListIcon }, kanban: { label: t("Board"), icon: KanbanIcon } };

export function LinesField(props: FieldProps) {
  const { value, field, readonly, subviews, record, name, mode, context, models, attrs } = props;
  const node = useMemo<ArchNode>(() => ({ tag: "field", attrs, children: Object.values(subviews).filter((view): view is ArchNode => Boolean(view)) }), [attrs, subviews]);
  const views = useMemo(() => lineViews(node), [node]);
  const lines = useLines(props, views);
  const [opened, setOpened] = useState<Row | null>(null);
  const toast = useToast();
  // how the user looks at these lines, in every record
  const [chosen, choose] = useUserSetting<string | null>(`lines.${record.model}.${name}`, null); // not shown
  const [choice, chooseColumns] = useColumnChoice(`${record.model}.${name}`, null);
  const phone = useMedia("(max-width: 600px)");
  const columnsFrom = subviews.list ?? views[0];
  const form = useMemo(() => subviews.form ?? (columnsFrom ? formOfColumns(columnsFrom) : NO_FORM), [subviews.form, columnsFrom]);
  if (mode !== "form") return <span className="md-readout">{formatValue(field, value)}</span>;
  // cards read better than a table on a phone: the board, or the columns of the list as cards
  const view = phone ? (views.find((one) => one.tag === "kanban") ?? views[0]) : (views.find((one) => one.tag === chosen) ?? views[0]);
  if (!view) return <span className="md-readout md-readout-field">{plural(lines.count, "1 record", "{count} records")}</span>;

  const label = String(attrs.string ?? field.string ?? name);
  const inPlace = view.tag === "list" && Boolean(view.attrs.editable) && !phone;
  const may = (what: "create" | "edit" | "delete") => !readonly && view.attrs[what] !== false;
  /** Runs or opens what a button of the line `id` asked for, then reads the record again. */
  const act = async (action: Action | string | undefined, id: number) => {
    try {
      if (action) await record.link?.onAction?.(action, { from: { model: lines.model, id } });
    } catch (err) {
      toast.show({ message: err instanceof Error ? err.message : String(err), tone: "danger" });
    }
    await record.link?.reload();
  };
  const answer = (given: LineAnswer) => {
    const row = opened;
    setOpened(null);
    if (!row) return;
    if ("remove" in given) lines.remove(row);
    else if ("reload" in given) {
      void act(given.action, row.id);
    } else {
      if (given.row !== row) lines.put(given.row);
      if (given.another) setOpened(lines.blank());
    }
  };
  // headings and notes among the lines, which show nothing but their text
  const texts = subviews.list?.attrs.text_rows as TextRows | undefined;
  const textKinds = texts ? [...(texts.headings ?? []), ...(texts.notes ?? [])] : [];
  const labels = Object.fromEntries((texts && lines.fields[texts.by]?.selection) || []) as Record<string, string>;
  const textNode = texts && fieldNodes(subviews.list!).find((one) => one.attrs.name === texts.text);
  const isText = (row: Row) => Boolean(texts && textKinds.includes(String(row[texts.by])));
  const wide = (row: Row, editable = false) => {
    if (!texts || !textNode || !isText(row)) return undefined;
    const kind = String(row[texts.by]);
    const node = { ...textNode, attrs: { ...textNode.attrs, ...(texts.headings?.includes(kind) ? { widget: "char" } : {}), placeholder: labels[kind] ?? kind } };
    return { heading: texts.headings?.includes(kind) ?? false, content: <LineCell node={node} row={row} lines={lines} field={props} editable={editable} /> };
  };
  const allColumns = fieldNodes(view).filter((one) => lines.fields[one.attrs.name] && one.attrs.widget !== "handle" && !evalFlag(one.attrs.column_invisible, { ...record.scope, parent: record.scope.values ?? {} }));
  // a list that names optional columns lets everybody choose theirs
  const choosable = view.tag === "list" && allColumns.some((column) => column.attrs.optional);
  const columns = choosable ? chosenColumns(allColumns, choice) : allColumns;
  const buttons = view.tag === "list" ? rowButtons(view) : [];
  const buttonsOf = (row: Row) => <RowButtons nodes={buttons} scope={lines.scope(row)} {...lineButton(row, lines, props)} />;
  const buttonColumn: Column<Row> = { key: "__buttons", header: <span className="md-visually-hidden">{t("Actions")}</span>, align: "end", cell: buttonsOf };
  const common = {
    label,
    rows: lines.rows ?? [],
    rowKey: (row: Row) => row.id || (row.__key as string),
    rowName: "line",
    before: lines.page.offset,
    count: lines.count,
    readOnly: readonly,
    onMove: may("edit") && lines.handle ? lines.move : undefined,
    onRemove: may("delete") ? lines.remove : undefined,
    // edited in place: the form is worth a button when it is another than the list's columns
    onOpen: inPlace && !subviews.form ? undefined : setOpened,
    onAdd: may("create") ? () => (inPlace ? lines.add() : setOpened(lines.blank())) : undefined,
    addLabel: t("Add a line"),
    adds: may("create")
      ? textKinds.map((kind) => {
          const given = { [texts!.by]: kind };
          return { label: labels[kind] ?? kind, onAdd: () => (inPlace ? lines.add(given) : setOpened(lines.blank(given))) };
        })
      : [],
  };
  const cell = (column: ArchNode, row: Row, editable = false) => <LineCell node={column} row={row} lines={lines} field={props} editable={editable} />;
  // edited in place, a field is as wide as its table leaves it: enough to read the name of what
  // the line is about, those of the others and an amount; a small table then scrolls sideways
  const relations = columns.filter((column) => ["many2one", "many2many"].includes(lines.fields[column.attrs.name].type));
  const roomOf = (column: ArchNode) => {
    if (!inPlace) return undefined;
    if (relations.includes(column)) return column === relations[0] ? "230px" : "112px";
    return ["float", "monetary"].includes(lines.fields[column.attrs.name].type) ? "92px" : undefined;
  };
  const headerOf = (column: ArchNode) => column.attrs.string ?? lines.fields[column.attrs.name].string;
  const paged = lines.count > linesAtOnce(views);
  // the totals of the list's columns, also under the board of the same lines
  const totalLabel = (column: ArchNode) => (typeof (column.attrs.sum ?? column.attrs.avg) === "string" ? String(column.attrs.sum ?? column.attrs.avg) : undefined);
  const totalOf = (column: ArchNode) => {
    const total = column.attrs.sum || column.attrs.avg ? lines.totals[`${column.attrs.name}:${column.attrs.sum ? "sum" : "avg"}`] : undefined;
    return typeof total === "number" ? <span title={totalLabel(column)}>{formatValue(lines.fields[column.attrs.name], total)}</span> : undefined;
  };
  const summed = (subviews.list ? fieldNodes(subviews.list) : []).filter((column) => lines.fields[column.attrs.name] && lines.count > 0 && totalOf(column));
  const nameOf = (row: Row) => {
    // what its card begins with; the full name would repeat the record around it
    const first = columns.find((column) => lines.fields[column.attrs.name].type !== "binary" && !isEmpty(row[column.attrs.name]));
    return String((first && formatValue(lines.fields[first.attrs.name], row[first.attrs.name])) || row.display_name || "new");
  };
  return (
    <div data-field={name}>
      {paged || ((views.length > 1 || choosable) && !phone) ? (
        <div className="md-lines-tools">
          {paged ? <Pager offset={lines.page.offset} limit={lines.page.limit} length={lines.count} onChange={lines.goTo} /> : null}
          {views.length > 1 && !phone ? (
            <SegmentedControl
              size="sm"
              label={t("View of {label}", { label })}
              value={view.tag}
              options={views.map((one) => ({ value: one.tag, iconOnly: true, ...SWITCH[one.tag as keyof typeof SWITCH] }))}
              onChange={(tag) => choose(tag === views[0].tag ? null : tag)}
            />
          ) : null}
          {choosable && !phone ? <ColumnChooser columns={allColumns} fields={lines.fields} choice={choice} onChange={chooseColumns} /> : null}
        </div>
      ) : null}
      {lines.error ? (
        <div className="md-error" role="alert">
          {lines.error}
        </div>
      ) : lines.rows === null ? (
        <Skeleton lines={8} label={t("Loading lines")} />
      ) : view.tag === "kanban" ? (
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
              button={(button, key) => <RowButton key={key} node={button} {...lineButton(row, lines, props)} />}
            />
          )}
        />
      ) : phone ? (
        <RecordCards<Row>
          {...common}
          nameOf={nameOf}
          card={(row) => {
            const text = wide(row);
            if (text) return <div className={text.heading ? "md-card-title md-line-heading" : "md-line-note"}>{text.content}</div>;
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
                {buttonsOf(row)}
              </>
            );
          }}
        />
      ) : (
        <RecordTable<Row>
          {...common}
          openRow={!inPlace || !may("edit")}
          wide={(row) => wide(row, inPlace && may("edit"))}
          columns={[
            ...columns.map((column): Column<Row> => ({
              key: column.attrs.name,
              header: headerOf(column),
              minWidth: roomOf(column),
              align: ["integer", "float", "monetary"].includes(lines.fields[column.attrs.name].type) ? "end" : "start",
              cell: (row) => cell(column, row, inPlace && may("edit")),
              total: totalOf(column),
            })),
            ...(buttons.length ? [buttonColumn] : []),
          ]}
        />
      )}
      {(phone || view.tag === "kanban") && summed.length ? (
        <dl className="md-lines-totals">
          {summed.map((column) => (
            <div key={column.attrs.name}>
              <dt>{totalLabel(column) ?? headerOf(column)}</dt>
              <dd>{totalOf(column)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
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
            removable={may("delete") && Boolean(lines.rows?.some((row) => sameLine(row, opened)))}
            onAnswer={answer}
            onClose={() => setOpened(null)}
          />
        </div>
      ) : null}
    </div>
  );
}

/** The buttons of a line: they work on the line as it is saved. */
function lineButton(row: Row, lines: Lines, field: FieldProps) {
  const { link } = field.record;
  return { model: lines.model, id: row.id || null, context: field.context ?? {}, onAction: link?.onAction, disabled: Boolean(row.__state), onDone: () => link?.reload() };
}

/** One field of a line, in a column of the list. */
function LineCell({ node, row, lines, field, editable }: { node: ArchNode; row: Row; lines: Lines; field: FieldProps; editable: boolean }) {
  const scope = lines.scope(row);
  if (evalFlag(node.attrs.invisible, scope)) return null;
  const info = lines.fields[node.attrs.name];
  const attrs = attrsOf(node, info);
  const Widget = widgetFor(attrs.widget, info.type) as ComponentType<FieldProps>;
  const cell = (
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
  if (!editable) return cell;
  return (
    <div style={{ display: "contents" }} onInput={() => lines.typing(row, attrs.name)} onBlur={() => lines.typing(row, null)}>
      {cell}
    </div>
  );
}

registry.fields.add("one2many", LinesField);
registry.fields.add("many2many_list", LinesField);
