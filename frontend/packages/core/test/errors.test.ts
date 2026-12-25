// SPDX-License-Identifier: Apache-2.0
import { afterEach, expect, it, vi } from "vitest";
import { applySession, connection, reportClientError, type SessionInfo } from "../src";

afterEach(() => {
  vi.unstubAllGlobals();
  connection.csrfToken = "";
});

it("keeps an error of the page's start until the session is there, and sends it once", () => {
  const sent = vi.fn(async (_url: string, _init: RequestInit) => new Response("null", { headers: { "Content-Type": "application/json" } }));
  vi.stubGlobal("fetch", sent);
  vi.stubGlobal("window", { location: { pathname: "/web/contacts", search: "" } });
  reportClientError("error", new Error("too early"));
  reportClientError("error", new Error("too early"));
  expect(sent).not.toHaveBeenCalled();
  const info = { csrf_token: "token", db: null, uid: 7 } as unknown as SessionInfo;
  applySession(info);
  applySession(info);
  expect(sent).toHaveBeenCalledTimes(1);
  const [url, init] = sent.mock.calls[0] as [string, RequestInit];
  expect(url).toBe("/web/client/error");
  expect(JSON.parse(String(init.body))).toMatchObject({ message: "Error: too early", url: "/web/contacts" });
  expect(init.headers).toMatchObject({ "X-CSRF-Token": "token" });
});

it("does not send the browser's note about sizes that change while it measures", () => {
  const sent = vi.fn(async () => new Response("null", { headers: { "Content-Type": "application/json" } }));
  vi.stubGlobal("fetch", sent);
  vi.stubGlobal("window", { location: { pathname: "/web", search: "" } });
  connection.csrfToken = "token";
  reportClientError("error", "ResizeObserver loop completed with undelivered notifications.");
  expect(sent).not.toHaveBeenCalled();
});
