// SPDX-License-Identifier: Apache-2.0
import { afterEach, expect, test, vi } from "vitest";
import { applyGlass, applyTheme, isNight, storedGlass, storedTheme, switchTheme } from "../src/theme";

const root = document.documentElement;

afterEach(() => {
  localStorage.clear();
  delete root.dataset.theme;
  delete root.dataset.glass;
  root.removeAttribute("data-night");
  vi.unstubAllGlobals();
});

test("the theme and the glass are set on <html> and remembered on the device", () => {
  applyTheme("dark");
  expect(root.dataset.theme).toBe("dark");
  expect(root.hasAttribute("data-night")).toBe(true);
  expect(storedTheme()).toBe("dark");
  applyTheme("system"); // no device preference in jsdom: light
  expect(root.dataset.theme).toBeUndefined();
  expect(root.hasAttribute("data-night")).toBe(false);
  expect(storedTheme()).toBe("system");

  expect(storedGlass()).toBe("clear");
  applyGlass("tinted");
  expect(root.dataset.glass).toBe("tinted");
  expect(storedGlass()).toBe("tinted");
});

test("system follows the device", () => {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query.includes("dark"),
    addEventListener() {},
    removeEventListener() {},
  }));
  expect(isNight("system")).toBe(true);
  expect(isNight("light")).toBe(false);
});

test("without view transitions, or with reduced motion, the theme changes at once", async () => {
  await switchTheme("dark");
  expect(root.dataset.theme).toBe("dark");

  const start = vi.fn((update: () => void) => {
    update();
    return { ready: Promise.resolve(), finished: Promise.resolve() };
  });
  Object.assign(document, { startViewTransition: start });
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query.includes("reduced-motion"),
    addEventListener() {},
    removeEventListener() {},
  }));
  await switchTheme("light");
  expect(root.dataset.theme).toBe("light");
  expect(start).not.toHaveBeenCalled();
  delete (document as { startViewTransition?: unknown }).startViewTransition;
});
