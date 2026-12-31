// SPDX-License-Identifier: Apache-2.0
/** The company switcher: branches below their company, and what one click shows. */
import type { Company } from "@modora/core";
import { describe, expect, test } from "vitest";
import { companyRows, companyScopes, sameCompanies, withCurrent } from "../src/company-tree";

const company = (id: number, parent_id: number | null = null): Company => ({ id, name: `C${id}`, parent_id, logo: false });
const ALL = [company(1), company(4), company(2, 1), company(5, 4), company(3, 1), company(6, 3)];
const shape = (companies: Company[]) => companyRows(companies).map((row) => [row.company.id, row.depth, row.root.id]);
const scopes = (companies: Company[], current: number) => companyScopes(companyRows(companies), current).map(({ key, ids }) => [key, ids]);

test("branches stand below their company, at any depth", () => {
  expect(shape(ALL)).toEqual([[1, 0, 1], [2, 1, 1], [3, 1, 1], [6, 2, 1], [4, 0, 4], [5, 1, 4]]);
});

test("a branch of a company the user may not choose is still listed", () => {
  expect(shape([company(2, 1), company(6, 3)])).toEqual([[2, 0, 2], [6, 0, 6]]);
});

describe("one click", () => {
  test("shows the company, its group or all, with the current company first", () => {
    expect(scopes(ALL, 1)).toEqual([["one", [1]], ["group", [1, 2, 3, 6]], ["all", [1, 2, 3, 6, 4, 5]]]);
    expect(scopes(ALL, 3)).toEqual([["one", [3]], ["group", [3, 1, 2, 6]], ["all", [3, 1, 2, 6, 4, 5]]]);
  });

  test("offers no group that is one company or everything", () => {
    expect(scopes([company(1), company(2, 1)], 2)).toEqual([["one", [2]], ["all", [2, 1]]]);
    expect(scopes([company(1), company(2), company(3, 2)], 1)).toEqual([["one", [1]], ["all", [1, 2, 3]]]);
  });

  test("on a shown company keeps the others, on another one shows it alone", () => {
    expect(withCurrent([1, 2, 3], 3)).toEqual([3, 1, 2]);
    expect(withCurrent([1, 2], 4)).toEqual([4]);
  });
});

test("the order of the others does not matter", () => {
  expect(sameCompanies([1, 2, 3], [1, 3, 2])).toBe(true);
  expect(sameCompanies([1, 2], [1, 3])).toBe(false);
});
