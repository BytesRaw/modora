// SPDX-License-Identifier: Apache-2.0
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { FileLinks, fileKind } from "../src/viewer";

const file = (id: number, name: string, type: string) => ({ id, name, type, size: 2_000, src: `/web/content/${id}`, download: `/web/content/${id}?download=1` });
const files = [file(1, "plan.png", "image/png"), file(2, "book.xlsx", "application/vnd.ms-excel"), file(3, "notes.txt", "text/plain; charset=utf-8")];

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, text: async () => "<b>seat 12</b>" })));
  render(<FileLinks files={files}>{(one) => ({ content: one.name })}</FileLinks>);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("shows the files it can one after the other, and leaves the others to download", async () => {
  expect(screen.getByRole("link", { name: "book.xlsx" }).getAttribute("href")).toBe("/web/content/2?download=1");
  fireEvent.click(screen.getByRole("link", { name: "plan.png" }));
  const viewer = screen.getByRole("dialog", { name: "plan.png" });
  expect(viewer.textContent).toContain("1 of 2");
  expect(screen.getByRole("link", { name: "Download" }).getAttribute("href")).toBe("/web/content/1?download=1");
  fireEvent.keyDown(viewer, { key: "ArrowRight" });
  // as it is written, never as a page
  await waitFor(() => expect(screen.getByRole("dialog", { name: "notes.txt" }).querySelector("pre")?.textContent).toBe("<b>seat 12</b>"));
  fireEvent.click(screen.getByRole("button", { name: "Previous file" }));
  fireEvent.error(screen.getByAltText("plan.png"));
  expect(screen.getByRole("alert").textContent).toContain("cannot be shown here");
  fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("a picture gets larger with the wheel, the buttons and keys, and fits again", () => {
  fireEvent.click(screen.getByRole("link", { name: "plan.png" }));
  const viewer = screen.getByRole("dialog");
  const picture = screen.getByRole("button", { name: "Show in full size" });
  const scale = () => Number(/scale\(([\d.]+)\)/.exec(picture.style.transform)?.[1]);
  expect(scale()).toBe(1);
  expect(fireEvent.wheel(picture, { deltaY: -100 })).toBe(false); // the page stays as it is
  const once = scale();
  expect(once).toBeGreaterThan(1.2);
  fireEvent.click(screen.getByRole("button", { name: "Larger" }));
  expect(scale()).toBeGreaterThan(once);
  // the arrows move a large picture, not to the next file
  fireEvent.keyDown(viewer, { key: "ArrowRight" });
  expect(screen.getByRole("dialog", { name: "plan.png" })).toBeTruthy();
  fireEvent.keyDown(viewer, { key: "0" });
  expect(scale()).toBe(1);
  expect((screen.getByRole("button", { name: "Smaller" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.keyDown(viewer, { key: "+" });
  expect(scale()).toBeGreaterThan(1);
});

test("a text scrolls with the wheel, and gets larger with Ctrl", async () => {
  fireEvent.click(screen.getByRole("link", { name: "notes.txt" }));
  const text = await waitFor(() => screen.getByText("<b>seat 12</b>"));
  const scale = () => Number(text.style.getPropertyValue("--md-viewer-zoom"));
  fireEvent.wheel(text, { deltaY: -100 });
  expect(scale()).toBe(1);
  expect(fireEvent.wheel(text, { deltaY: -100, ctrlKey: true })).toBe(false);
  expect(scale()).toBeGreaterThan(1);
});

test("a CSV shows as a table", async () => {
  cleanup();
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, text: async () => "seat;name\n12;<b>Ann</b>" })));
  render(<FileLinks files={[file(4, "seats.csv", "text/csv")]}>{(one) => ({ content: one.name })}</FileLinks>);
  fireEvent.click(screen.getByRole("link", { name: "seats.csv" }));
  expect((await screen.findByRole("columnheader", { name: "name" })).tagName).toBe("TH");
  expect(screen.getByRole("cell", { name: "<b>Ann</b>" })).toBeTruthy();
});

test("a press with Ctrl stays with the browser", () => {
  const link = screen.getByRole("link", { name: "plan.png" });
  link.addEventListener("click", (event) => event.preventDefault()); // jsdom opens no tabs
  fireEvent.click(link, { ctrlKey: true });
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("nothing a browser would run is shown", () => {
  for (const type of ["text/html", "image/svg+xml", "application/xhtml+xml", "text/xml", "application/javascript", ""]) expect(fileKind({ type })).toBeNull();
  expect(fileKind({ type: "text/plain", size: 5_000_000 })).toBeNull();
});
