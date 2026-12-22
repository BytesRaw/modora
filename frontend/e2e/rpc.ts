// SPDX-License-Identifier: Apache-2.0
/** Calls the RPC API as the user of a page, to prepare and remove the records of a test. */
import { type APIRequestContext, expect } from "@playwright/test";

export async function rpc(request: APIRequestContext, model: string, method: string, args: unknown[] = [], ids: number[] = []) {
  const info = await (await request.get("/web/session/info")).json();
  const response = await request.post(`/rpc/${model}/${method}`, {
    headers: { "X-CSRF-Token": info.csrf_token },
    data: { ids, args, kwargs: {}, context: {} },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}
