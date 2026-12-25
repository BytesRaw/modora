// SPDX-License-Identifier: Apache-2.0
/** Helpers over view architectures: field nodes, read specifications, write values. */

import type { ArchNode, Fields } from "@modora/core";
import { isTree, type Tree, variables } from "@modora/expr";
import type { Row } from "@modora/fields";

/** What `read_spec` reads: related fields of relations, or only the size of a file field.
 * Lines past the `limit` come as ids (`rest`), and `totals` count all of them. */
export type Spec = Record<string, { fields?: Spec; limit?: number; rest?: boolean; totals?: string[]; order?: string; size?: boolean }>;

/** Lines read with their record and shown at once. */
export const LINES = 80;

/** How many lines show at once: the `limit` of the list. */
export function linesAtOnce(views: ArchNode[]): number {
  return Number(views.find((view) => view.tag === "list")?.attrs.limit) || LINES;
}

/** The totals under the columns of lines (`sum` and `avg`), and the last place among them. */
export function lineTotals(views: ArchNode[], fields: Fields): string[] {
  const totals = new Set<string>();
  for (const node of views.flatMap(fieldNodes)) {
    const name = node.attrs.name as string;
    if (!["integer", "float", "monetary"].includes(fields[name]?.type)) continue;
    if (node.attrs.sum) totals.add(`${name}:sum`);
    if (node.attrs.avg) totals.add(`${name}:avg`);
    if (node.attrs.widget === "handle") totals.add(`${name}:max`);
  }
  return [...totals];
}

const RESERVED = new Set(["id", "uid", "today", "self"]);
/** Attributes that may hold an expression tree (ARCHITECTURE §6.5). */
export const EXPRESSION_ATTRS = new Set([
  "invisible",
  "readonly",
  "required",
  "column_invisible",
  "domain",
  "filter_domain",
  "context",
]);

/** Field nodes of a view, not those of subviews. */
export function fieldNodes(arch: ArchNode): ArchNode[] {
  const found: ArchNode[] = [];
  const walk = (node: ArchNode) => {
    for (const child of node.children) {
      if (child.tag === "field") found.push(child);
      else walk(child);
    }
  };
  walk(arch);
  return found;
}

/** The subviews of an x2many field node, by type. */
export function subviewsOf(node: ArchNode): Partial<Record<string, ArchNode>> {
  return Object.fromEntries(node.children.map((child) => [child.tag, child]));
}

/** Names the expressions of a view read (its own record's fields, not `parent.*`). */
export function expressionNames(arch: ArchNode): string[] {
  const names: string[] = [];
  const walk = (node: ArchNode) => {
    for (const [attr, value] of Object.entries(node.attrs)) {
      if (EXPRESSION_ATTRS.has(attr) && isTree(value)) {
        for (const name of variables(value as Tree)) {
          if (!name.startsWith("parent.") && !RESERVED.has(name)) names.push(name);
        }
      }
    }
    for (const child of node.children) {
      if (node.tag === "field") continue; // subviews have their own record
      walk(child);
    }
  };
  walk(arch);
  return names;
}

/** The views that show the lines of a field (`mode`), the first at once; without it, the list. */
export function lineViews(node: ArchNode): ArchNode[] {
  const views = subviewsOf(node);
  const mode = typeof node.attrs.mode === "string" ? node.attrs.mode.split(",").map((type: string) => type.trim()) : ["list"];
  const shown = mode.map((type: string) => views[type]).filter((view): view is ArchNode => Boolean(view));
  return shown.length ? shown : [views.list ?? views.kanban].filter((view): view is ArchNode => Boolean(view));
}

/** What two views of the same records read, together. */
export function bothSpecs(a: Spec, b: Spec): Spec {
  const both = { ...a };
  for (const [name, sub] of Object.entries(b)) both[name] = a[name]?.fields && sub.fields ? { ...a[name], ...sub, fields: bothSpecs(a[name].fields, sub.fields) } : { ...a[name], ...sub };
  return both;
}

function entry(name: string, fields: Fields, node: ArchNode | null, models: Record<string, Fields>, within: ArchNode[]) {
  const info = fields[name];
  if (info.type === "many2one") return { fields: { display_name: {} } };
  if (info.type === "one2many" || info.type === "many2many") {
    // views may hold each other: one inside itself reads no further
    const views = node ? lineViews(node).filter((view) => !within.includes(view)) : [];
    const comodel = models[info.relation ?? ""];
    if (views.length && comodel && node?.attrs.widget !== "many2many_tags") {
      const read = { fields: views.map((view) => readSpec(view, comodel, models, within)).reduce(bothSpecs), limit: linesAtOnce(views), rest: true };
      // totals show under the lines of the form's record, not in the cells of a list
      const totals = within.length === 1 ? lineTotals(views, comodel) : [];
      return totals.length ? { ...read, totals } : read;
    }
    // tags in their colours: `options.color_field` names the comodel's colour field
    const colour = node?.attrs.options?.color_field;
    return { fields: typeof colour === "string" && colour ? { display_name: {}, [colour]: {} } : { display_name: {} } };
  }
  return {};
}

/** What to read for a view: its fields, the names its expressions use and `display_name`. */
export function readSpec(arch: ArchNode, fields: Fields, models: Record<string, Fields>, outer: ArchNode[] = []): Spec {
  const within = [...outer, arch];
  const spec: Spec = {};
  let files = false;
  for (const node of fieldNodes(arch)) {
    const name = node.attrs.name as string;
    const type = fields[name]?.type;
    files ||= type === "binary";
    if (!type) continue;
    // binary content is fetched from /web/content; the read gives its size in bytes
    spec[name] = type === "binary" ? { size: true } : entry(name, fields, node, models, within);
  }
  // the version of file contents: their addresses change with it, so a changed picture shows
  if (files && fields.write_date && !("write_date" in spec)) spec.write_date = {};
  for (const name of expressionNames(arch)) {
    if (fields[name] && !(name in spec) && fields[name].type !== "binary") {
      spec[name] = entry(name, fields, null, models, within);
    }
  }
  // the counts of related-record buttons
  const counts = (node: ArchNode) => {
    for (const child of node.children) {
      const count = child.attrs.count;
      if (child.tag === "stat_button" && typeof count === "string" && fields[count] && !(count in spec)) spec[count] = {};
      else if (child.tag !== "field") counts(child);
    }
  };
  counts(arch);
  if (fields.display_name && !("display_name" in spec)) spec.display_name = {};
  return spec;
}

/** A client value → the value `write()`/`create()` take (commands for x2many fields). `saved`:
 * the record exists, so it has the lines nobody touched. */
export function toWrite(value: unknown, type: string, comodel: Fields | undefined, models: Record<string, Fields>, saved = false): unknown {
  // a binary is sent only when replaced (base64 text) or removed (false); a size is not a value
  if (type === "binary") return typeof value === "string" || value === false ? value : undefined;
  if (type === "many2one") {
    return value && typeof value === "object" ? (value as { id: number }).id : false;
  }
  if (type === "one2many" || type === "many2many") {
    const rows = (Array.isArray(value) ? value : []) as Row[];
    const tracked = rows.some((row) => row && typeof row === "object" && row.__state);
    if (!tracked) {
      return [["set", 0, rows.map((row) => (typeof row === "object" ? row.id : row)).filter(Boolean)]];
    }
    const commands: unknown[] = [];
    for (const row of rows) {
      if (typeof row === "number") {
        if (type === "many2many" && !saved) commands.push(["link", row, null]);
      } else if (row.__state === "removed") commands.push([type === "one2many" ? "delete" : "unlink", row.id, null]);
      else if (row.__state === "new") commands.push(["create", 0, rowValues(row, comodel, models)]);
      else if (row.__state === "changed") commands.push(["update", row.id, rowValues(row, comodel, models)]);
      else if (type === "many2many" && !saved && row.__state === undefined) commands.push(["link", row.id, null]);
    }
    return commands;
  }
  return value === undefined ? false : value;
}

/** The fields `names` of a record's values as `write()` takes them; those that are computed
 * or protected are left out, the server sets them. */
export function writeValues(values: Record<string, unknown>, names: Iterable<string>, fields: Fields, models: Record<string, Fields>, saved = false): Record<string, unknown> {
  const result: Record<string, unknown> = {};
  for (const name of names) {
    const info = fields[name];
    if (!info || info.readonly || name === "id" || name === "display_name") continue;
    result[name] = toWrite(values[name], info.type, models[info.relation ?? ""], models, saved);
  }
  return result;
}

/** The unsaved values of a record for `onchange` after a change of `changed`: lines of a saved
 * one that were not touched are left out, the server has them. */
export function unsavedValues(id: number | null, values: Record<string, unknown>, names: string[], fields: Fields, models: Record<string, Fields>, changed?: string): Record<string, unknown> {
  const sent = (name: string) => fields[name]?.type !== "one2many" || name === changed || (values[name] as Row[] | undefined)?.some((row) => row?.__state);
  return writeValues(values, id ? names.filter(sent) : names, fields, models, Boolean(id));
}

function rowValues(row: Row, fields: Fields | undefined, models: Record<string, Fields>) {
  const values: Record<string, unknown> = {};
  for (const [name, value] of Object.entries(row)) {
    if (name === "id" || name.startsWith("__") || name === "display_name") continue;
    if (row.__state === "changed" && row.__changes && !row.__changes.includes(name)) continue;
    const info = fields?.[name];
    if (!info || info.readonly) continue;
    // a column left empty on a new row: the server's default, if it has one
    if (row.__state === "new" && value === null && info.required) continue;
    values[name] = toWrite(value, info.type, models[info.relation ?? ""], models, row.__state === "changed");
  }
  return values;
}

/** Combine domains with AND. */
export function andDomains(...domains: (unknown[] | null | undefined)[]): unknown[] {
  const parts = domains.filter((d): d is unknown[] => Array.isArray(d) && d.length > 0);
  if (parts.length === 0) return [];
  if (parts.length === 1) return parts[0];
  return [...Array(parts.length - 1).fill("&"), ...parts.flatMap((d) => (d.length > 1 ? wrap(d) : d))];
}

/** A domain as one term for prefix operators (implicit ANDs made explicit). */
function wrap(domain: unknown[]): unknown[] {
  const terms = domain.filter((t) => Array.isArray(t)).length;
  const operators = domain.filter((t) => t === "&" || t === "|").length;
  return [...Array(Math.max(0, terms - operators - 1)).fill("&"), ...domain];
}

/** Combine domains with OR. */
export function orDomains(domains: unknown[][]): unknown[] {
  const parts = domains.filter((d) => d.length > 0);
  if (parts.length === 0) return [];
  return [...Array(parts.length - 1).fill("|"), ...parts.flatMap(wrap)];
}
