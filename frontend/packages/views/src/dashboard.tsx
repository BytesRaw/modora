// SPDX-License-Identifier: Apache-2.0
/** The dashboard view interpreter (PLAN P13.5): numbers, charts and short lists, each read
 * with one question of its own, all asked at once, so a slow one holds up no other. A click
 * opens the records behind a number. */

import { type Action, type ArchNode, call, type Fields, onRecordsChanged, today, useSession } from "@modora/core";
import { evalAttr, type Scope } from "@modora/expr";
import { ArrowDownIcon, ArrowUpIcon, cx, EmptyState, iconFor, Skeleton } from "@modora/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useEffect, useMemo } from "react";
import { type Aggregate, COUNT, formatMeasure, measure, measuresOf } from "./analysis";
import { WideTable } from "./analysis-bar";
import { andDomains, fieldNodes, readSpec } from "./arch";
import { bound, changeOf, comparedPeriods, lastStart, spanLabel, type Unit } from "./dashboard-data";
import { Field } from "./field";
import { drawnMeasures, GraphFigure, graphStart, useGraph } from "./graph";
import { PivotView } from "./pivot";

/** What an action opened from a tile shows: some of its records, or one. */
export interface Drill {
  conditions: unknown[];
  label: string;
  id?: number;
}

export interface DashboardViewProps {
  model: string;
  arch: ArchNode;
  models: Record<string, Fields>;
  /** The action's own domain: it limits what is counted of the view's model. */
  domain: unknown[];
  context: Record<string, unknown>;
  /** The records behind a number of the view's model, listed. */
  onDrill: (conditions: unknown[], label: string) => void;
  /** One of them, in its form. */
  onOpen: (id: number, ids: number[]) => void;
  onAction: (action: Action | string, drill?: Drill) => void;
}

interface TileProps extends Omit<DashboardViewProps, "arch" | "onAction"> {
  /** Whether a click opens anything. */
  opens: boolean;
  node: ArchNode;
  fields: Fields;
  scope: Scope;
}

const REFRESH = 5 * 60_000;

export function DashboardView(props: DashboardViewProps) {
  const { model, arch, models, domain, context } = props;
  const session = useSession();
  const client = useQueryClient();
  const scope = useMemo<Scope>(() => ({ context, uid: session.uid, today: today(session.tz) }), [context, session.uid, session.tz]);
  useEffect(
    () => onRecordsChanged((changed) => {
      for (const name of changed) client.invalidateQueries({ queryKey: ["records", name] });
    }),
    [client],
  );
  const tiles = arch.children.map((node, i) => {
    const of = (node.attrs.model as string | undefined) ?? model;
    const own = evalAttr(node.attrs.domain, scope);
    const within = andDomains(of === model ? domain : [], Array.isArray(own) ? own : []);
    const Tile = node.tag === "kpi" ? Kpi : ViewTile;
    return { kpi: node.tag === "kpi", element: <Tile key={i} models={models} context={context} node={node} model={of} fields={models[of] ?? {}} domain={within} scope={scope} {...clicks(props, node, of)} /> };
  });
  const [numbers, views] = [tiles.filter((tile) => tile.kpi), tiles.filter((tile) => !tile.kpi)];
  return (
    <div className="md-dash">
      {numbers.length ? <div className="md-dash-numbers">{numbers.map((tile) => tile.element)}</div> : null}
      {views.length ? <div className="md-dash-tiles">{views.map((tile) => tile.element)}</div> : null}
    </div>
  );
}

/** What clicks on a tile open: its `action`, or the views of the dashboard's own model. */
function clicks(props: DashboardViewProps, node: ArchNode, of: string): Pick<TileProps, "opens" | "onDrill" | "onOpen"> {
  const action = node.attrs.action as string | undefined;
  if (action) {
    return {
      opens: true,
      onDrill: (conditions, label) => props.onAction(action, { conditions, label }),
      onOpen: (id) => props.onAction(action, { conditions: [], label: "", id }),
    };
  }
  if (of === props.model) return { opens: true, onDrill: props.onDrill, onOpen: props.onOpen };
  return { opens: false, onDrill: () => {}, onOpen: () => {} };
}

// ------------------------------------------------------------------ numbers

interface KpiValues {
  value: number | null;
  previous?: number | null;
}

function Kpi(props: TileProps) {
  const { node, model, fields, domain, context, opens, onDrill } = props;
  const { string: title, date, good = "up" } = node.attrs;
  const shown = node.attrs.measure ? measure(fields, node.attrs.measure, (node.attrs.aggregate as Aggregate) ?? "sum") : COUNT;
  const unit = (node.attrs.period as Unit | undefined) ?? "month";
  const spans = date ? comparedPeriods(unit) : null;
  const type = date ? fields[date]?.type : "";
  const [period, previous] = spans ? [spans.current, spans.previous].map((span) => span.map((day) => bound(day, type))) : [null, null];
  const query = useQuery({
    queryKey: ["records", model, "kpi", shown.key, domain, date ?? null, period, previous, context],
    queryFn: () => call<KpiValues>(model, "aggregate_spec", { args: [shown.key, domain], kwargs: { date: date ?? null, period, previous }, context, together: true }),
    refetchInterval: REFRESH,
  });
  const values = query.data;
  const change = values && spans ? changeOf(values.value, values.previous ?? null) : null;
  const Icon = node.attrs.icon ? iconFor(node.attrs.icon, "dashboard") : null;
  const Arrow = change?.direction === "down" ? ArrowDownIcon : ArrowUpIcon;
  const text = values ? formatMeasure(values.value ?? 0, shown, fields) : "–";
  const conditions = andDomains(domain, period ? [[date, ">=", period[0]], [date, "<", period[1]]] : []);
  return (
    <button type="button" className="md-dash-tile md-kpi" aria-busy={query.isPending || undefined} disabled={!opens} onClick={() => onDrill(conditions, title)}>
      <span className="md-kpi-title">
        {Icon ? <Icon size={18} /> : null}
        {title}
      </span>
      {query.error ? <span className="md-kpi-error">{(query.error as Error).message}</span> : <span className="md-kpi-value">{text}</span>}
      {change && spans ? (
        <span className={cx("md-kpi-change", change.direction !== "same" && (change.direction === good ? "md-kpi-good" : "md-kpi-bad"))}>
          {change.direction === "same" ? "No change" : (
            <span className="md-kpi-delta">
              <Arrow size={14} />
              {change.ratio === null ? "New" : new Intl.NumberFormat(undefined, { style: "percent", maximumFractionDigits: 1, signDisplay: "exceptZero" }).format(change.ratio)}
            </span>
          )}
          <span className="md-kpi-than">against {spanLabel(spans.previous)}</span>
        </span>
      ) : null}
    </button>
  );
}

// ------------------------------------------------------------------ views

function ViewTile(props: TileProps) {
  const { node, model, fields, opens, onDrill } = props;
  const { string: title, date, last, width = 1 } = node.attrs;
  const domain = useMemo(
    () => (date && last ? andDomains(props.domain, [[date, ">=", bound(lastStart(last), fields[date]?.type ?? "")]]) : props.domain),
    [props.domain, date, last, fields],
  );
  const view = node.children[0];
  const inner: ReactNode =
    view.tag === "graph" ? (
      <GraphTile {...props} view={view} domain={domain} title={title} onDrill={(conditions, label) => onDrill(andDomains(domain, conditions), label)} />
    ) : view.tag === "pivot" ? (
      <PivotView compact model={model} arch={view} fields={fields} domain={domain} context={props.context} groupBy={[]} title={title} onDrill={(conditions, label) => onDrill(andDomains(domain, conditions), label)} />
    ) : (
      <ListTile {...props} view={view} domain={domain} />
    );
  return (
    <section className={cx("md-dash-tile", `md-dash-wide-${width}`)} aria-label={title}>
      <h2 className="md-dash-title">
        {opens ? <button type="button" onClick={() => onDrill(domain, title)}>{title}</button> : title}
        {last ? <span className="md-dash-last">Last {last}</span> : null}
      </h2>
      {inner}
    </section>
  );
}

type InnerProps = TileProps & { view: ArchNode };

function GraphTile({ view, model, fields, domain, context, title, onDrill }: InnerProps & { title: string }) {
  const state = useMemo(() => graphStart(view, fields, []), [view, fields]);
  const shown = useMemo(() => drawnMeasures(state, measuresOf(view, fields)), [view, fields, state]);
  const { query, points } = useGraph({ model, fields, domain, context, state, measures: shown });
  if (query.error) return <div className="md-error" role="alert">{(query.error as Error).message}</div>;
  if (!points) return <Skeleton lines={6} label={`Loading ${title}`} />;
  return <GraphFigure points={points} state={state} measure={shown[0]} fields={fields} label={title} height={220} onDrill={onDrill} />;
}

function ListTile({ view, model, fields, models, domain, context, scope, opens, onOpen }: InnerProps) {
  const spec = useMemo(() => readSpec(view, fields, models), [view, fields, models]);
  const columns = fieldNodes(view).filter((one) => fields[one.attrs.name]);
  const limit = Number(view.attrs.limit ?? 5);
  const order = (view.attrs.default_order as string | undefined) ?? null;
  const query = useQuery({
    queryKey: ["records", model, "tile", domain, order, limit, spec, context],
    queryFn: () => call<{ records: Record<string, any>[] }>(model, "search_read_spec", { args: [spec], kwargs: { domain, limit, order, count_limit: 0 }, context, together: true }),
    refetchInterval: REFRESH,
  });
  if (query.error) return <div className="md-error" role="alert">{(query.error as Error).message}</div>;
  if (!query.data) return <Skeleton lines={limit} />;
  const { records } = query.data;
  if (!records.length) return <EmptyState title="Nothing to show" />;
  return (
    <WideTable className="md-dash-list">
      <table>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.attrs.name} scope="col" className={cx(isNumber(fields, column) && "md-dash-number")}>
                {column.attrs.string ?? fields[column.attrs.name].string}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {records.map((record) => (
            <tr key={record.id}>
              {columns.map((column, i) => {
                const value = <Field node={column} model={model} id={record.id} values={record} fields={fields} models={models} scope={{ ...scope, values: record }} mode="list" readonly />;
                return (
                  <td key={column.attrs.name} className={cx(isNumber(fields, column) && "md-dash-number")}>
                    {i === 0 && opens ? (
                      <button type="button" onClick={() => onOpen(record.id, records.map((one) => one.id))}>
                        {value}
                      </button>
                    ) : (
                      value
                    )}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </WideTable>
  );
}

function isNumber(fields: Fields, node: ArchNode): boolean {
  return ["integer", "float", "monetary"].includes(fields[node.attrs.name]?.type) && !node.attrs.widget;
}
