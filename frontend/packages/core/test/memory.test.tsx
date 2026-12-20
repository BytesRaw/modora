// SPDX-License-Identifier: Apache-2.0
/** What a screen keeps: found again by its id, by its user only, and after a reload. */
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { forgetScreens, rememberScreensOf, screenMemory, ScreenMemoryContext, useKept } from "../src/memory";

beforeEach(() => {
  rememberScreensOf("db:1");
  forgetScreens();
});

const inScreen = (id: string) => {
  const memory = screenMemory(id);
  return ({ children }: { children: ReactNode }) => <ScreenMemoryContext.Provider value={memory}>{children}</ScreenMemoryContext.Provider>;
};

describe("screen memory", () => {
  it("a view opened again under the same id starts where it was left", () => {
    const first = renderHook(() => useKept("page", 1), { wrapper: inScreen("a") });
    act(() => first.result.current[1]((page) => page + 2));
    first.unmount();
    expect(renderHook(() => useKept("page", 1), { wrapper: inScreen("a") }).result.current[0]).toBe(3);
    expect(renderHook(() => useKept("page", 1), { wrapper: inScreen("b") }).result.current[0]).toBe(1);
    expect(renderHook(() => useKept("page", 1)).result.current[0]).toBe(1); // a dialog
  });

  it("an emptied value stays empty", () => {
    const first = renderHook(() => useKept<string[]>("facets", ["mine"]), { wrapper: inScreen("a") });
    act(() => first.result.current[1]([]));
    first.unmount();
    expect(renderHook(() => useKept<string[]>("facets", ["mine"]), { wrapper: inScreen("a") }).result.current[0]).toEqual([]);
  });

  it("survives a reload, for the same user only", async () => {
    screenMemory("a").set("page", 4);
    window.dispatchEvent(new Event("pagehide"));
    vi.resetModules(); // the page loads again
    const reloaded = await import("../src/memory");
    reloaded.rememberScreensOf("db:1");
    expect(reloaded.screenMemory("a").get("page")).toBe(4);
    reloaded.rememberScreensOf("db:2");
    expect(reloaded.screenMemory("a").get("page")).toBeUndefined();
  });

  it("logging out forgets, and the oldest screens go first", () => {
    for (let i = 0; i < 60; i++) screenMemory(`s${i}`).set("n", i);
    expect(screenMemory("s0").get("n")).toBeUndefined();
    expect(screenMemory("s59").get("n")).toBe(59);
    forgetScreens();
    expect(screenMemory("s59").get("n")).toBeUndefined();
    expect(window.sessionStorage.getItem("modora.screens")).toBeNull();
  });
});
