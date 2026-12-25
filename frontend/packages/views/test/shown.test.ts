// SPDX-License-Identifier: Apache-2.0
import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import { idsIn, shownIds } from "../src/shown";

describe("the records on the screen", () => {
  it("are found in lists, pages and boards", () => {
    expect([...idsIn({ length: 2, records: [{ id: 1 }, { id: 2 }] })]).toEqual([1, 2]);
    expect([...idsIn({ pages: [{ records: [{ id: 1 }] }, { records: [{ id: 3 }] }] })]).toEqual([1, 3]);
    expect([...idsIn({ groups: [{ stage_id: { id: 9 } }], columns: [{ value: 9, records: [{ id: 4 }] }] })]).toEqual([4]);
    expect([...idsIn(undefined)]).toEqual([]);
  });

  it("are the open one alone in a form", () => {
    expect([...shownIds(new QueryClient(), "x.order", 7)]).toEqual([7]);
  });
});
