// SPDX-License-Identifier: Apache-2.0
/** Calls the RPC API as the user of a page, to prepare and remove the records of a test, and says
 * what the page itself calls. */
import { type APIRequestContext, expect, type Request } from "@playwright/test";

export async function rpc(request: APIRequestContext, model: string, method: string, args: unknown[] = [], ids: number[] = [], kwargs: Record<string, unknown> = {}) {
  const info = await (await request.get("/web/session/info")).json();
  const response = await request.post(`/rpc/${model}/${method}`, {
    headers: { "X-CSRF-Token": info.csrf_token },
    data: { ids, args, kwargs, context: {} },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

/** The calls (`model.method`) a request of the client makes: one, or several that share it. */
export function callsOf(request: Request): string[] {
  const path = new URL(request.url()).pathname;
  if (path === "/rpc") {
    const { calls } = request.postDataJSON() as { calls: { model: string; method: string }[] };
    return calls.map(({ model, method }) => `${model}.${method}`);
  }
  const alone = /^\/rpc\/([^/]+)\/([^/]+)$/.exec(path);
  return alone ? [`${alone[1]}.${alone[2]}`] : [];
}
