// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { afterEach, expect, test } from "vitest";
import { readStudioChoice, studioOff } from "../src/studio";

afterEach(() => sessionStorage.clear());

test("?studio=off holds for the tab until ?studio=on", () => {
  expect(studioOff()).toBe(false);
  readStudioChoice("?view=kanban");
  expect(studioOff()).toBe(false);
  readStudioChoice("?studio=off");
  expect(studioOff()).toBe(true);
  readStudioChoice(""); // the next page of the tab
  expect(studioOff()).toBe(true);
  readStudioChoice("?studio=on");
  expect(studioOff()).toBe(false);
});
