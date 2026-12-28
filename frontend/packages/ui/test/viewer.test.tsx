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
