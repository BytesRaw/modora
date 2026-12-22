// SPDX-License-Identifier: Apache-2.0
/** The graph view interpreter: bars, lines or a ring of the groups one `read_group_spec`
 * gives. The charts (`@modora/charts`) load when the first one shows. */

import { type ArchNode, type Fields, useKept } from "@modora/core";
import type { ChartType } from "@modora/charts";
import { BarChartIcon, Button, Checkbox, EmptyState, LineChartIcon, PieChartIcon, SegmentedControl, Skeleton, TableIcon } from "@modora/ui";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { lazy, Suspense, useEffect, useMemo } from "react";
import { adds, aggregatesOf, availableMeasures, formatMeasure, groupingsOf, loadGroups, type Measure, measuresOf } from "./analysis";
import { type AnalysisProps, GroupingChips, MeasureMenu } from "./analysis-bar";
import { graphPoints, type GraphPoints } from "./graph-data";
import { specLabel } from "./groups";

const Chart = lazy(() => import("@modora/charts").then((charts) => ({ default: charts.Chart })));

const TYPES: { value: ChartType; label: string; icon: typeof BarChartIcon; iconOnly: true }[] = [
  { value: "bar", label: "Bars", icon: BarChartIcon, iconOnly: true },
  { value: "line", label: "Lines", icon: LineChartIcon, iconOnly: true },
  { value: "pie", label: "Pie", icon: PieChartIcon, iconOnly: true },
];

export interface GraphState {
  type: ChartType;
  stacked: boolean;
  cumulative: boolean;
  measure: string;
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
    measure: measuresOf(arch, fields)[0].key,
    groups: (groupBy.length ? groupBy : own).slice(0, 2),
    table: false,
    from: groupBy.join(),
  };
}

/** The points of a graph, read with one question. */
export function useGraph(options: { model: string; fields: Fields; domain: unknown[]; context: Record<string, unknown>; state: Pick<GraphState, "type" | "cumulative" | "groups">; measure: Measure }) {
  const { model, fields, domain, context, state, measure } = options;
  const aggregates = useMemo(() => aggregatesOf([measure]), [measure]);
  const groupings = state.type === "pie" ? state.groups.slice(0, 1) : state.groups;
  const query = useQuery({
    queryKey: ["records", model, "groups", domain, groupings, aggregates, context],
    queryFn: () => loadGroups(model, domain, groupings, aggregates, context),
    placeholderData: keepPreviousData,
  });
  const groups = query.isPlaceholderData ? undefined : query.data;
  const points = useMemo(
    () => (groups ? graphPoints({ fields, groups, groupings, measure, aggregates, type: state.type, cumulative: state.cumulative }) : null),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [groups, fields, groupings.join(), measure, state.type, state.cumulative],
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
  if (!points.labels.length || points.series.every((one) => one.values.every((value) => value === null))) return <EmptyState title="Nothing to show" />;
  if (state.table) {
    return (
      <div className="md-scroll md-pivot-scroll">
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
                      <button type="button" title="Show these records" onClick={() => pick(s, p)}>
                        {format(one.values[p] as number)}
                      </button>
                    )}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }
  return (
    <Suspense fallback={<Skeleton lines={6} />}>
      <Chart data={points} type={state.type} stacked={state.stacked && adds(measure)} format={format} label={label} height={height} onPick={pick} />
    </Suspense>
  );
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
  const measure = available.find((one) => one.key === state.measure) ?? available[0];
  const { query, points } = useGraph({ model, fields, domain, context, state, measure });
  const name = `${title}: ${measure.label}${state.groups.length ? ` by ${state.groups.map((spec) => specLabel(fields, spec)).join(" and ")}` : ""}`;
  return (
    <div className="md-analysis">
      <div className="md-analysis-bar">
        <SegmentedControl label="Chart" value={state.type} options={TYPES} onChange={(type) => change({ type })} />
        <MeasureMenu single available={available} chosen={[measure.key]} onChange={([key]) => change({ measure: key })} />
        <GroupingChips label="Group by" specs={state.type === "pie" ? state.groups.slice(0, 1) : state.groups} used={state.groups} fields={fields} most={state.type === "pie" ? 1 : 2} onChange={(groups) => change({ groups })} />
        <span className="md-analysis-end">
          {state.type !== "pie" && adds(measure) ? (
            <>
              {state.groups.length > 1 ? <Checkbox label="Stacked" checked={state.stacked} onChange={(stacked) => change({ stacked })} /> : null}
              <Checkbox label="Cumulative" checked={state.cumulative} onChange={(cumulative) => change({ cumulative })} />
            </>
          ) : null}
          <Button variant="quiet" icon={TableIcon} aria-pressed={state.table} onClick={() => change({ table: !state.table })}>
            Table
          </Button>
        </span>
      </div>
      {query.error ? (
        <div className="md-error" role="alert">
          {(query.error as Error).message}
        </div>
      ) : points ? (
        <figure className="md-graph" aria-label={name}>
          <GraphFigure points={points} state={state} measure={measure} fields={fields} label={name} onDrill={onDrill} />
        </figure>
      ) : (
        <Skeleton lines={8} label="Loading the graph" />
      )}
    </div>
  );
}
