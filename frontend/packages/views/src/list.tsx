// SPDX-License-Identifier: Apache-2.0
/** The list view interpreter: TanStack Table columns, virtualized rows, groups. */

import { locale, plural, rich, t } from "@modora/i18n";
import { type Access, type Action, type ArchNode, type BatchAction, call, type Fields, type OnAction, type RecordAction, runMessage, runRecordAction, screen, useKept, useKeptScroll, useSession, useShellSlots, today } from "@modora/core";
import { evalFlag, type Scope } from "@modora/expr";
import { formatNumber, normalize } from "@modora/fields";
import { ActionSheet, ArchiveIcon, Button, Checkbox, ChevronDownIcon, ChevronLeftIcon, ChevronRightIcon, ChevronUpIcon, CheckIcon, CloseIcon, Dialog, ExternalIcon, iconFor, Menu, type MenuEntry, MoreIcon, PencilIcon, RefreshIcon, SegmentedControl, Skeleton, SkeletonRows, TrashIcon, useConfirm, usePhone, useToast } from "@modora/ui";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ColumnDef, flexRender, getCoreRowModel, useReactTable } from "@tanstack/react-table";
import { useVirtualizer } from "@tanstack/react-virtual";
import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { fieldNodes, readSpec } from "./arch";
import { cardParts, useHold } from "./cards";
import { chosenColumns, ColumnChooser, ColumnSheet, useColumnChoice } from "./columns";
import { Field } from "./field";
import { groupLabel } from "./groups";
import { RowButtons, rowButtons } from "./row-button";
import { BulkEdit, bulkFields, EditRow, type RowEditing } from "./list-edit";

type Values = Record<string, any>;

/** Records one selection may hold. */
const MAX_SELECTED = 10_000;

/** A stable empty page: TanStack Table resets its state whenever `data` changes identity. */
const NO_RECORDS: Values[] = [];

/** What the menu of a phone asks of the list: to choose records, to sort them, which columns. */
export type ListCommand = "choose" | "sort" | "columns";

export interface ListViewProps {
  model: string;
  arch: ArchNode;
  fields: Fields;
  models: Record<string, Fields>;
  domain: unknown[];
  context: Record<string, unknown>;
  /** What the user may do with the model's records: without it, everything. */
  access?: Access;
  groupBy: string[];
  /** Where the pager goes (the action's toolbar); in a bar of its own above the table when
   * not given. */
  pagerTarget?: HTMLElement | null;
  /** Open a record; `ids` are the records of the page, in order. */
  onOpen: (id: number, ids: number[]) => void;
  /** The view's id: the user's choice of columns is kept for it. */
  viewId?: number | null;
  /** What the model offers for the selected records (`@api.batch_action`). */
  batchActions?: BatchAction[];
  /** Actions made in Settings, offered for the selected records. */
  recordActions?: RecordAction[];
  /** Opens the action a batch action returned. */
  onAction?: OnAction;
  /** Counts the clicks on New: an editable list adds a row for each. */
  adding?: number;
  /** The last thing asked of the list from outside. */
  command?: { name: ListCommand; at: number } | null;
  /** Choosing records (a search in a dialog): the selection is picked, not deleted. */
  pick?: { onPick: (ids: number[]) => void };
}

interface Group {
  __count: number;
  __domain: unknown[];
  [key: string]: unknown;
}

/** A group's value as a key that stays the same when the groups load again. */
function groupKey(value: unknown): string {
  return JSON.stringify(value && typeof value === "object" ? ((value as { id?: number }).id ?? value) : (value ?? null));
}

/** Types whose values do not say what they are: in the cards of phones, which have no column
 * titles, they get the name of their column. */
const NAMED = new Set(["integer", "float", "monetary", "date", "datetime", "boolean"]);

/** No value: such cells leave no blank line in the cards of phones. */
export function isEmpty(value: unknown): boolean {
  return value === false || value === null || value === undefined || value === "" || (Array.isArray(value) && value.length === 0);
}

function totals(columns: ArchNode[]): string[] {
  return columns
    .filter((c) => c.attrs.sum || c.attrs.avg)
    .map((c) => `${c.attrs.name}:${c.attrs.sum ? "sum" : "avg"}`);
}

function useScope(context: Record<string, unknown>) {
  const session = useSession();
  return (values: Values): Scope => ({
    values: normalize(values),
    context,
    uid: session.uid,
    today: today(session.tz),
  });
}

function Records(props: ListViewProps & { columns: ArchNode[]; allColumns: ArchNode[]; domain: unknown[]; nested?: boolean; path?: string }) {
  const { model, arch, fields, models, columns, domain, context, onOpen, path = "" } = props;
  const spec = useMemo(() => readSpec(arch, fields, models), [arch, fields, models]);
  const scopeOf = useScope(context);
  // the page belongs to the records searched: another search starts at its first page
  const searched = JSON.stringify(domain);
  const [page, setPage] = useKept("page" + path, () => ({ limit: Number(arch.attrs.limit ?? 80), offset: 0, searched }));
  const limit = page.limit;
  const offset = page.searched === searched ? page.offset : 0;
  const [order, setOrder] = useKept<string | null>("order" + path, arch.attrs.default_order ?? null);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  // the selection is what Ora is asked about
  useEffect(() => {
    if (!props.nested && !props.pick) screen.patch(model, { ids: [...selected] });
  }, [selected, model, props.nested, props.pick]);
  const [dragging, setDragging] = useState<number | null>(null);
  const client = useQueryClient();
  const confirm = useConfirm();
  const toast = useToast();
  const key = ["records", model, "list", domain, order, offset, limit, spec, context];
  const query = useQuery({
    queryKey: key,
    placeholderData: keepPreviousData, // keep the rows while the next page or search loads
    queryFn: () =>
      call<{ length: number; records: Values[] }>(model, "search_read_spec", {
        args: [spec],
        kwargs: { domain, offset, limit, order, count_limit: 10000 },
        context,
      }),
  });
  const records = query.data?.records ?? NO_RECORDS;
  const length = query.data?.length ?? 0;
  // rows are edited in place; on phones, where a row is a card, in the form
  const phone = usePhone();
  const slots = useShellSlots();
  // phones: the marks to choose by show once choosing began, by holding a card or from the menu
  const [choosing, setChoosing] = useState(false);
  const [sorting, setSorting] = useState(false);
  const { command } = props;
  useEffect(() => {
    if (command?.name === "choose") setChoosing(true);
    if (command?.name === "sort") setSorting(true);
  }, [command]);
  // the buttons of each row, where records are worked on and not picked
  const buttons = useMemo(() => (props.pick ? [] : rowButtons(arch)), [arch, props.pick]);
  const session = useSession();
  const rowScope: Scope = { context, uid: session.uid, today: today(session.tz) };
  const marking = choosing || selected.size > 0;
  const stopChoosing = () => {
    setSelected(new Set());
    setChoosing(false);
  };
  const toggle = (id: number) =>
    setSelected((before) => {
      const next = new Set(before);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  const hold = useHold(phone && !props.pick, (id) => {
    if (!selected.has(id)) toggle(id);
  });
  const names = useMemo(
    () =>
      new Map(
        columns
          .filter((node) => NAMED.has(fields[node.attrs.name]?.type ?? "") && node.attrs.widget !== "handle")
          .map((node) => [node.attrs.name as string, (node.attrs.string ?? fields[node.attrs.name]?.string) as string]),
      ),
    [columns, fields],
  );
  const inPlace = Boolean(arch.attrs.editable) && !props.pick && !phone;
  const [editing, setEditing] = useState<{ id: number | null; focus?: string; key: number } | null>(null);
  const editor = useRef<RowEditing | null>(null);
  /** Edits a row (null: a new one) once the one being edited is saved. */
  const edit = async (id: number | null, focus?: string) => {
    if (editor.current && !(await editor.current.leave())) return;
    setEditing((current) => ({ id, focus, key: (current?.key ?? 0) + 1 }));
  };
  const added = useRef(props.adding ?? 0);
  useEffect(() => {
    if (!props.adding || props.adding === added.current) return;
    added.current = props.adding;
    if (inPlace) void edit(null);
  });
  const refresh = () => client.invalidateQueries({ queryKey: ["records", model] });
  const [bulk, setBulk] = useState(false);
  const [running, setRunning] = useState(false);
  const deletable = props.access?.unlink !== false && arch.attrs.delete !== false;
  const handle = columns.find((c) => c.attrs.widget === "handle")?.attrs.name as string | undefined;

  const tableColumns = useMemo<ColumnDef<Values>[]>(
    () => [
      {
        id: "__select",
        header: () => (
          <span className="md-select-cell">
            <Checkbox
              round
              aria-label={t("Select all")}
              checked={records.length > 0 && selected.size === records.length}
              indeterminate={selected.size > 0 && selected.size < records.length}
              onChange={(checked) => setSelected(checked ? new Set(records.map((r) => r.id)) : new Set())}
            />
          </span>
        ),
        cell: ({ row }) => (
          <span className="md-select-cell" onClick={(e) => e.stopPropagation()}>
            <Checkbox
              round
              aria-label={t("Select {id}", { id: row.original.display_name ?? row.original.id })}
              checked={selected.has(row.original.id)}
              onChange={(checked) => {
                const next = new Set(selected);
                if (checked) next.add(row.original.id);
                else next.delete(row.original.id);
                setSelected(next);
              }}
            />
          </span>
        ),
      },
      ...columns.map(
        (node): ColumnDef<Values> => ({
          id: node.attrs.name,
          header: () => {
            const name = node.attrs.name as string;
            const sortable = fields[name]?.sortable;
            const direction = order === name ? "asc" : order === `${name} desc` ? "desc" : null;
            const Arrow = direction === "desc" ? ChevronDownIcon : ChevronUpIcon;
            return (
              <button
                type="button"
                className="md-th"
                disabled={!sortable}
                aria-sort={direction === "asc" ? "ascending" : direction === "desc" ? "descending" : undefined}
                onClick={() => setOrder(direction === "asc" ? t("{name} desc", { name }) : name)}
              >
                {node.attrs.string ?? fields[name]?.string}
                {direction ? <Arrow size={14} /> : null}
              </button>
            );
          },
          cell: ({ row }) => {
            const scope = scopeOf(row.original);
            if (evalFlag(node.attrs.invisible, scope)) return null;
            return (
              <Field
                node={node}
                model={model}
                id={row.original.id}
                values={row.original}
                fields={fields}
                models={models}
                scope={scope}
                mode="list"
                readonly
              />
            );
          },
        }),
      ),
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [columns, records, selected, order, fields, models, model],
  );
  const table = useReactTable({ data: records, columns: tableColumns, getCoreRowModel: getCoreRowModel() });
  const rows = table.getRowModel().rows;
  const scroller = useRef<HTMLDivElement>(null);
  const virtual = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scroller.current,
    estimateSize: () => 52,
    overscan: 12,
    initialRect: { width: 1000, height: 800 },
  });
  useKeptScroll("scroll", !props.nested && rows.length > 0, () => scroller.current, `${searched}|${order}|${offset}|${limit}`);
  const items = virtual.getVirtualItems();
  const top = items[0]?.start ?? 0;
  const bottom = virtual.getTotalSize() - (items.at(-1)?.end ?? 0);
  const sums = totals(columns);

  const reorder = async (from: number, to: number) => {
    if (!handle || from === to) return;
    const ordered = [...records];
    const [moved] = ordered.splice(from, 1);
    ordered.splice(to, 0, moved);
    await Promise.all(
      ordered.map((record, i) => {
        const sequence = (offset + i + 1) * 10;
        return record[handle] === sequence
          ? null
          : call(model, "write", { ids: [record.id], args: [{ [handle]: sequence }], context });
      }),
    );
    client.invalidateQueries({ queryKey: ["records", model] });
  };

  /** Runs something on the selected records, says so and shows the new values. */
  const onSelected = async (label: string, run: (ids: number[]) => Promise<unknown>) => {
    const ids = [...selected];
    setRunning(true);
    try {
      const result = await run(ids);
      setSelected(new Set());
      if (result && typeof result === "object" && "type" in result) props.onAction?.(result as Action);
      else toast.show({ message: `${label}: ${plural(ids.length, "1 record", "{count} records")}`, tone: "success" });
    } catch (err) {
      toast.show({ message: err instanceof Error ? err.message : String(err), tone: "danger" });
    } finally {
      setRunning(false);
      refresh();
    }
  };
  const selectAll = async () => {
    const ids = await call<number[]>(model, "search", { args: [domain], kwargs: { limit: MAX_SELECTED, order }, context }).catch(() => null);
    if (ids) setSelected(new Set(ids));
  };
  const writable = props.access?.write !== false;
  const batch: MenuEntry[] = (props.batchActions ?? []).map((action) => ({
    label: action.string,
    icon: action.icon ? iconFor(action.icon) : undefined,
    onSelect: async () => {
      if (action.confirm && !(await confirm({ title: action.confirm, confirmLabel: action.string, tone: "primary" }))) return;
      await onSelected(action.string, (ids) => call(model, action.name, { ids, context }));
    },
  }));
  for (const action of (props.recordActions ?? []).filter((made) => made.in_list)) {
    batch.push({
      label: action.name,
      onSelect: async () => {
        if (action.confirm && !(await confirm({ title: action.confirm, confirmLabel: action.name, tone: "primary" }))) return;
        setRunning(true);
        try {
          const run = await runRecordAction(action.id, [...selected], context);
          if (run.state !== "failed") setSelected(new Set());
          toast.show({ message: runMessage(action.name, run), tone: run.state === "failed" ? "danger" : run.state === "partial" ? undefined : "success" });
          if (run.action) props.onAction?.(run.action);
        } catch (err) {
          toast.show({ message: err instanceof Error ? err.message : String(err), tone: "danger" });
        } finally {
          setRunning(false);
          refresh();
        }
      },
    });
  }
  if (writable && fields.active?.store && !fields.active.readonly) {
    const archive = (active: boolean) => () => onSelected(active ? t("Restored") : t("Archived"), (ids) => call(model, "write", { ids, args: [{ active }], context }));
    if (batch.length) batch.push({ type: "separator" });
    batch.push({ label: t("Archive"), icon: ArchiveIcon, onSelect: archive(false) }, { label: t("Restore"), icon: RefreshIcon, onSelect: archive(true) });
  }

  const removeSelected = async () => {
    const ids = [...selected];
    
    const deleted = await confirm({
      title: plural(ids.length, "Delete 1 record?", "Delete {count} records?"),
      message: t("This cannot be undone."),
      confirmLabel: t("Delete"),
      tone: "danger",
      action: () => call(model, "unlink", { ids, context }),
    });
    if (!deleted) return;
    setSelected(new Set());
    client.invalidateQueries({ queryKey: ["records", model] });
    toast.show({ message: plural(ids.length, "1 record deleted", "{count} records deleted"), tone: "success" });
  };

  if (query.error) return <div className="md-error" role="alert">{String((query.error as Error).message)}</div>;
  const editRow = (record: Values | null, index: number) => (
    <EditRow
      key={`edit:${editing?.key}`}
      model={model}
      arch={arch}
      columns={columns}
      fields={fields}
      models={models}
      context={context}
      access={props.access}
      record={record}
      focus={editing?.focus}
      above={virtual.getTotalSize()}
      editing={editor}
      onSaved={() => refresh()}
      onDone={(next) => {
        // Enter goes down the list; after a new row comes another
        const following = record ? records[index + 1]?.id : null;
        if (next && following !== undefined) setEditing((current) => ({ id: following, key: (current?.key ?? 0) + 1 }));
        else setEditing(null);
      }}
    />
  );
  const newRow = editing && editing.id === null ? editRow(null, -1) : null;
  // the choice made: on a phone the top bar counts it and the bar at the bottom acts on it
  const onBar = phone && !props.pick && slots.actions && slots.crumbs;
  const editable = writable && bulkFields(props.allColumns, fields).length > 0;
  const first = batch.find((entry) => (entry.type ?? "item") === "item");
  const main = first && "onSelect" in first && first.icon !== ArchiveIcon ? first : null;
  const phoneSelection =
    onBar && marking ? (
      <>
        {createPortal(
          <div className="md-phone-choosing">
            <button type="button" className="md-icon-button md-back" aria-label={t("Clear the selection")} onClick={stopChoosing}>
              <ChevronLeftIcon />
            </button>
            <strong role="status">{t("{count} selected", { count: selected.size })}</strong>
            {length > selected.size ? (
              <Button variant="link" aria-label={t("Select all {count}", { count: length })} onClick={selectAll}>
                {rich("All {count}", { count: length >= MAX_SELECTED ? MAX_SELECTED.toLocaleString(locale()) : length.toLocaleString(locale()) })}
              </Button>
            ) : null}
          </div>,
          slots.crumbs as HTMLElement,
        )}
        {selected.size
          ? createPortal(
              <div className="md-phone-actions" role="toolbar" aria-label={t("Selection")}>
                <ActionSheet
                  trigger={
                    <button type="button" className="md-icon-button" aria-label={t("More actions")} disabled={running}>
                      <MoreIcon />
                    </button>
                  }
                  entries={[
                    ...batch.filter((entry) => entry !== main),
                    ...(deletable ? [{ label: t("Delete"), icon: TrashIcon, danger: true, onSelect: () => void removeSelected() }] : []),
                  ]}
                />
                {editable ? (
                  <Button variant={main ? "quiet" : "primary"} disabled={running} onClick={() => setBulk(true)}>
                    {t("Edit")}
                  </Button>
                ) : null}
                {main ? (
                  <Button variant="primary" loading={running} onClick={main.onSelect}>
                    {main.label}
                  </Button>
                ) : null}
              </div>,
              slots.actions as HTMLElement,
            )
          : null}
      </>
    ) : null;
  const paged = length > limit || offset > 0;
  const pager = (
    <Pager
      offset={offset}
      limit={limit}
      length={length}
      onChange={(nextOffset, nextLimit) => setPage({ offset: nextOffset, limit: nextLimit, searched })}
    />
  );
  return (
    <div className="md-list">
      {phoneSelection}
      {props.nested ? null : phone && props.pagerTarget ? (
        createPortal(<span className="md-count">{query.data ? plural(length, "1 record", "{count} records", length >= MAX_SELECTED ? { count: `${length.toLocaleString(locale())}+` } : undefined) : ""}</span>, props.pagerTarget)
      ) : props.pagerTarget ? (
        createPortal(pager, props.pagerTarget)
      ) : (
        <div className="md-list-bar">{pager}</div>
      )}
      {sorting ? (
        <SortSheet columns={columns} fields={fields} order={order} onChange={setOrder} onClose={() => setSorting(false)} />
      ) : null}
      {selected.size > 0 && !onBar ? (
        <div className="md-selection-bar md-glass md-capsule" role="toolbar" aria-label={t("Selection")}>
          <span className="md-selection-count">{t("{count} selected", { count: selected.size })}</span>
          {props.pick ? (
            <Button variant="primary" onClick={() => props.pick?.onPick([...selected])}>
              {t("Select {count}", { count: selected.size })}
            </Button>
          ) : (
            <>
              {selected.size === records.length && length > records.length ? (
                <Button variant="link" className="md-select-all" onClick={selectAll}>
                  {rich("Select all {count}", { count: length >= MAX_SELECTED ? `${MAX_SELECTED.toLocaleString(locale())}` : length.toLocaleString(locale()) })}
                </Button>
              ) : null}
              {editable ? (
                <Button variant="quiet" icon={PencilIcon} disabled={running} onClick={() => setBulk(true)}>
                  {t("Edit")}
                </Button>
              ) : null}
              {batch.length ? (
                <Menu
                  label={t("Actions")}
                  entries={batch}
                  trigger={
                    <Button variant="quiet" icon={MoreIcon} loading={running}>
                      {t("Actions")}
                    </Button>
                  }
                />
              ) : null}
              {deletable ? (
                <Button variant="danger" icon={TrashIcon} onClick={removeSelected}>
                  {t("Delete")}
                </Button>
              ) : null}
            </>
          )}
          <button type="button" className="md-icon-button" aria-label={t("Clear the selection")} title={t("Clear the selection")} onClick={() => setSelected(new Set())}>
            <CloseIcon />
          </button>
        </div>
      ) : null}
      {bulk ? (
        <BulkEdit
          model={model}
          columns={props.allColumns}
          fields={fields}
          models={models}
          context={context}
          ids={[...selected]}
          records={records.filter((record) => selected.has(record.id))}
          onClose={() => setBulk(false)}
          onDone={() => {
            setBulk(false);
            setSelected(new Set());
            refresh();
          }}
        />
      ) : null}
      <div className="md-scroll" ref={scroller}>
        <table className="md-table" role="grid" aria-busy={query.isFetching}>
          <thead>
            {table.getHeaderGroups().map((group) => (
              <tr key={group.id}>
                {group.headers.map((header) => (
                  <th key={header.id}>{flexRender(header.column.columnDef.header, header.getContext())}</th>
                ))}
                {buttons.length ? <th className="md-row-actions" aria-label={t("Actions")} /> : null}
                {inPlace ? <th className="md-row-open" /> : null}
              </tr>
            ))}
          </thead>
          <tbody>
            {arch.attrs.editable === "top" ? newRow : null}
            {top > 0 ? <tr style={{ height: top }} aria-hidden="true" /> : null}
            {items.map((item) => {
              const row = rows[item.index];
              const parts = phone ? cardParts(row.original, columns, fields) : null;
              if (editing && editing.id === row.original.id) return editRow(row.original, item.index);
              return (
                <tr
                  key={row.id}
                  ref={virtual.measureElement}
                  data-index={item.index}
                  className={selected.has(row.original.id) ? "md-record md-selected" : "md-record"}
                  data-id={row.original.id}
                  data-choosing={(phone && (marking || Boolean(props.pick))) || undefined}
                  draggable={Boolean(handle) && !phone}
                  tabIndex={phone ? 0 : undefined}
                  aria-selected={phone && marking ? selected.has(row.original.id) : undefined}
                  onKeyDown={(event) => {
                    if (!phone || event.target !== event.currentTarget || (event.key !== " " && event.key !== "Enter")) return;
                    event.preventDefault();
                    if (event.key === " ") toggle(row.original.id);
                    else onOpen(row.original.id, records.map((r) => r.id));
                  }}
                  {...hold.handlers(row.original.id)}
                  onDragStart={() => setDragging(item.index)}
                  onDragOver={(e) => handle && e.preventDefault()}
                  onDrop={() => {
                    if (dragging !== null) reorder(dragging, item.index);
                    setDragging(null);
                  }}
                  onClick={(event) => {
                    if (hold.held()) return; // the finger that chose the card is let go
                    if (phone && marking && !props.pick) toggle(row.original.id);
                    else if (inPlace && writable) void edit(row.original.id, (event.target as HTMLElement).closest<HTMLElement>("td[data-column]")?.dataset.column);
                    else onOpen(row.original.id, records.map((r) => r.id));
                  }}
                >
                  {row.getVisibleCells().map((cell) => (
                    <td
                      key={cell.id}
                      data-column={cell.column.id === "__select" ? undefined : cell.column.id}
                      data-label={names.get(cell.column.id)}
                      data-part={cell.column.id === "__select" ? undefined : parts?.get(cell.column.id)}
                      data-empty={(cell.column.id !== "__select" && isEmpty(row.original[cell.column.id])) || undefined}
                    >
                      {flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </td>
                  ))}
                  {buttons.length ? (
                    <td className="md-row-actions">
                      <RowButtons nodes={buttons} scope={{ ...rowScope, values: normalize(row.original) }} model={model} id={row.original.id} context={context} onAction={props.onAction} disabled={editing !== null} />
                    </td>
                  ) : null}
                  {inPlace ? (
                    <td className="md-row-open" onClick={(event) => event.stopPropagation()}>
                      <button type="button" className="md-icon-button" aria-label={t("Open {id}", { id: row.original.display_name ?? row.original.id })} title={t("Open")} onClick={() => onOpen(row.original.id, records.map((r) => r.id))}>
                        <ExternalIcon size={18} />
                      </button>
                    </td>
                  ) : null}
                </tr>
              );
            })}
            {bottom > 0 ? <tr style={{ height: bottom }} aria-hidden="true" /> : null}
            {arch.attrs.editable === "top" ? null : newRow}
            {query.isLoading ? <SkeletonRows columns={columns.length} rows={props.nested ? 3 : 10} /> : null}
            {!query.isLoading && records.length === 0 && !newRow ? (
              <tr>
                <td colSpan={columns.length + 1 + (inPlace ? 1 : 0) + (buttons.length ? 1 : 0)} className="md-empty">
                  {t("No records")}
                </td>
              </tr>
            ) : null}
          </tbody>
          {sums.length && records.length ? (
            <tfoot>
              <tr>
                <td />
                {columns.map((node) => {
                  const name = node.attrs.name as string;
                  if (!node.attrs.sum && !node.attrs.avg) return <td key={name} />;
                  const values = records.map((r) => Number(r[name] ?? 0));
                  const total = values.reduce((a, b) => a + b, 0);
                  const value = node.attrs.sum ? total : total / values.length;
                  return (
                    <td key={name} className="md-total" title={node.attrs.sum ?? node.attrs.avg} data-label={node.attrs.string ?? fields[name]?.string}>
                      {formatNumber(value, fields[name]?.type === "integer" ? 0 : (fields[name]?.digits?.[1] ?? 2))}
                    </td>
                  );
                })}
              </tr>
            </tfoot>
          ) : null}
        </table>
      </div>
      {phone && !props.nested && props.pagerTarget && paged ? <div className="md-list-more">{pager}</div> : null}
    </div>
  );
}

/** The order of the cards, which have no column titles to press. */
function SortSheet({ columns, fields, order, onChange, onClose }: { columns: ArchNode[]; fields: Fields; order: string | null; onChange: (order: string) => void; onClose: () => void }) {
  const [by = "", way = "asc"] = (order ?? "").split(",")[0].trim().split(/\s+/);
  const sortable = columns.filter((node) => fields[node.attrs.name]?.sortable && node.attrs.widget !== "handle");
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()} variant="bottom" title={t("Sort")}>
      <SegmentedControl
        label={t("Direction")}
        value={way.toLowerCase()}
        options={[
          { value: "asc", label: t("Ascending") },
          { value: "desc", label: t("Descending") },
        ]}
        onChange={(next) => by && onChange(next === "desc" ? t("{by} desc", { by }) : by)}
      />
      <div className="md-choice-list" role="radiogroup" aria-label={t("Sort by")}>
        {sortable.map((node) => {
          const name = node.attrs.name as string;
          return (
            <button key={name} type="button" role="radio" aria-checked={name === by} className="md-sort-choice" onClick={() => onChange(way.toLowerCase() === "desc" ? t("{name} desc", { name }) : name)}>
              {node.attrs.string ?? fields[name]?.string}
              {name === by ? <CheckIcon size={18} /> : null}
            </button>
          );
        })}
      </div>
    </Dialog>
  );
}

/** The range of records shown and the arrows to the next ones; the range can be typed
 * (`1-200` shows 200 records at once). */
export function Pager({ offset, limit, length, onChange }: { offset: number; limit: number; length: number; onChange: (offset: number, limit: number) => void }) {
  const [editing, setEditing] = useState(false);
  const range = `${offset + 1}-${Math.min(offset + limit, length)}`;
  const [draft, setDraft] = useState(range);
  const apply = () => {
    setEditing(false);
    const match = /^\s*(\d+)\s*(?:-\s*(\d+))?\s*$/.exec(draft);
    if (!match) return;
    const first = Math.max(1, Number(match[1]));
    const last = match[2] ? Math.max(first, Number(match[2])) : first + limit - 1;
    onChange(first - 1, Math.min(last - first + 1, 10000));
  };
  return (
    <div className="md-pager" aria-label={t("Pager")} role="group">
      {length === 0 ? (
        <span className="md-pager-range">0</span>
      ) : editing ? (
        <input
          className="md-pager-input"
          aria-label={t("Records shown")}
          autoFocus
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onBlur={apply}
          onKeyDown={(event) => {
            if (event.key === "Enter") apply();
            else if (event.key === "Escape") setEditing(false);
          }}
        />
      ) : (
        <button
          type="button"
          className="md-pager-range"
          aria-label={t("Records {range} of {count}: change", { range, count: length })}
          onClick={() => {
            setDraft(range);
            setEditing(true);
          }}
        >
          {range}
        </button>
      )}
      {length > 0 ? <span className="md-pager-total">/ {length}</span> : null}
      <button type="button" className="md-icon-button md-pager-step" aria-label={t("Previous page")} disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit), limit)}>
        <ChevronLeftIcon />
      </button>
      <button type="button" className="md-icon-button md-pager-step" aria-label={t("Next page")} disabled={offset + limit >= length} onClick={() => onChange(offset + limit, limit)}>
        <ChevronRightIcon />
      </button>
    </div>
  );
}

function Groups(props: ListViewProps & { columns: ArchNode[]; allColumns: ArchNode[]; level: number; domain: unknown[]; path?: string }) {
  const { model, fields, groupBy, level, domain, context, columns, path = "" } = props;
  const spec = groupBy[level];
  const aggregates = ["__count", ...totals(columns)];
  const query = useQuery({
    queryKey: ["records", model, "groups", domain, spec, aggregates, context],
    queryFn: () =>
      call<{ groups: Group[]; length: number }>(model, "read_group_spec", {
        args: [domain, [spec], aggregates],
        context,
      }),
  });
  const [open, setOpen] = useKept<string[]>(`open${path}/${spec}`, []);
  const frame = useRef<HTMLDivElement>(null);
  useKeptScroll("group-scroll", level === 0 && Boolean(query.data), () => frame.current?.closest<HTMLElement>(".md-main") ?? null, JSON.stringify([domain, groupBy]));
  if (query.error) return <div className="md-error" role="alert">{String((query.error as Error).message)}</div>;
  if (query.isLoading) return <Skeleton lines={level ? 2 : 5} label={t("Loading groups")} className="md-groups-loading" />;
  return (
    <div className="md-groups" ref={frame}>
      {(query.data?.groups ?? []).map((group, index) => {
        const key = groupKey(group[spec]);
        const expanded = open.includes(key);
        const inside = `${path}/${spec}=${key}`;
        return (
          <section key={`${key}:${index}`} className="md-group-section" style={{ "--md-group-level": level } as React.CSSProperties}>
            <button
              type="button"
              className="md-group-header"
              aria-expanded={expanded}
              onClick={() => setOpen(expanded ? open.filter((one) => one !== key) : [...open, key])}
            >
              <span className="md-chevron" data-open={expanded} aria-hidden="true">
                <ChevronRightIcon size={16} />
              </span>
              <span className="md-group-label">{groupLabel(fields, spec, group[spec])}</span>
              <span className="md-group-count" aria-label={t("{count} records", { count: group.__count })}>
                {group.__count}
              </span>
              {totals(columns).map((total) => (
                <span key={total} className="md-total">
                  {formatNumber(Number(group[total] ?? 0), 2)}
                </span>
              ))}
            </button>
            {expanded ? (
              level + 1 < groupBy.length ? (
                <Groups {...props} level={level + 1} domain={group.__domain} path={inside} />
              ) : (
                <Records {...props} domain={group.__domain} path={inside} nested />
              )
            ) : null}
          </section>
        );
      })}
    </div>
  );
}

export function ListView(props: ListViewProps) {
  const session = useSession();
  const baseScope: Scope = { context: props.context, uid: session.uid, today: today(session.tz) };
  const [choice, choose] = useColumnChoice(props.model, props.viewId);
  const allColumns = fieldNodes(props.arch).filter(
    (node) =>
      props.fields[node.attrs.name] &&
      // rows are moved by writing their sequence
      (node.attrs.widget !== "handle" || props.access?.write !== false) &&
      !evalFlag(node.attrs.column_invisible, baseScope),
  );
  const chosen = props.pick ? allColumns.filter((node) => node.attrs.optional !== "hide") : chosenColumns(allColumns, choice);
  // the same columns stay the same object: new ones would mount every cell again
  const kept = useRef(chosen);
  if (kept.current.length !== chosen.length || kept.current.some((node, i) => node !== chosen[i])) kept.current = chosen;
  const columns = kept.current;
  const phone = usePhone();
  const [choosingColumns, setChoosingColumns] = useState(false);
  const { command } = props;
  useEffect(() => {
    if (command?.name === "columns") setChoosingColumns(true);
  }, [command]);
  const chooser = phone ? (
    choosingColumns ? <ColumnSheet columns={allColumns} fields={props.fields} choice={choice} onChange={choose} onClose={() => setChoosingColumns(false)} /> : null
  ) : !props.pick && props.pagerTarget ? createPortal(<ColumnChooser columns={allColumns} fields={props.fields} choice={choice} onChange={choose} />, props.pagerTarget) : null;
  // the groupings are part of the key: the groups of another one are other groups
  return (
    <>
      {props.groupBy.length ? (
        <Groups key={props.groupBy.join()} {...props} columns={columns} allColumns={allColumns} level={0} domain={props.domain} />
      ) : (
        <Records {...props} columns={columns} allColumns={allColumns} domain={props.domain} />
      )}
      {chooser}
    </>
  );
}
