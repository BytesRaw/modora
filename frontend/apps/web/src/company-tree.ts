// SPDX-License-Identifier: Apache-2.0
/** What the company switcher shows: companies with their branches below them, and the choices
 * of companies to show that take one click. */

import type { Company } from "@modora/core";

export interface CompanyRow {
  company: Company;
  /** How deep it stands below a company the user may choose. */
  depth: number;
  /** The company at the top of its group: the group has one colour. */
  root: Company;
}

/** The companies in the order of the server, each followed by its branches. A branch of a company
 * the user may not choose stands on its own. */
export function companyRows(companies: Company[]): CompanyRow[] {
  const known = new Set(companies.map(({ id }) => id));
  const rows: CompanyRow[] = [];
  const add = (company: Company, depth: number, root: Company) => {
    rows.push({ company, depth, root });
    for (const branch of companies) if (branch.parent_id === company.id) add(branch, depth + 1, root);
  };
  for (const company of companies) {
    if (company.parent_id === null || !known.has(company.parent_id)) add(company, 0, company);
  }
  return rows;
}

export interface CompanyScope {
  key: "one" | "group" | "all";
  ids: number[];
}

/** What one click shows: the current company, its group when that is not everything, all. The
 * current company is always the first. */
export function companyScopes(rows: CompanyRow[], current: number): CompanyScope[] {
  const root = rows.find(({ company }) => company.id === current)?.root.id;
  const first = (found: CompanyRow[]) => [current, ...found.map(({ company }) => company.id).filter((id) => id !== current)];
  const group = first(rows.filter((row) => row.root.id === root));
  const all = first(rows);
  const scopes: CompanyScope[] = [{ key: "one", ids: [current] }];
  if (group.length > 1 && group.length < all.length) scopes.push({ key: "group", ids: group });
  scopes.push({ key: "all", ids: all });
  return scopes;
}

export const sameCompanies = (one: number[], other: number[]) => one.length === other.length && one.every((id) => other.includes(id));

/** The companies shown once `id` is the current one: the same ones when it is among them, else
 * it alone. */
export const withCurrent = (shown: number[], id: number) => (shown.includes(id) ? [id, ...shown.filter((other) => other !== id)] : [id]);
