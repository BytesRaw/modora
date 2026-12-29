// SPDX-License-Identifier: Apache-2.0
/** The graph view interpreter: bars, lines or a ring of the groups one `read_group_spec`
 * gives. The charts (`@modora/charts`) load when the first one shows. */

import { t } from "@modora/i18n";
import { type ArchNode, type Fields, useKept } from "@modora/core";
import type { ChartType } from "@modora/charts";
import { BarChartIcon, Button, Checkbox, EmptyState, LineChartIcon, PieChartIcon, SegmentedControl, Skeleton, TableIcon } from "@modora/ui";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { lazy, Suspense, useEffect, useMemo } from "react";
import { adds, aggregatesOf, availableMeasures, formatMeasure, groupingsOf, loadGroups, type Measure, measuresOf } from "./analysis";
import { AnalysisBar, type AnalysisProps, GroupingChips, MeasureMenu, WideTable } from "./analysis-bar";
import { graphPoints, type GraphPoints } from "./graph-data";
import { specLabel } from "./groups";

const Chart = lazy(() => import("@modora/charts").then((charts) => ({ default: charts.Chart })));

const TYPES: { value: ChartType; label: string; icon: typeof BarChartIcon; iconOnly: true }[] = [
  { value: "bar", label: t("Bars"), icon: BarChartIcon, iconOnly: true },
  { value: "line", label: t("Lines"), icon: LineChartIcon, iconOnly: true },
  { value: "pie", label: t("Pie"), icon: PieChartIcon, iconOnly: true },
];

export interface GraphState {
  type: ChartType;
  stacked: boolean;
  cumulative: boolean;
  measures: string[];
  groups: string[];
  table: boolean;
  from: string;
}

export function graphStart(arch: ArchNode, fields: Fields, groupBy: string[]): GraphState {
  const own = groupingsOf(arch, fields, "group", true);
  return {
    type: (arch.attrs.type as ChartType) ?? "bar",
    stacked: arch.attrs.stacked !== false,
    cumulative: arch.attrs.cumulative === true,
    measures: measuresOf(arch, fields).map((one) => one.key),
    groups: (groupBy.length ? groupBy : own).slice(0, 2),
    table: false,
    from: groupBy.join(),
  };
}

/** The points of a graph, read with one question. */
export function useGraph(options: { model: string; fields: Fields; domain: unknown[]; context: Record<string, unknown>; state: Pick<GraphState, "type" | "cumulative" | "groups">; measures: Measure[] }) {
  const { model, fields, domain, context, state, measures } = options;
  const shown = measures.map((one) => one.key).join();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const aggregates = useMemo(() => aggregatesOf(measures), [shown]);
  const groupings = state.type === "pie" ? state.groups.slice(0, 1) : state.groups;
  const query = useQuery({
    queryKey: ["records", model, "groups", domain, groupings, aggregates, context],
    queryFn: () => loadGroups(model, domain, groupings, aggregates, context),
    placeholderData: keepPreviousData,
  });
  const groups = query.isPlaceholderData ? undefined : query.data;
  const points = useMemo(
    () => (groups ? graphPoints({ fields, groups, groupings, measures, aggregates, type: state.type, cumulative: state.cumulative }) : null),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [groups, fields, groupings.join(), shown, state.type, state.cumulative],
  );
  return { query, points };
}

/** The drawing of a graph, or its numbers as a table. */
export function GraphFigure({ points, state, measure, fields, label, height, onDrill }: { points: GraphPoints; state: Pick<GraphState, "type" | "stacked" | "groups" | "table">; measure: Measure; fields: Fields; label: string; height?: number; onDrill: AnalysisProps["onDrill"] }) {
  const format = (value: number) => formatMeasure(value, measure, fields);
  const pick = (series: number, point: number) => {
    const names = [points.labels[point], ...(points.series.length > 1 ? [points.series[series].name] : [])];
    onDrill(points.conditions(series, point), names.join(" · "));
  };
  if (!points.labels.length || points.series.every((one) => one.values.every((value) => value === null))) return <EmptyState title={t("Nothing to show")} />;
  if (state.table) {
    return (
      <WideTable className="md-scroll md-pivot-scroll">
        <table className="md-table md-pivot" aria-label={label}>
          <thead>
            <tr>
              <th className="md-pivot-corner">{state.groups[0] ? specLabel(fields, state.groups[0]) : ""}</th>
              {points.series.map((one, s) => (
                <th key={s} scope="col" className="md-pivot-measure">
                  <span className="md-pivot-label">{one.name}</span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {points.labels.map((name, p) => (
              <tr key={p}>
                <th scope="row">
                  <span className="md-pivot-label">{name}</span>
                </th>
                {points.series.map((one, s) => (
                  <td key={s} className="md-pivot-cell">
                    {one.values[p] === null ? null : (
                      <button type="button" title={t("Show these records")} onClick={() => pick(s, p)}>
                        {format(one.values[p] as number)}
                      </button>
                    )}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </WideTable>
    );
  }
  return (
    <Suspense fallback={<Skeleton lines={6} />}>
      <Chart data={points} type={state.type} stacked={state.stacked && state.groups.length > 1 && adds(measure)} format={format} label={label} height={height} onPick={pick} />
    </Suspense>
  );
}

/** The measures a graph draws: one, unless nothing but them makes the series. */
export function drawnMeasures(state: Pick<GraphState, "type" | "groups">, chosen: Measure[]): Measure[] {
  return state.type === "pie" || state.groups.length > 1 ? chosen.slice(0, 1) : chosen;
}

export function GraphView(props: AnalysisProps) {
  const { model, arch, fields, domain, context, groupBy, title, onDrill } = props;
  const available = useMemo(() => availableMeasures(arch, fields), [arch, fields]);
  const [state, setState] = useKept<GraphState>("graph", () => graphStart(arch, fields, groupBy));
  const change = (part: Partial<GraphState>) => setState((before) => ({ ...before, ...part }));
  useEffect(() => {
    if (state.from !== groupBy.join()) setState((before) => ({ ...before, groups: graphStart(arch, fields, groupBy).groups, from: groupBy.join() }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [groupBy.join()]);
  const chosen = available.filter((one) => state.measures.includes(one.key));
  const measures = drawnMeasures(state, chosen.length ? chosen : available.slice(0, 1));
  const [measure] = measures;
  const one = state.type === "pie" || state.groups.length > 1;
  const { query, points } = useGraph({ model, fields, domain, context, state, measures });
  const name = `${title}: ${measures.map((each) => each.label).join(", ")}${state.groups.length ? t(" by {spec}", { spec: state.groups.map((spec) => specLabel(fields, spec)).join(" and ") }) : ""}`;
  return (
    <div className="md-analysis">
      <AnalysisBar>
        <SegmentedControl label={t("Chart")} value={state.type} options={TYPES} onChange={(type) => change({ type })} />
        <MeasureMenu single={one} available={available} chosen={measures.map((each) => each.key)} onChange={(keys) => change({ measures: keys })} />
        <GroupingChips label={t("Group by")} specs={state.type === "pie" ? state.groups.slice(0, 1) : state.groups} used={state.groups} fields={fields} most={state.type === "pie" ? 1 : 2} onChange={(groups) => change({ groups })} />
        <span className="md-analysis-end">
          {state.type !== "pie" && adds(measure) ? (
            <>
              {state.groups.length > 1 ? <Checkbox label={t("Stacked")} checked={state.stacked} onChange={(stacked) => change({ stacked })} /> : null}
              <Checkbox label={t("Cumulative")} checked={state.cumulative} onChange={(cumulative) => change({ cumulative })} />
            </>
          ) : null}
          <Button variant="quiet" icon={TableIcon} aria-pressed={state.table} onClick={() => change({ table: !state.table })}>
            {t("Table")}
          </Button>
        </span>
      </AnalysisBar>
      {query.error ? (
        <div className="md-error" role="alert">
          {(query.error as Error).message}
        </div>
      ) : points ? (
        <figure className="md-graph" aria-label={name}>
          <GraphFigure points={points} state={state} measure={measure} fields={fields} label={name} onDrill={onDrill} />
        </figure>
      ) : (
        <Skeleton lines={8} label={t("Loading the graph")} />
      )}
    </div>
  );
}
