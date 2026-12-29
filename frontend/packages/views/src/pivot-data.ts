// SPDX-License-Identifier: Apache-2.0
/** The table of a pivot, built from the groups loaded so far.
 *
 * What is open is a list of *loads*, each one question: the rows and columns below a header
 * (`r`, `c`: the keys of its path) and how many levels of each axis it reads (`rn`, `cn`).
 * Opening a header adds one load, read as finely on the other axis as the table then shows,
 * so every cell that shows is in one of the loads and its totals add up from it. */

import { t } from "@modora/i18n";
import type { Fields } from "@modora/core";
import { addTotals, compareGroups, groupConditions, groupKey, type GroupRow, type Measure, measured, type Totals } from "./analysis";
import { groupLabel } from "./groups";

export interface Load {
  r: string[];
  rn: number;
  c: string[];
  cn: number;
}

export interface Header {
  /** The keys from the outermost group to this one; empty for the total. */
  path: string[];
  value: unknown;
  label: string;
  children: Header[];
  /** Its children are loaded and show. */
  open: boolean;
  /** There is a level below it. */
  more: boolean;
}

export interface Sort {
  measure: string;
  /** The column whose values sort the rows (its path); empty: the total. */
  column: string[];
  desc: boolean;
}

export interface PivotTable {
  rows: Header;
  columns: Header;
  cell: (row: Header, column: Header) => Totals | undefined;
}

export const pathId = (path: string[]) => JSON.stringify(path);
export const cellId = (row: string[], column: string[]) => `${pathId(row)}|${pathId(column)}`;

export const firstLoad = (rows: string[], columns: string[]): Load => ({ r: [], rn: Math.min(1, rows.length), c: [], cn: Math.min(1, columns.length) });

/** The groupings a load reads. */
export function loadGroupings(load: Load, rows: string[], columns: string[]): string[] {
  return [...rows.slice(load.r.length, load.r.length + load.rn), ...columns.slice(load.c.length, load.c.length + load.cn)];
}

export function pathConditions(specs: string[], path: string[]): unknown[] {
  return path.flatMap((key, level) => groupConditions(specs[level], key));
}

/** The conditions of a load on top of the search's domain. */
export function loadConditions(load: Load, rows: string[], columns: string[]): unknown[] {
  return [...pathConditions(rows, load.r), ...pathConditions(columns, load.c)];
}

/** The loads after opening the header `path` of an axis. */
export function openHeader(loads: Load[], axis: "r" | "c", path: string[]): Load[] {
  const depth = (of: "r" | "c") => Math.max(0, ...loads.map((load) => load[of].length + load[of === "r" ? "rn" : "cn"]));
  const next: Load = axis === "r" ? { r: path, rn: 1, c: [], cn: depth("c") } : { r: [], rn: depth("r"), c: path, cn: 1 };
  return [...loads, next];
}

/** Whether the children of a header are in one of the loads. */
export function isLoaded(loads: Load[], axis: "r" | "c", path: string[]): boolean {
  return loads.some((load) => {
    const from = load[axis];
    const levels = axis === "r" ? load.rn : load.cn;
    return path.length >= from.length && path.length < from.length + levels && from.every((key, i) => path[i] === key);
  });
}

export function buildPivot(options: {
  fields: Fields;
  rows: string[];
  columns: string[];
  loads: Load[];
  /** The groups of each load, `undefined` while it loads. */
  results: (GroupRow[] | undefined)[];
  aggregates: string[];
  /** Headers whose children are loaded but folded (`r:` or `c:` and their path). */
  closed: ReadonlySet<string>;
  sort: Sort | null;
  measures: Measure[];
}): PivotTable {
  const { fields, rows, columns, loads, results, aggregates, closed, sort, measures } = options;
  const cells = new Map<string, Totals>();
  const headers = { r: new Map<string, Header>(), c: new Map<string, Header>() };
  const specs = { r: rows, c: columns };
  const header = (axis: "r" | "c", path: string[], value: unknown): Header => {
    const id = pathId(path);
    let found = headers[axis].get(id);
    if (!found) {
      const level = path.length;
      const own = specs[axis][level - 1];
      found = {
        path,
        value,
        label: level ? groupLabel(fields, own, value) : t("Total"),
        children: [],
        open: false,
        more: level < specs[axis].length,
      };
      headers[axis].set(id, found);
      if (level) headers[axis].get(pathId(path.slice(0, -1)))?.children.push(found);
    }
    return found;
  };
  const roots = { r: header("r", [], null), c: header("c", [], null) };

  loads.forEach((load, at) => {
    const groups = results[at];
    if (!groups) return;
    // of this load alone: a cell two loads hold counts once
    const own = new Map<string, Totals>();
    const rowSpecs = rows.slice(load.r.length, load.r.length + load.rn);
    const columnSpecs = columns.slice(load.c.length, load.c.length + load.cn);
    for (const group of groups) {
      const rowPaths = [load.r];
      for (const spec of rowSpecs) {
        const path = [...rowPaths[rowPaths.length - 1], groupKey(group[spec])];
        header("r", path, group[spec]);
        rowPaths.push(path);
      }
      const columnPaths = [load.c];
      for (const spec of columnSpecs) {
        const path = [...columnPaths[columnPaths.length - 1], groupKey(group[spec])];
        header("c", path, group[spec]);
        columnPaths.push(path);
      }
      for (const row of rowPaths) {
        for (const column of columnPaths) {
          const id = cellId(row, column);
          let totals = own.get(id);
          if (!totals) own.set(id, (totals = {}));
          addTotals(totals, group, aggregates);
        }
      }
    }
    for (const [id, totals] of own) if (!cells.has(id)) cells.set(id, totals);
  });

  const cell = (row: Header, column: Header) => cells.get(cellId(row.path, column.path));
  const by = sort ? measures.find((one) => one.key === sort.measure) : undefined;
  const sortValue = (row: Header) => (by && sort ? measured(cells.get(cellId(row.path, sort.column)), by) : null);
  const arrange = (axis: "r" | "c", parent: Header) => {
    parent.open = parent.children.length > 0 && !closed.has(`${axis}:${pathId(parent.path)}`);
    const spec = specs[axis][parent.path.length];
    parent.children.sort((a, b) => {
      if (axis === "r" && by && sort) {
        const [x, y] = [sortValue(a), sortValue(b)];
        if (x !== y) {
          if (x === null) return 1;
          if (y === null) return -1;
          return sort.desc ? y - x : x - y;
        }
      }
      return compareGroups(fields, spec, a.value, b.value);
    });
    for (const child of parent.children) arrange(axis, child);
  };
  arrange("r", roots.r);
  arrange("c", roots.c);
  return { rows: roots.r, columns: roots.c, cell };
}

/** The rows that show, the total first, parents before their children. */
export function shownRows(root: Header): Header[] {
  const found: Header[] = [];
  const walk = (header: Header) => {
    found.push(header);
    if (header.open) header.children.forEach(walk);
  };
  walk(root);
  return found;
}

export interface ColumnCell {
  header: Header;
  span: number;
  /** Rows of the head it covers (a folded header reaches the last one). */
  depth: number;
}

/** The head of the table: one row per level that shows, and the columns below it (the total
 * last). */
export function shownColumns(root: Header): { levels: ColumnCell[][]; leaves: Header[] } {
  const leaves: Header[] = [];
  const spans = new Map<Header, number>();
  let deepest = 0;
  const walk = (header: Header): number => {
    deepest = Math.max(deepest, header.path.length);
    const span = header.open && header.children.length ? header.children.reduce((sum, child) => sum + walk(child), 0) : 1;
    if (!(header.open && header.children.length)) leaves.push(header);
    spans.set(header, span);
    return span;
  };
  if (root.open) root.children.forEach(walk);
  const levels: ColumnCell[][] = Array.from({ length: Math.max(1, deepest) }, () => []);
  const place = (header: Header) => {
    const level = header.path.length;
    const open = header.open && header.children.length > 0;
    levels[level - 1].push({ header, span: spans.get(header) ?? 1, depth: open ? 1 : deepest - level + 1 });
    if (open) header.children.forEach(place);
  };
  if (root.open) root.children.forEach(place);
  levels[0].push({ header: root, span: 1, depth: Math.max(1, deepest) });
  return { levels, leaves: [...leaves, root] };
}
