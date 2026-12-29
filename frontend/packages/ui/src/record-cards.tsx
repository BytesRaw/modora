// SPDX-License-Identifier: Apache-2.0
/** Rows as cards (`RecordCards`): what `RecordTable` does with rows, where cards read better.
 * A card opens with a click or Enter and moves by its handle, with the mouse, a finger or the
 * keyboard. */

import { t } from "@modora/i18n";
import { type ReactNode, useRef, useState } from "react";
import { cx } from "./cx";
import { PlusIcon, TrashIcon } from "./icons";
import { capital, DragHandle, type RecordRows } from "./table";

export interface RecordCardsProps<R> extends RecordRows<R> {
  /** What a card shows. */
  card: (row: R, index: number) => ReactNode;
  /** The name of a row, read with its card. */
  nameOf: (row: R) => string;
}

export function RecordCards<R>({ label, rows, rowKey, card, nameOf, onMove, onRemove, onOpen, onAdd, addLabel = t("Add a line"), readOnly = false, rowName = "line", before = 0, count = rows.length, empty, className }: RecordCardsProps<R>) {
  const list = useRef<HTMLUListElement>(null);
  const [dragging, setDragging] = useState<number | null>(null);
  const [target, setTarget] = useState<number | null>(null);
  const [announce, setAnnounce] = useState("");
  const movable = Boolean(onMove) && !readOnly;

  /** The card nearest to a point: cards may stand in several columns. */
  const cardAt = (x: number, y: number): number => {
    const distances = Array.from(list.current?.children ?? []).map((item) => {
      const box = item.getBoundingClientRect();
      const dx = Math.max(box.left - x, 0, x - box.right);
      const dy = Math.max(box.top - y, 0, y - box.bottom);
      return Math.hypot(dx, dy);
    });
    return Math.max(0, distances.indexOf(Math.min(...distances)));
  };
  const move = (from: number, to: number) => {
    if (from === to || to < 0 || to >= rows.length) return;
    onMove?.(from, to);
    setAnnounce(t("{rowName} moved to position {to} of {count}.", { rowName: capital(rowName), to: before + to + 1, count }));
    requestAnimationFrame(() => list.current?.querySelectorAll<HTMLElement>(".md-drag-handle")[to]?.focus());
  };
  const rest = () => {
    setDragging(null);
    setTarget(null);
  };

  return (
    <div className={cx("md-record-cards", className)}>
      <ul ref={list} aria-label={label}>
        {rows.map((row, index) => (
          <li key={rowKey(row)}>
            <article
              className={cx("md-card md-line-card", dragging === index && "md-card-lifted", dragging !== null && dragging !== index && target === index && "md-card-target")}
              tabIndex={onOpen ? 0 : undefined}
              aria-label={`${capital(rowName)} ${before + index + 1}: ${nameOf(row)}`}
              onClick={onOpen ? (event) => !(event.target as HTMLElement).closest("a, button") && onOpen(row, index) : undefined}
              onKeyDown={(event) => {
                if (event.key !== "Enter" || event.target !== event.currentTarget || !onOpen) return;
                event.preventDefault();
                onOpen(row, index);
              }}
            >
              <div className="md-line-card-body">{card(row, index)}</div>
              {movable || (onRemove && !readOnly) ? (
                <div className="md-line-card-tools">
                  {movable ? (
                    <DragHandle
                      label={t("Move {rowName} {index}", { rowName, index: before + index + 1 })}
                      onKeyMove={(delta) => move(index, index + delta)}
                      onDragStart={() => {
                        setDragging(index);
                        setTarget(index);
                      }}
                      onDragMove={(y, x) => setTarget(cardAt(x, y))}
                      onDragEnd={(y, x) => {
                        const to = cardAt(x, y);
                        rest();
                        move(index, to);
                      }}
                      onDragCancel={rest}
                    />
                  ) : null}
                  {onRemove && !readOnly ? (
                    <button type="button" className="md-icon-btn md-icon-btn-danger" aria-label={t("Delete {rowName} {index}", { rowName, index: before + index + 1 })} title={t("Delete")} onClick={() => onRemove(row, index)}>
                      <TrashIcon size={18} />
                    </button>
                  ) : null}
                </div>
              ) : null}
            </article>
          </li>
        ))}
      </ul>
      {!rows.length && empty ? <div className="md-record-table-empty">{empty}</div> : null}
      {onAdd && !readOnly ? (
        <button type="button" className="md-btn md-btn-link md-record-table-add" onClick={onAdd}>
          <PlusIcon size={18} />
          {addLabel}
        </button>
      ) : null}
      <span className="md-visually-hidden" aria-live="assertive">
        {announce}
      </span>
    </div>
  );
}
