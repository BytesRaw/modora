// SPDX-License-Identifier: Apache-2.0
/** The pivot view interpreter: groups on two axes, measures in the cells. Opening a header
 * asks one question (`read_group_spec`); totals add up from what is loaded. */

import { t } from "@modora/i18n";
import { downloadFile, useKept } from "@modora/core";
import { Button, ChevronDownIcon, ChevronRightIcon, ChevronUpIcon, cx, DownloadIcon, EmptyState, ExpandIcon, FlipIcon, ViewSkeleton, useToast } from "@modora/ui";
import { useQueries } from "@tanstack/react-query";
import { useEffect, useMemo, useRef } from "react";
import { adds, aggregatesOf, availableMeasures, formatMeasure, groupingsOf, loadGroups, measured, measuresOf } from "./analysis";
import { AnalysisBar, type AnalysisProps, GroupingChips, MeasureMenu, WideTable } from "./analysis-bar";
import { andDomains } from "./arch";
import {
  buildPivot,
  firstLoad,
  type Header,
  isLoaded,
  type Load,
  loadConditions,
  loadGroupings,
  openHeader,
  pathConditions,
  pathId,
  shownColumns,
  shownRows,
  type Sort,
} from "./pivot-data";
import { specLabel } from "./groups";

interface PivotState {
  rows: string[];
  columns: string[];
  measures: string[];
  loads: Load[];
  closed: string[];
  sort: Sort | null;
  /** The search's groupings the rows were taken from. */
  from: string;
}

export function PivotView(props: AnalysisProps & { /** The table alone: a tile of a dashboard. */ compact?: boolean }) {
  const { model, arch, fields, domain, context, groupBy, title, onDrill } = props;
  const toast = useToast();
  const available = useMemo(() => availableMeasures(arch, fields), [arch, fields]);
  const start = (): PivotState => {
    const columns = groupingsOf(arch, fields, "column").filter((spec) => !groupBy.includes(spec));
    const rows = groupBy.length ? groupBy : groupingsOf(arch, fields, "row", true);
    const measures = measuresOf(arch, fields).map((one) => one.key);
    const [name, direction] = String(arch.attrs.default_order ?? "").split(" ");
    const by = name ? available.find((one) => one.field === name || one.key === name) : undefined;
    return { rows, columns, measures, loads: [firstLoad(rows, columns)], closed: [], sort: by ? { measure: by.key, column: [], desc: direction === "desc" } : null, from: groupBy.join() };
  };
  const [state, setState] = useKept<PivotState>(props.compact ? `pivot:${title}` : "pivot", start);
  // another grouping in the search: the rows follow it
  useEffect(() => {
    if (state.from !== groupBy.join()) setState((before) => ({ ...start(), measures: before.measures }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [groupBy.join()]);
  const { loads } = state;
  /** Other axes: start again with their first level. */
  const regroup = (nextRows: string[], nextColumns: string[]) =>
    setState((before) => ({ ...before, rows: nextRows, columns: nextColumns, loads: [firstLoad(nextRows, nextColumns)], closed: [], sort: before.sort ? { ...before.sort, column: [] } : null }));
  const chosen = useMemo(() => available.filter((one) => state.measures.includes(one.key)), [available, state.measures]);
  const aggregates = useMemo(() => aggregatesOf(chosen), [chosen]);

  // a tile may show its largest rows only: one grouping, by a measure that the server can sort by
  const limit = props.compact && state.rows.length === 1 && !state.columns.length ? Number(arch.attrs.limit ?? 0) : 0;
  const leading = chosen.find((one) => one.key === state.sort?.measure);
  const top = limit && leading && adds(leading) ? { limit, order: `${leading.key} ${state.sort?.desc ? "desc" : "asc"}` } : null;

  const queries = useQueries({
    queries: loads.map((load) => {
      const groupings = loadGroupings(load, state.rows, state.columns);
      const within = andDomains(domain, loadConditions(load, state.rows, state.columns));
      return {
        queryKey: ["records", model, "groups", within, groupings, aggregates, context, top],
        queryFn: () => loadGroups(model, within, groupings, aggregates, context, top),
      };
    }),
  });
  const error = queries.find((query) => query.error)?.error as Error | undefined;
  const results = queries.map((query) => query.data);
  const stamp = queries.map((query) => query.dataUpdatedAt).join();
  const built = useMemo(
    () =>
      results[0]
        ? {
            table: buildPivot({ fields, rows: state.rows, columns: state.columns, loads, results, aggregates, closed: new Set(state.closed), sort: state.sort, measures: chosen }),
            rows: state.rows,
            columns: state.columns,
            measures: chosen,
          }
        : null,
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [fields, state, aggregates, chosen, stamp],
  );
  // the table stays while another search or grouping loads
  const last = useRef(built);
  if (built) last.current = built;
  if (error) return <div className="md-error" role="alert">{error.message}</div>;
  if (!last.current) return <ViewSkeleton kind="list" />;
  const { table, rows, columns, measures } = last.current;

  // what adds up the rows shown is not the total of all there are
  if (top && table.rows.children.length >= top.limit) table.rows.label = t("The first {count}", { count: top.limit });
  const lines = shownRows(table.rows);
  const { levels, leaves } = shownColumns(table.columns);
  const empty = !table.cell(table.rows, table.columns)?.__count;

  const toggle = (axis: "r" | "c", header: Header) => {
    const id = `${axis}:${pathId(header.path)}`;
    setState((before) => {
      if (!isLoaded(before.loads, axis, header.path)) return { ...before, loads: openHeader(before.loads, axis, header.path) };
      return { ...before, closed: before.closed.includes(id) ? before.closed.filter((one) => one !== id) : [...before.closed, id] };
    });
  };
  const sortBy = (measureKey: string, column: Header) =>
    setState((before) => {
      const same = before.sort?.measure === measureKey && pathId(before.sort.column) === pathId(column.path);
      // largest first, then smallest first, then the order of the names again
      if (same && !before.sort?.desc) return { ...before, sort: null };
      return { ...before, sort: { measure: measureKey, column: column.path, desc: !same } };
    });
  const drill = (row: Header, column: Header) => {
    const names = [...labelsTo(table.rows, row.path), ...labelsTo(table.columns, column.path)];
    onDrill([...pathConditions(rows, row.path), ...pathConditions(columns, column.path)], names.join(" · ") || t("All records"));
  };
  const download = async () => {
    const header = levels.map((_, level) => {
      const line: [string, number][] = [];
      let before: string | null = null;
      for (const leaf of leaves) {
        // a folded header stands above empty cells on the levels below it
        const at = leaf.path.length > level ? pathId(leaf.path.slice(0, level + 1)) : null;
        if (at && at === before) line[line.length - 1][1] += measures.length;
        else line.push([at ? (labelsTo(table.columns, leaf.path.slice(0, level + 1)).at(-1) ?? "") : level ? "" : leaf.label, measures.length]);
        before = at;
      }
      return line;
    });
    header.push(leaves.flatMap(() => measures.map((one) => [one.label, 1] as [string, number])));
    const body = lines.map((row) => [row.label, row.path.length, leaves.flatMap((column) => measures.map((one) => measured(table.cell(row, column), one)))]);
    try {
      await downloadFile("/web/export/pivot", { model, title, header, rows: body }, `${title}.xlsx`);
    } catch (err) {
      toast.show({ message: err instanceof Error ? err.message : String(err), tone: "danger" });
    }
  };
  const expandable = state.rows.length > 1 || state.columns.length > 1;
  const used = [...state.rows, ...state.columns];

  return (
    <div className="md-analysis">
      {props.compact ? null : <AnalysisBar>
        <MeasureMenu available={available} chosen={state.measures} onChange={(keys) => setState((before) => ({ ...before, measures: keys, sort: before.sort && keys.includes(before.sort.measure) ? before.sort : null }))} />
        <GroupingChips
          label={t("Rows")}
          specs={state.rows}
          used={used}
          fields={fields}
          onChange={(next) => regroup(next, state.columns)}
          onMove={(spec) => regroup(state.rows.filter((one) => one !== spec), [...state.columns, spec])}
          moveLabel={t("Move to columns")}
        />
        <GroupingChips
          label={t("Columns")}
          specs={state.columns}
          used={used}
          fields={fields}
          onChange={(next) => regroup(state.rows, next)}
          onMove={(spec) => regroup([...state.rows, spec], state.columns.filter((one) => one !== spec))}
          moveLabel={t("Move to rows")}
        />
        <span className="md-analysis-end">
          <Button variant="quiet" icon={FlipIcon} onClick={() => regroup(state.columns, state.rows)}>
            {t("Flip")}
          </Button>
          {expandable ? (
            <Button variant="quiet" icon={ExpandIcon} onClick={() => setState((before) => ({ ...before, loads: [{ r: [], rn: state.rows.length, c: [], cn: state.columns.length }], closed: [] }))}>
              {t("Expand all")}
            </Button>
          ) : null}
          <Button variant="quiet" icon={DownloadIcon} disabled={empty} onClick={download}>
            {t("Download")}
          </Button>
        </span>
      </AnalysisBar>}
      {empty ? (
        <EmptyState title={t("No records")} />
      ) : (
        <WideTable className="md-scroll md-pivot-scroll">
          <table className="md-table md-pivot" aria-busy={queries.some((query) => query.isFetching)} aria-label={title}>
            <thead>
              {levels.map((cells, level) => (
                <tr key={level}>
                  {level === 0 ? (
                    <th rowSpan={levels.length} className="md-pivot-corner">
                      {rows.map((spec) => specLabel(fields, spec)).join(" › ")}
                    </th>
                  ) : null}
                  {cells.map(({ header, span, depth }) => (
                    <th key={pathId(header.path)} colSpan={span * measures.length} rowSpan={depth} scope="colgroup" className={header.path.length ? undefined : "md-pivot-total"}>
                      <Toggle header={header} onToggle={() => toggle("c", header)} />
                    </th>
                  ))}
                </tr>
              ))}
              <tr>
                <th className="md-pivot-corner" />
                {leaves.flatMap((column) =>
                  measures.map((one) => {
                    const sorted = state.sort?.measure === one.key && pathId(state.sort.column) === pathId(column.path) ? (state.sort.desc ? "descending" : "ascending") : undefined;
                    const Arrow = sorted === "ascending" ? ChevronUpIcon : ChevronDownIcon;
                    return (
                      <th key={`${pathId(column.path)}${one.key}`} scope="col" aria-sort={sorted} className="md-pivot-measure">
                        <button type="button" className="md-th" onClick={() => sortBy(one.key, column)}>
                          {one.label}
                          {sorted ? <Arrow size={14} /> : null}
                        </button>
                      </th>
                    );
                  }),
                )}
              </tr>
            </thead>
            <tbody>
              {lines.map((row) => (
                <tr key={pathId(row.path)} data-level={row.path.length} className={row.path.length ? undefined : "md-pivot-total"}>
                  <th scope="row" style={{ "--md-level": row.path.length } as React.CSSProperties}>
                    <Toggle header={row} onToggle={() => toggle("r", row)} />
                  </th>
                  {leaves.flatMap((column) =>
                    measures.map((one) => {
                      const value = measured(table.cell(row, column), one);
                      return (
                        <td key={`${pathId(column.path)}${one.key}`} className={cx("md-pivot-cell", !column.path.length && "md-pivot-total")}>
                          {value === null ? null : (
                            <button type="button" title={t("Show these records")} onClick={() => drill(row, column)}>
                              {formatMeasure(value, one, fields)}
                            </button>
                          )}
                        </td>
                      );
                    }),
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </WideTable>
      )}
    </div>
  );
}

function labelsTo(root: Header, path: string[]): string[] {
  const names: string[] = [];
  let at: Header | undefined = root;
  path.forEach((_, i) => {
    at = at?.children.find((child) => child.path[i] === path[i]);
    if (at) names.push(at.label);
  });
  return names;
}

function Toggle({ header, onToggle }: { header: Header; onToggle: () => void }) {
  if (!header.more) return <span className="md-pivot-label">{header.label}</span>;
  return (
    <button type="button" className="md-pivot-toggle" aria-expanded={header.open} onClick={onToggle}>
      <span className="md-chevron" data-open={header.open} aria-hidden="true">
        <ChevronRightIcon size={16} />
      </span>
      {header.label}
    </button>
  );
}
