// SPDX-License-Identifier: Apache-2.0
import { QueryClient } from "@tanstack/react-query";
import { expect, test } from "vitest";
import { viewsShowing } from "@modora/core";

test("a changed view reloads the screens of its model and those with its records as lines", () => {
  const client = new QueryClient();
  client.setQueryData(["views", "line", ["list"], null], { models: { line: {} } });
  client.setQueryData(["views", "order", ["form"], null], { models: { order: {}, line: {} } });
  client.setQueryData(["views", "contact", ["form"], null], { models: { contact: {} } });
  const found = client.getQueryCache().findAll(viewsShowing("line")).map((query) => query.queryKey[1]);
  expect(found.sort()).toEqual(["line", "order"]);
});
