// SPDX-License-Identifier: Apache-2.0
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { evalAttr, evalFlag, evaluate, type Tree, variables } from "../src/index";

const here = dirname(fileURLToPath(import.meta.url));
const file = resolve(here, "../../../../packages/modora/tests/views/expression_vectors.json");
const { vectors } = JSON.parse(readFileSync(file, "utf-8")) as {
  vectors: { expr: string; ast?: Tree; cases: Record<string, unknown>[] }[];
};

describe("shared expression vectors", () => {
  const withTrees = vectors;
  it("has vectors", () => expect(withTrees.length).toBeGreaterThan(15));
  for (const vector of withTrees) {
    it(vector.expr, () => {
      for (const { result, ...scope } of vector.cases) {
        expect(evaluate(vector.ast as Tree, scope)).toStrictEqual(result);
      }
    });
  }
});

describe("helpers", () => {
  it("evaluates attributes", () => {
    const tree: Tree = { op: "==", args: [{ var: "state" }, { lit: "done" }] };
    expect(evalFlag(tree, { values: { state: "done" } })).toBe(true);
    expect(evalFlag(true, {})).toBe(true);
    expect(evalAttr([["a", "=", 1]], {})).toStrictEqual([["a", "=", 1]]);
    expect(variables({ op: "and", args: [tree, { ctx: "x", default: { var: "y" } }] })).toEqual([
      "state",
      "y",
    ]);
  });
});
