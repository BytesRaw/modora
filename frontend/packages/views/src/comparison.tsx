// SPDX-License-Identifier: Apache-2.0
/** The answers of several suppliers side by side (`widget="comparison"` on a Json field of a
 * purchase request): a row for each thing needed, a column for each supplier. One answer of a
 * row is chosen by pressing it. On a phone each row is a card with the answers below each other.
 * Amounts and names come as text from the server (`purchasing.request._compare`). */

import { call, registry } from "@modora/core";
import { type FieldProps, useRecordServices } from "@modora/fields";
import { plural, t } from "@modora/i18n";
import { Button, cx, useToast } from "@modora/ui";
import { useState } from "react";

interface Cell {
  order: number;
  line: number | null;
  kind: "given" | "remembered" | "refused" | "none";
  total: string;
  price: string;
  days: number;
  remark: string;
  picked: boolean;
  ordered: boolean;
  /** The order it is on can still be changed. */
  open: boolean;
  cheapest?: boolean;
  fastest?: boolean;
}

interface Comparison {
  suppliers: {
    id: number;
    name: string;
    number: string;
    state: string;
    status: string;
    note: string;
    offers: string;
    total: string;
    days: number;
  }[];
  rows: { id: number; label: string; quantity: string; cells: Cell[] }[];
  open: boolean;
  picked: string;
  ready: boolean;
}

export function ComparisonField({ value, record }: FieldProps) {
  const toast = useToast();
  const records = useRecordServices();
  const [busy, setBusy] = useState(false);
  const table = value as Comparison | null;
  if (!table || !record.id) return null;
  const run = async (method: string, args: unknown[] = []) => {
    setBusy(true);
    try {
      await call(record.model, method, { ids: [record.id as number], args });
      await record.link?.reload();
    } catch (error) {
      toast.show({ message: error instanceof Error ? error.message : String(error), tone: "danger" });
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="md-compare" aria-label={t("Compare the answers")}>
      <header className="md-compare-head">
        <strong>{t("Compare the answers")}</strong>
        <span className="md-compare-sum" role="status">
          {table.picked}
        </span>
        {table.open ? (
          <span className="md-compare-actions">
            <Button size="sm" disabled={busy} onClick={() => run("action_pick_best", ["cheapest"])}>
              {t("Cheapest")}
            </Button>
            <Button size="sm" disabled={busy} onClick={() => run("action_pick_best", ["single"])}>
              {t("One supplier")}
            </Button>
            <Button size="sm" disabled={busy} onClick={() => run("action_pick_best", ["fastest"])}>
              {t("Fastest")}
            </Button>
            <Button size="sm" variant="primary" disabled={busy || !table.ready} onClick={() => run("action_order")}>
              {t("Order what is chosen")}
            </Button>
          </span>
        ) : null}
      </header>
      <div className="md-compare-scroll">
        <table>
          <thead>
            <tr>
              <th scope="col">{t("What is needed")}</th>
              {table.suppliers.map((supplier) => (
                <th key={supplier.id} scope="col">
                  <button type="button" className="md-compare-supplier" disabled={!records} onClick={() => records?.openRecord("purchasing.order", supplier.id)}>
                    {supplier.name}
                  </button>
                  <span>
                    {supplier.number} · {supplier.status}
                  </span>
                  {supplier.note ? <span>{supplier.note}</span> : null}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {table.rows.map((row) => (
              <tr key={row.id}>
                <th scope="row">
                  {row.label}
                  <span>{row.quantity}</span>
                </th>
                {row.cells.map((cell, index) => (
                  <td key={cell.order}>
                    <Answer
                      cell={cell}
                      supplier={table.suppliers[index].name}
                      what={row.label}
                      disabled={busy || !table.open || !cell.open || row.cells.some((other) => other.ordered)}
                      onPick={() => run("action_pick", [cell.line, !cell.picked])}
                    />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <th scope="row">{t("All of it")}</th>
              {table.suppliers.map((supplier) => (
                <td key={supplier.id}>
                  <span className="md-compare-who">{supplier.name}</span>
                  <strong>{supplier.total || "–"}</strong>
                  <span>
                    {t("Offers {offers}", { offers: supplier.offers })}
                    {supplier.days ? ` · ${plural(supplier.days, "1 day", "{count} days")}` : ""}
                  </span>
                </td>
              ))}
            </tr>
          </tfoot>
        </table>
      </div>
    </section>
  );
}

function Answer({ cell, supplier, what, disabled, onPick }: { cell: Cell; supplier: string; what: string; disabled: boolean; onPick: () => void }) {
  const offered = cell.kind === "given" || cell.kind === "remembered";
  if (!offered) {
    return (
      <span className="md-compare-none">
        <span className="md-compare-who">{supplier}</span>
        {cell.kind === "refused" ? t("Does not have it") : t("No price yet")}
        {cell.remark ? <span>{cell.remark}</span> : null}
      </span>
    );
  }
  return (
    <button
      type="button"
      className={cx("md-compare-answer", (cell.picked || cell.ordered) && "md-compare-picked")}
      aria-pressed={cell.picked || cell.ordered}
      disabled={disabled}
      onClick={onPick}
    >
      <span className="md-visually-hidden">{t("{what} from {supplier}:", { what, supplier })}</span>
      <span className="md-compare-who" aria-hidden="true">
        {supplier}
      </span>
      <strong>{cell.total}</strong>
      <span>
        {t("{price} each", { price: cell.price })}
        {cell.days ? ` · ${plural(cell.days, "1 day", "{count} days")}` : ""}
      </span>
      {cell.kind === "remembered" ? <span>{t("Their last price")}</span> : null}
      {cell.remark ? <span>{cell.remark}</span> : null}
      {cell.ordered || cell.cheapest || cell.fastest ? (
        <span className="md-compare-tags">
          {cell.ordered ? <em>{t("Ordered")}</em> : null}
          {cell.cheapest ? <em>{t("Cheapest")}</em> : null}
          {cell.fastest ? <em>{t("Fastest")}</em> : null}
        </span>
      ) : null}
    </button>
  );
}

registry.fields.add("comparison", ComparisonField);
