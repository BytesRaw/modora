// SPDX-License-Identifier: Apache-2.0
/** Which records are on the screen: changes of these are shown sooner than those of others. */

import type { QueryClient } from "@tanstack/react-query";

/** The ids in what the queries of a view answered: rows, pages of rows and columns of cards. */
export function idsIn(data: unknown, found = new Set<number>()): Set<number> {
  if (!data || typeof data !== "object") return found;
  const { records, pages, columns } = data as { records?: unknown; pages?: unknown; columns?: unknown };
  if (Array.isArray(records)) {
    for (const row of records) if (typeof row?.id === "number") found.add(row.id);
  }
  for (const parts of [pages, columns]) if (Array.isArray(parts)) for (const part of parts) idsIn(part, found);
  return found;
}

/** The records of `model` on the screen: the open one, or those its views have loaded. */
export function shownIds(client: QueryClient, model: string, openId: number | null): Set<number> {
  if (openId) return new Set([openId]);
  const found = new Set<number>();
  for (const [, data] of client.getQueriesData({ queryKey: ["records", model], type: "active" })) idsIn(data, found);
  return found;
}
