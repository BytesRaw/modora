// SPDX-License-Identifier: Apache-2.0
/**
 * Evaluator of view expression trees (ARCHITECTURE §6.5).
 *
 * The server parses `invisible="state != 'draft'"` and similar attributes into JSON trees;
 * this module evaluates them against the record shown. It must give the same results as
 * the reference evaluator `modora.views.expressions.evaluate`, which the shared vectors in
 * `packages/modora/tests/views/expression_vectors.json` check on both sides.
 */

export type Tree =
  | { lit: unknown }
  | { var: string }
  | { ctx: string; default?: Tree }
  | { op: string; args: Tree[]; keys?: string[] };

export interface Scope {
  /** Values of the record, as the client holds them (Many2one: id or false, x2many: ids). */
  values?: Record<string, unknown> | null;
  /** Values of the record holding a subview. */
  parent?: Record<string, unknown> | null;
  context?: Record<string, unknown> | null;
  uid?: number | null;
  /** The current date, `YYYY-MM-DD`. */
  today?: string | null;
  /** The text searched for (search views). */
  self?: unknown;
}

class Null extends Error {}

type Plain = Record<string, unknown>;

function isPlain(value: unknown): value is Plain {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Whether `value` is an expression tree (any JSON object in an expression attribute). */
export function isTree(value: unknown): value is Tree {
  return isPlain(value);
}

export function truthy(value: unknown): boolean {
  if (value === null || value === undefined || value === false || value === 0 || value === "") {
    return false;
  }
  if (Array.isArray(value)) return value.length > 0;
  if (isPlain(value)) return Object.keys(value).length > 0;
  return true;
}

function isNumber(value: unknown): value is number {
  return typeof value === "number";
}

export function equal(a: unknown, b: unknown): boolean {
  if (a === undefined) a = null;
  if (b === undefined) b = null;
  if (typeof a === "boolean" || typeof b === "boolean") return a === b;
  if (isNumber(a) && isNumber(b)) return a === b;
  if (Array.isArray(a) && Array.isArray(b)) {
    return a.length === b.length && a.every((item, i) => equal(item, b[i]));
  }
  if (isPlain(a) && isPlain(b)) {
    const keys = Object.keys(a);
    return (
      keys.length === Object.keys(b).length &&
      keys.every((key) => Object.hasOwn(b, key) && equal(a[key], b[key]))
    );
  }
  return a === b;
}

function order(op: string, a: unknown, b: unknown): boolean {
  const comparable =
    (isNumber(a) && isNumber(b)) || (typeof a === "string" && typeof b === "string");
  if (!comparable) return false;
  const x = a as number | string;
  const y = b as number | string;
  switch (op) {
    case "<":
      return x < y;
    case "<=":
      return x <= y;
    case ">":
      return x > y;
    default:
      return x >= y;
  }
}

function contains(container: unknown, item: unknown): boolean {
  if (Array.isArray(container)) return container.some((x) => equal(item, x));
  if (typeof container === "string" && typeof item === "string") return container.includes(item);
  if (isPlain(container) && typeof item === "string") return Object.hasOwn(container, item);
  return false;
}

function arith(op: string, a: unknown, b: unknown): unknown {
  if (op === "+") {
    if (typeof a === "string" && typeof b === "string") return a + b;
    if (Array.isArray(a) && Array.isArray(b)) return [...a, ...b];
  }
  if (!isNumber(a) || !isNumber(b)) throw new Null();
  switch (op) {
    case "+":
      return a + b;
    case "-":
      return a - b;
    case "*":
      return a * b;
  }
  if (b === 0) throw new Null();
  if (op === "/") return a / b;
  if (op === "//") return Math.floor(a / b);
  return a - b * Math.floor(a / b); // "%": the sign of the divisor, as in Python
}

function lookup(scope: Scope, name: string): unknown {
  if (name.startsWith("parent.")) return (scope.parent ?? {})[name.slice(7)] ?? null;
  if (name === "uid") return scope.uid ?? null;
  if (name === "today") return scope.today ?? null;
  if (name === "self") return scope.self ?? null;
  return (scope.values ?? {})[name] ?? null;
}

function run(tree: Tree, scope: Scope): unknown {
  if ("lit" in tree) return tree.lit;
  if ("var" in tree) return lookup(scope, tree.var);
  if ("ctx" in tree) {
    const context = scope.context ?? {};
    if (Object.hasOwn(context, tree.ctx)) return context[tree.ctx] ?? null;
    return tree.default !== undefined ? run(tree.default, scope) : null;
  }
  const { op, args } = tree;
  if (op === "and" || op === "or") {
    let value: unknown = null;
    for (const arg of args) {
      value = run(arg, scope);
      if (truthy(value) === (op === "or")) return value;
    }
    return value;
  }
  if (op === "if") return truthy(run(args[0], scope)) ? run(args[1], scope) : run(args[2], scope);
  const values = args.map((arg) => run(arg, scope));
  switch (op) {
    case "not":
      return !truthy(values[0]);
    case "list":
      return values;
    case "dict":
      return Object.fromEntries((tree.keys ?? []).map((key, i) => [key, values[i]]));
    case "len": {
      const value = values[0];
      if (value === null || value === false) return 0;
      if (typeof value === "string") return [...value].length;
      if (Array.isArray(value)) return value.length;
      if (isPlain(value)) return Object.keys(value).length;
      throw new Null();
    }
    case "neg":
    case "pos":
      if (!isNumber(values[0])) throw new Null();
      return op === "neg" ? -values[0] : values[0];
  }
  const [a, b] = values;
  switch (op) {
    case "==":
      return equal(a, b);
    case "!=":
      return !equal(a, b);
    case "<":
    case "<=":
    case ">":
    case ">=":
      return order(op, a, b);
    case "in":
      return contains(b, a);
    case "not_in":
      return !contains(b, a);
    case "+":
    case "-":
    case "*":
    case "/":
    case "//":
    case "%":
      return arith(op, a, b);
  }
  throw new Null();
}

/** Evaluate a tree; an operation on unsuitable values makes the result `null`. */
export function evaluate(tree: Tree, scope: Scope = {}): unknown {
  try {
    return run(tree, scope);
  } catch (error) {
    if (error instanceof Null) return null;
    throw error;
  }
}

/** The value of an attribute that may hold a tree (booleans and lists are values). */
export function evalAttr(value: unknown, scope: Scope): unknown {
  return isTree(value) ? evaluate(value, scope) : value;
}

/** Whether a boolean attribute (`invisible`, `readonly`, …) holds for the scope. */
export function evalFlag(value: unknown, scope: Scope): boolean {
  return truthy(evalAttr(value, scope));
}

/** The `var` names a tree reads (`parent.x` included), with repeats. */
export function variables(tree: Tree): string[] {
  if ("var" in tree) return [tree.var];
  if ("lit" in tree) return [];
  if ("ctx" in tree) return tree.default ? variables(tree.default) : [];
  return (tree.args ?? []).flatMap(variables);
}
