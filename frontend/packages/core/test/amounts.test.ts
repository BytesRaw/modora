// SPDX-License-Identifier: Apache-2.0
// P27.1, P27.3: amounts in the client are those of the server, to the last digit.
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { addAmounts, computeTaxes, multiplyAmounts, roundAmount, splitAmount, type Tax, type TaxedLine } from "../src/amounts";

interface Row { price: number; quantity: number; discount: number; taxes: number }
const here = dirname(fileURLToPath(import.meta.url));
const file = resolve(here, "../../../../packages/modora/tests/tools/amount_vectors.json");
const { seed, count, discounts, sets, digests, examples } = JSON.parse(readFileSync(file, "utf-8")) as {
  seed: number;
  count: number;
  discounts: number[];
  sets: (Tax & { in_base: boolean })[][];
  digests: Record<string, number>;
  examples: { step: number; lines: Row[]; result: Record<string, unknown>; split: number[] }[];
};
const taxSets: Tax[][] = sets.map((taxes) => taxes.map(({ in_base, ...tax }) => ({ ...tax, inBase: in_base })));
const taxed = (rows: Row[]): TaxedLine[] => rows.map((row) => ({ ...row, taxes: taxSets[row.taxes] }));
const quantities = (rows: Row[]) => rows.map((row) => Math.abs(row.quantity));

/** The random numbers of `amount_documents.py`. */
function numbers(state: number) {
  return (limit: number) => {
    state ^= state << 13;
    state ^= state >>> 17;
    state ^= state << 5;
    return (state >>> 0) % limit;
  };
}

function* documents(places: number): Generator<Row[]> {
  const below = numbers(seed + places);
  for (let i = 0; i < count; i++) {
    const rows: Row[] = [];
    for (let left = 1 + below(6); left > 0; left--) {
      const price = (1 + below(200_000)) / 10 ** places;
      const amount = 1 + below(5_000);
      let quantity = amount / (below(4) === 0 ? 1000 : 100);
      if (below(10) === 0) quantity = -quantity;
      const discount = discounts[below(discounts.length)];
      rows.push({ price, quantity, discount, taxes: below(taxSets.length) });
    }
    yield rows;
  }
}

describe("exact amounts", () => {
  it("rounds halves away from zero, without the noise of floats", () => {
    expect([2.675, -2.675, 0.145, 3 * 1.005].map((value) => roundAmount(value))).toEqual([2.68, -2.68, 0.15, 3.02]);
    expect(roundAmount(7.13, 0.05)).toBe(7.15);
    expect(roundAmount(1234.5, 1)).toBe(1235);
    expect(roundAmount(1e-7)).toBe(0);
    expect(multiplyAmounts([3, 1.005])).toBe(3.02);
    expect(addAmounts([0.1, 0.2, -0.3, 1e15])).toBe(1e15);
    expect(() => roundAmount(Number.NaN)).toThrow();
  });

  it("splits so that the parts add up", () => {
    expect(splitAmount(100, [1, 1, 1])).toEqual([33.34, 33.33, 33.33]);
    expect(splitAmount(-100, [1, 1, 1])).toEqual([-33.34, -33.33, -33.33]);
    expect(splitAmount(10, [0, 0, 0])).toEqual([3.34, 3.33, 3.33]);
    expect(splitAmount(10, [])).toEqual([]);
  });

  it("answers the examples of the server", () => {
    for (const { step, lines, result, split } of examples) {
      const found = computeTaxes(taxed(lines), step);
      expect(JSON.parse(JSON.stringify(found))).toEqual(result);
      expect(splitAmount(found.total, quantities(lines), step)).toEqual(split);
    }
  });

  for (const [key, digest] of Object.entries(digests)) {
    const places = Number(key);
    it(`comes to the same for ${count} documents with ${places} decimals`, { timeout: 120_000 }, () => {
      const step = Number(`1e-${places}`);
      const counted = (value: number) => Math.round(value * 10 ** places);
      let value = 7;
      const add = (number: number) => {
        value = (value * 1_000_003 + number) % 2_147_483_647;
        if (value < 0) value += 2_147_483_647; // as in Python
      };
      for (const rows of documents(places)) {
        const found = computeTaxes(taxed(rows), step);
        for (const line of found.lines) for (const tax of Object.values(line.taxes)) add(counted(tax));
        const parts = splitAmount(found.total, quantities(rows), step).map(counted);
        parts.forEach(add);
        const total = counted(found.total);
        if (parts.reduce((sum, part) => sum + part, 0) !== total) throw new Error("the parts do not add up");
        if (found.lines.reduce((sum, line) => sum + counted(line.total), 0) !== total) throw new Error("the lines do not add up");
      }
      expect(value).toBe(digest);
    });
  }
});
