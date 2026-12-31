// SPDX-License-Identifier: Apache-2.0
/** Rows edited in place (`RecordTable`) and the handle that reorders them (`DragHandle`): by
 * dragging with the mouse or a finger, or with the keyboard (focus the handle, Alt+Arrow
 * Up/Down, or Space to pick the row up, the arrows to move it and Space to put it down). The
 * new position is announced. */

import { t } from "@modora/i18n";
import { type KeyboardEvent, type PointerEvent, type ReactNode, useRef, useState } from "react";
import { cx } from "./cx";
import { ExternalIcon, GripIcon, PlusIcon, TrashIcon } from "./icons";

export interface Column<R> {
  key: string;
  header: ReactNode;
  cell: (row: R, index: number) => ReactNode;
  align?: "start" | "end";
  width?: string;
  /** At least this wide: a narrow table scrolls sideways instead of squeezing it. */
  minWidth?: string;
  /** Under the column, over all rows. */
  total?: ReactNode;
}

/** What the rows of a table and the cards of a board have in common. */
export interface RecordRows<R> {
  label: string;
  rows: R[];
  rowKey: (row: R) => string | number;
  /** Rows can be reordered: called with the row's old and new index. */
  onMove?: (from: number, to: number) => void;
  onRemove?: (row: R, index: number) => void;
  onOpen?: (row: R, index: number) => void;
  onAdd?: () => void;
  addLabel?: string;
  /** Other kinds of rows to add, beside the first. */
  adds?: { label: string; onAdd: () => void }[];
  readOnly?: boolean;
  /** What a row is called in announcements and button labels ("line"). */
  rowName?: string;
  /** With only a page of the rows here: how many come before them, and how many there are. */
  before?: number;
  count?: number;
  empty?: ReactNode;
  className?: string;
}

/** Rows open from a button at their end, with `openRow` also by a click anywhere. */
export interface RecordTableProps<R> extends RecordRows<R> {
  columns: Column<R>[];
  openRow?: boolean;
  /** A row that is one text across the table, a heading or a note, instead of its columns. */
  wide?: (row: R) => { content: ReactNode; heading: boolean } | undefined;
}

export function RecordTable<R>({
  label,
  rows,
  rowKey,
  columns,
  onMove,
  onRemove,
  onOpen,
  openRow = false,
  wide,
  onAdd,
  addLabel = t("Add a line"),
  adds,
  readOnly = false,
  rowName = "line",
  before = 0,
  count = rows.length,
  empty,
  className,
}: RecordTableProps<R>) {
  const body = useRef<HTMLTableSectionElement>(null);
  const [dragging, setDragging] = useState<number | null>(null);
  const [target, setTarget] = useState<number | null>(null);
  const [announce, setAnnounce] = useState("");
  const movable = Boolean(onMove) && !readOnly;
  const removable = Boolean(onRemove) && !readOnly;

  const rowAt = (clientY: number): number => {
    const items = Array.from(body.current?.querySelectorAll<HTMLTableRowElement>(":scope > tr") ?? []);
    for (let i = 0; i < items.length; i++) {
      const box = items[i].getBoundingClientRect();
      if (clientY < box.top + box.height / 2) return i;
    }
    return Math.max(0, items.length - 1);
  };

  const move = (from: number, to: number) => {
    if (from === to || to < 0 || to >= rows.length) return;
    onMove?.(from, to);
    setAnnounce(t("{rowName} moved to position {to} of {count}.", { rowName: capital(rowName), to: before + to + 1, count }));
    requestAnimationFrame(() => body.current?.querySelectorAll<HTMLElement>(".md-drag-handle")[to]?.focus());
  };

  return (
    <div className={cx("md-record-table", className)}>
      <table aria-label={label}>
        <thead>
          <tr>
            {movable ? <th className="md-col-handle" aria-label={t("Order")} /> : null}
            {columns.map((column) => (
              <th key={column.key} style={{ width: column.width, minWidth: column.minWidth }} className={column.align === "end" ? "md-num" : undefined}>
                {column.header}
              </th>
            ))}
            {removable || onOpen ? <th className={cx("md-col-actions", removable && onOpen && "md-col-actions-2")} aria-label={t("Actions")} /> : null}
          </tr>
        </thead>
        <tbody ref={body}>
          {rows.map((row, index) => (
            <tr
              key={rowKey(row)}
              onClick={onOpen && openRow ? (event) => !(event.target as HTMLElement).closest("a, button, input, .md-col-handle, .md-col-actions") && onOpen(row, index) : undefined}
              className={cx(onOpen && openRow && "md-row-opens", dragging === index && "md-row-moving", target === index && dragging !== null && dragging !== index && "md-row-target")}
            >
              {movable ? (
                <td className="md-col-handle">
                  <DragHandle
                    label={t("Move {rowName} {index}", { rowName, index: before + index + 1 })}
                    onKeyMove={(delta) => move(index, index + delta)}
                    onDragStart={() => {
                      setDragging(index);
                      setTarget(index);
                    }}
                    onDragMove={(y) => setTarget(rowAt(y))}
                    onDragEnd={(y) => {
                      const to = rowAt(y);
                      setDragging(null);
                      setTarget(null);
                      move(index, to);
                    }}
                    onDragCancel={() => {
                      setDragging(null);
                      setTarget(null);
                    }}
                  />
                </td>
              ) : null}
              {(() => {
                const text = wide?.(row);
                if (text) {
                  return (
                    <td colSpan={columns.length} className={text.heading ? "md-line-heading" : "md-line-note"}>
                      {text.content}
                    </td>
                  );
                }
                return columns.map((column) => (
                  <td key={column.key} className={column.align === "end" ? "md-num" : undefined}>
                    {column.cell(row, index)}
                  </td>
                ));
              })()}
              {removable || onOpen ? (
                <td className="md-col-actions">
                  {onOpen ? (
                    <button type="button" className="md-icon-btn md-row-opener" aria-label={t("Open {rowName} {index}", { rowName, index: before + index + 1 })} title={t("Open")} onClick={() => onOpen(row, index)}>
                      <ExternalIcon size={18} />
                    </button>
                  ) : null}
                  {removable ? (
                    <button
                      type="button"
                      className="md-icon-btn md-icon-btn-danger md-row-remove"
                      aria-label={t("Delete {rowName} {index}", { rowName, index: before + index + 1 })}
                      title={t("Delete")}
                      onClick={() => onRemove?.(row, index)}
                    >
                      <TrashIcon size={18} />
                    </button>
                  ) : null}
                </td>
              ) : null}
            </tr>
          ))}
        </tbody>
        {rows.length && columns.some((column) => column.total !== undefined) ? (
          <tfoot>
            <tr>
              {movable ? <td /> : null}
              {columns.map((column) => (
                <td key={column.key} className={column.align === "end" ? "md-num" : undefined}>
                  {column.total}
                </td>
              ))}
              {removable || onOpen ? <td /> : null}
            </tr>
          </tfoot>
        ) : null}
      </table>
      {!rows.length && empty ? <div className="md-record-table-empty">{empty}</div> : null}
      <AddRows onAdd={onAdd} addLabel={addLabel} adds={adds} readOnly={readOnly} />
      <span className="md-visually-hidden" aria-live="assertive">
        {announce}
      </span>
    </div>
  );
}

/** The buttons under the rows that add one: a row as the others, then the other kinds. */
export function AddRows({ onAdd, addLabel = t("Add a line"), adds = [], readOnly }: Pick<RecordRows<unknown>, "onAdd" | "addLabel" | "adds" | "readOnly">) {
  if (!onAdd || readOnly) return null;
  const buttons = [{ label: addLabel, onAdd }, ...adds].map((one) => (
    <button key={one.label} type="button" className="md-btn md-btn-link md-record-table-add" onClick={one.onAdd}>
      <PlusIcon size={18} />
      {one.label}
    </button>
  ));
  return adds.length ? <div className="md-record-table-adds">{buttons}</div> : buttons[0];
}

export function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export interface DragHandleProps {
  label: string;
  /** Move by the keyboard: -1 up, +1 down. */
  onKeyMove?: (delta: number) => void;
  onDragStart?: () => void;
  /** Where the pointer is while dragging. */
  onDragMove?: (clientY: number, clientX: number) => void;
  onDragEnd?: (clientY: number, clientX: number) => void;
  onDragCancel?: () => void;
  disabled?: boolean;
}

export function DragHandle({ label, onKeyMove, onDragStart, onDragMove, onDragEnd, onDragCancel, disabled = false }: DragHandleProps) {
  const [lifted, setLifted] = useState(false);
  const pointer = useRef<number | null>(null);
  const onKeyDown = (event: KeyboardEvent) => {
    if (disabled) return;
    if (event.key === " " || event.key === "Enter") {
      event.preventDefault();
      setLifted((value) => !value);
    } else if ((event.key === "ArrowUp" || event.key === "ArrowDown") && (lifted || event.altKey)) {
      event.preventDefault();
      onKeyMove?.(event.key === "ArrowUp" ? -1 : 1);
    } else if (event.key === "Escape" && lifted) {
      setLifted(false);
    }
  };
  const onPointerDown = (event: PointerEvent<HTMLButtonElement>) => {
    if (disabled || event.button !== 0) return;
    event.preventDefault();
    pointer.current = event.pointerId;
    event.currentTarget.setPointerCapture(event.pointerId);
    onDragStart?.();
  };
  return (
    <button
      type="button"
      className={cx("md-drag-handle", lifted && "md-lifted")}
      aria-label={label}
      aria-pressed={lifted}
      aria-roledescription="drag handle"
      aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown"
      title={t("{label} (drag, or Alt+Arrow keys)", { label })}
      disabled={disabled}
      onKeyDown={onKeyDown}
      onBlur={() => setLifted(false)}
      onPointerDown={onPointerDown}
      onPointerMove={(event) => pointer.current === event.pointerId && onDragMove?.(event.clientY, event.clientX)}
      onPointerUp={(event) => {
        if (pointer.current !== event.pointerId) return;
        pointer.current = null;
        onDragEnd?.(event.clientY, event.clientX);
      }}
      onPointerCancel={() => {
        pointer.current = null;
        onDragCancel?.();
      }}
    >
      <GripIcon size={16} />
    </button>
  );
}
