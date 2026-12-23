// SPDX-License-Identifier: Apache-2.0
import { afterEach, expect, it, vi } from "vitest";
import { updatePreferences } from "../src";

afterEach(() => vi.unstubAllGlobals());

it("saves preferences with a request that outlives the page", async () => {
  const sent = vi.fn(async (_url: string, _init: RequestInit) => new Response("true", { headers: { "Content-Type": "application/json" } }));
  vi.stubGlobal("fetch", sent);
  await updatePreferences({ glass: "tinted" });
  expect(sent.mock.calls[0]?.[0]).toBe("/rpc/auth.user/update_preferences");
  expect(sent.mock.calls[0]?.[1].keepalive).toBe(true);
});
