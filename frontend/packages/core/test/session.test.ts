// SPDX-License-Identifier: Apache-2.0
import { afterEach, expect, it, vi } from "vitest";
import { connection, keepTimeZone, type SessionInfo, updatePreferences } from "../src";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const answer = (body: string, status = 200) => vi.fn(async (_url: string, _init: RequestInit) => new Response(body, { status, headers: { "Content-Type": "application/json" } }));
const session = (more: Partial<SessionInfo>) => ({ uid: 2, tz: "UTC", lang: "en_US", csrf_token: "x", db: "one", ...more }) as SessionInfo;
const browserIn = (timeZone: string) =>
  vi.spyOn(Intl.DateTimeFormat.prototype, "resolvedOptions").mockReturnValue({ timeZone } as Intl.ResolvedDateTimeFormatOptions);

it("gives a user without a time zone that of the browser", async () => {
  const sent = answer("true");
  vi.stubGlobal("fetch", sent);
  browserIn("Asia/Dubai");
  expect(await keepTimeZone(session({ tz_known: false }))).toMatchObject({ tz: "Asia/Dubai", tz_known: true });
  expect(JSON.parse(String(sent.mock.calls[0]?.[1].body)).args).toEqual([{ tz: "Asia/Dubai" }]);
  expect(connection.context.tz).toBe("Asia/Dubai");
});

it("leaves a time zone that was chosen, and starts without one the server refuses", async () => {
  const sent = answer(JSON.stringify({ error: { message: "unknown timezone" } }), 422);
  vi.stubGlobal("fetch", sent);
  browserIn("Mars/Base");
  expect((await keepTimeZone(session({ tz: "Europe/Paris", tz_known: true }))).tz).toBe("Europe/Paris");
  expect(sent).not.toHaveBeenCalled();
  expect((await keepTimeZone(session({ tz_known: false }))).tz).toBe("UTC");
});

it("saves preferences with a request that outlives the page", async () => {
  const sent = vi.fn(async (_url: string, _init: RequestInit) => new Response("true", { headers: { "Content-Type": "application/json" } }));
  vi.stubGlobal("fetch", sent);
  await updatePreferences({ glass: "tinted" });
  expect(sent.mock.calls[0]?.[0]).toBe("/rpc/auth.user/update_preferences");
  expect(sent.mock.calls[0]?.[1].keepalive).toBe(true);
});
