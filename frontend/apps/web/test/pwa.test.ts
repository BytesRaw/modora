// SPDX-License-Identifier: Apache-2.0
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { forgetUser, onSignOut, runSignOut, unsaved, useUnsaved } from "@modora/core";
import { renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { deviceName, keyBytes, pushSupport, whereHeldBack } from "../src/push";
import { isMacSafari, mayReload } from "../src/pwa";

afterEach(() => {
  document.body.innerHTML = "";
  localStorage.clear();
  sessionStorage.clear();
});

describe("moving to another release", () => {
  it("waits for what is being written", () => {
    expect(mayReload()).toBe(true);
    const form = renderHook(({ dirty }) => useUnsaved(dirty), { initialProps: { dirty: true } });
    expect(unsaved.count()).toBe(1);
    expect(mayReload()).toBe(false);
    form.rerender({ dirty: false });
    expect(mayReload()).toBe(true);
    form.rerender({ dirty: true });
    form.unmount();
    expect(unsaved.count()).toBe(0);
  });

  it("waits for a dialog and a field in use", () => {
    document.body.innerHTML = '<div role="dialog"></div>';
    expect(mayReload()).toBe(false);
    document.body.innerHTML = "<input>";
    expect(mayReload()).toBe(true);
    document.querySelector("input")?.focus();
    expect(mayReload()).toBe(false);
  });
});

describe("signing out", () => {
  it("leaves only the looks of the device", async () => {
    const looks = { "modora.theme": "dark", "modora.glass": "clear", "modora.sidebar.collapsed": "1" };
    const theirs = ["modora.recent.db.2", "modora.discuss.draft.4", "modora.push"];
    for (const [key, value] of Object.entries(looks)) localStorage.setItem(key, value);
    for (const key of theirs) localStorage.setItem(key, "x");
    localStorage.setItem("another-program", "stays");
    sessionStorage.setItem("modora.screens", "x");
    await forgetUser();
    expect({ ...localStorage }).toEqual({ ...looks, "another-program": "stays" });
    expect(sessionStorage.length).toBe(0);
  });

  it("goes on when a clean-up fails", async () => {
    const good = vi.fn();
    const undo = [onSignOut(() => Promise.reject(new Error("offline"))), onSignOut(() => { throw new Error("no"); }), onSignOut(good)];
    await runSignOut();
    expect(good).toHaveBeenCalledOnce();
    undo.forEach((stop) => stop());
  });
});

describe("installing", () => {
  it("knows the Safari that has Add to Dock", () => {
    const mac = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko)";
    expect(isMacSafari(`${mac} Version/19.0 Safari/605.1.15`)).toBe(true);
    expect(isMacSafari(`${mac} Version/16.6 Safari/605.1.15`)).toBe(false);
    expect(isMacSafari(`${mac} Chrome/142.0.0.0 Safari/537.36`)).toBe(false);
    expect(isMacSafari("Mozilla/5.0 (iPhone; CPU iPhone OS 19_0) Version/19.0 Mobile/15E148 Safari/604.1")).toBe(false);
  });
});

describe("push", () => {
  it("reads the server's key", () => {
    expect([...keyBytes("BP-_AA")]).toEqual([4, 255, 191, 0]);
  });

  it("names the device", () => {
    expect(deviceName("Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) Version/19.0 Mobile/15E148 Safari/604.1")).toBe("Safari on iPhone");
    expect(deviceName("Mozilla/5.0 (Linux; Android 16) Chrome/142.0 Mobile Safari/537.36")).toBe("Chrome on Android");
    expect(deviceName("Mozilla/5.0 (Windows NT 10.0) Chrome/142.0 Safari/537.36 Edg/142.0")).toBe("Edge on Windows");
    expect(deviceName("something")).toBe("Browser");
  });

  it("says where a computer holds notifications back, and nothing on phones", () => {
    expect(whereHeldBack("Mozilla/5.0 (Windows NT 10.0) Chrome/142.0 Safari/537.36")).toContain("those of Chrome");
    expect(whereHeldBack("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Version/19.0 Safari/605.1.15")).toContain("allow Safari");
    expect(whereHeldBack("Mozilla/5.0 (iPhone; CPU iPhone OS 19_0 like Mac OS X) Version/19.0 Mobile/15E148 Safari/604.1")).toBe("");
    expect(whereHeldBack("Mozilla/5.0 (Linux; Android 16) Chrome/142.0 Mobile Safari/537.36")).toBe("");
  });

  it("is not there without a service worker", () => {
    expect(pushSupport()).toBe("none");
  });

  it("needs the installed app on iOS", () => {
    const agent = vi.spyOn(navigator, "userAgent", "get").mockReturnValue("Mozilla/5.0 (iPhone; CPU iPhone OS 19_0)");
    expect(pushSupport()).toBe("install");
    agent.mockRestore();
  });
});

describe("the service worker", () => {
  /** Runs `src/sw.js` as the server sends it and returns what it does with a request. */
  function worker() {
    const source = readFileSync(join(import.meta.dirname, "../src/sw.js"), "utf-8")
      .replace("__VERSION__", "v1")
      .replace("__FILES__", '["/web/static/web/dist/react.js"]')
      .replace("__RESERVED__", '["content","export","session","static","sw.js"]');
    const handlers: Record<string, (event: unknown) => void> = {};
    const caches = { open: async () => ({ match: async () => "kept", put: async () => undefined }), match: async () => undefined, keys: async () => [] };
    const scope = { addEventListener: (type: string, handler: (event: unknown) => void) => (handlers[type] = handler), location: { origin: "https://m.example" } };
    new Function("self", "caches", "fetch", source)(scope, caches, async () => ({ ok: false }));
    return (url: string, mode = "cors", method = "GET") => {
      const respondWith = vi.fn();
      handlers.fetch?.({ request: { url: `https://m.example${url}`, method, mode }, respondWith });
      return respondWith.mock.calls.length > 0;
    };
  }

  it("serves pages and files of the program, and never what is about records", () => {
    const takes = worker();
    for (const page of ["/web", "/web/contacts/4", "/web/login?next=x"]) expect(takes(page, "navigate"), page).toBe(true);
    for (const file of ["/web/static/web/dist/assets/a-1.js", "/web/static/web/dist/react.js", "/web/static/shop/dist/x.js"]) expect(takes(file), file).toBe(true);
    for (const other of ["/web/content/4", "/web/export/xlsx", "/report/x/1", "/", "/webshop"]) expect(takes(other, "navigate"), other).toBe(false);
    for (const data of ["/rpc", "/rpc/contact.contact/read", "/web/session/info", "/web/content/4", "/api/v1/x"]) expect(takes(data), data).toBe(false);
    expect(takes("/web/static/shop/dist/x.js", "cors", "POST")).toBe(false);
  });
});
