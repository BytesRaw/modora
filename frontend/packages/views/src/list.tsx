// SPDX-License-Identifier: Apache-2.0
/** The list view interpreter: TanStack Table columns, virtualized rows, groups. */

import { type Access, type ArchNode, call, type Fields, screen, useKept, useKeptScroll, useSession, today } from "@modora/core";
import { evalFlag, type Scope } from "@modora/expr";
import { formatNumber, normalize } from "@modora/fields";
import { Button, Checkbox, ChevronDownIcon, ChevronLeftIcon, ChevronRightIcon, ChevronUpIcon, CloseIcon, Skeleton, SkeletonRows, TrashIcon, useConfirm, useToast } from "@modora/ui";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ColumnDef, flexRender, getCoreRowModel, useReactTable } from "@tanstack/react-table";
import { useVirtualizer } from "@tanstack/react-virtual";
import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { fieldNodes, readSpec } from "./arch";
import { Field } from "./field";
import { groupLabel } from "./groups";

type Values = Record<string, any>;

/** A stable empty page: TanStack Table resets its state whenever `data` changes identity. */
const NO_RECORDS: Values[] = [];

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

/** No value: such cells leave no blank line in the cards of phones. */
function isEmpty(value: unknown): boolean {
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

function Records(props: ListViewProps & { columns: ArchNode[]; domain: unknown[]; nested?: boolean; path?: string }) {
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
              aria-label="Select all"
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
              aria-label={`Select ${row.original.display_name ?? row.original.id}`}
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
                onClick={() => setOrder(direction === "asc" ? `${name} desc` : name)}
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

  const removeSelected = async () => {
    const ids = [...selected];
    const what = ids.length === 1 ? "this record" : `${ids.length} records`;
    const deleted = await confirm({
      title: `Delete ${what}?`,
      message: "This cannot be undone.",
      confirmLabel: "Delete",
      tone: "danger",
      action: () => call(model, "unlink", { ids, context }),
    });
    if (!deleted) return;
    setSelected(new Set());
    client.invalidateQueries({ queryKey: ["records", model] });
    toast.show({ message: ids.length === 1 ? "Record deleted" : `${ids.length} records deleted`, tone: "success" });
  };

  if (query.error) return <div className="md-error" role="alert">{String((query.error as Error).message)}</div>;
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
      {props.nested ? null : props.pagerTarget ? (
        createPortal(pager, props.pagerTarget)
      ) : (
        <div className="md-list-bar">{pager}</div>
      )}
      {selected.size > 0 ? (
        <div className="md-selection-bar md-glass md-capsule" role="toolbar" aria-label="Selection">
          <span className="md-selection-count">{selected.size} selected</span>
          {props.pick ? (
            <Button variant="primary" onClick={() => props.pick?.onPick([...selected])}>
              Select {selected.size}
            </Button>
          ) : deletable ? (
            <Button variant="danger" icon={TrashIcon} onClick={removeSelected}>
              Delete
            </Button>
          ) : null}
          <button type="button" className="md-icon-button" aria-label="Clear the selection" title="Clear the selection" onClick={() => setSelected(new Set())}>
            <CloseIcon />
          </button>
        </div>
      ) : null}
      <div className="md-scroll" ref={scroller}>
        <table className="md-table" role="grid" aria-busy={query.isFetching}>
          <thead>
            {table.getHeaderGroups().map((group) => (
              <tr key={group.id}>
                {group.headers.map((header) => (
                  <th key={header.id}>{flexRender(header.column.columnDef.header, header.getContext())}</th>
                ))}
              </tr>
            ))}
          </thead>
          <tbody>
            {top > 0 ? <tr style={{ height: top }} aria-hidden="true" /> : null}
            {items.map((item) => {
              const row = rows[item.index];
              return (
                <tr
                  key={row.id}
                  ref={virtual.measureElement}
                  data-index={item.index}
                  className={selected.has(row.original.id) ? "md-record md-selected" : "md-record"}
                  data-id={row.original.id}
                  draggable={Boolean(handle)}
                  onDragStart={() => setDragging(item.index)}
                  onDragOver={(e) => handle && e.preventDefault()}
                  onDrop={() => {
                    if (dragging !== null) reorder(dragging, item.index);
                    setDragging(null);
                  }}
                  onClick={() => onOpen(row.original.id, records.map((r) => r.id))}
                >
                  {row.getVisibleCells().map((cell) => (
                    <td
                      key={cell.id}
                      data-empty={(cell.column.id !== "__select" && isEmpty(row.original[cell.column.id])) || undefined}
                    >
                      {flexRender(cell.column.columnDef.cell, cell.getContext())}
                    </td>
                  ))}
                </tr>
              );
            })}
            {bottom > 0 ? <tr style={{ height: bottom }} aria-hidden="true" /> : null}
            {query.isLoading ? <SkeletonRows columns={columns.length} rows={props.nested ? 3 : 10} /> : null}
            {!query.isLoading && records.length === 0 ? (
              <tr>
                <td colSpan={columns.length + 1} className="md-empty">
                  No records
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
                    <td key={name} className="md-total" title={node.attrs.sum ?? node.attrs.avg}>
                      {formatNumber(value, fields[name]?.type === "integer" ? 0 : (fields[name]?.digits?.[1] ?? 2))}
                    </td>
                  );
                })}
              </tr>
            </tfoot>
          ) : null}
        </table>
      </div>
    </div>
  );
}

/** The range of records shown and the arrows to the next ones; the range can be typed
 * (`1-200` shows 200 records at once). */
function Pager({ offset, limit, length, onChange }: { offset: number; limit: number; length: number; onChange: (offset: number, limit: number) => void }) {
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
    <div className="md-pager" aria-label="Pager" role="group">
      {length === 0 ? (
        <span className="md-pager-range">0</span>
      ) : editing ? (
        <input
          className="md-pager-input"
          aria-label="Records shown"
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
          aria-label={`Records ${range} of ${length}: change`}
          onClick={() => {
            setDraft(range);
            setEditing(true);
          }}
        >
          {range}
        </button>
      )}
      {length > 0 ? <span className="md-pager-total">/ {length}</span> : null}
      <button type="button" className="md-icon-button" aria-label="Previous page" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit), limit)}>
        <ChevronLeftIcon />
      </button>
      <button type="button" className="md-icon-button" aria-label="Next page" disabled={offset + limit >= length} onClick={() => onChange(offset + limit, limit)}>
        <ChevronRightIcon />
      </button>
    </div>
  );
}

function Groups(props: ListViewProps & { columns: ArchNode[]; level: number; domain: unknown[]; path?: string }) {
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
  if (query.isLoading) return <Skeleton lines={level ? 2 : 5} label="Loading groups" className="md-groups-loading" />;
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
              <span className="md-group-count" aria-label={`${group.__count} records`}>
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
  const columns = fieldNodes(props.arch).filter(
    (node) =>
      props.fields[node.attrs.name] &&
      node.attrs.optional !== "hide" &&
      // rows are moved by writing their sequence
      (node.attrs.widget !== "handle" || props.access?.write !== false) &&
      !evalFlag(node.attrs.column_invisible, baseScope),
  );
  // the groupings are part of the key: the groups of another one are other groups
  if (props.groupBy.length) return <Groups key={props.groupBy.join()} {...props} columns={columns} level={0} domain={props.domain} />;
  return <Records {...props} columns={columns} domain={props.domain} />;
}
