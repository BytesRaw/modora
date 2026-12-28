// SPDX-License-Identifier: Apache-2.0
import { expect, test } from "vitest";
import { FIT, keptIn, MOST_ZOOM, wheelFactor, zoomedTo } from "../src/zoom";

test("the point under the pointer stays where it is", () => {
  const once = zoomedTo(FIT, 2, { x: 100, y: -40 });
  expect(once).toEqual({ scale: 2, x: -100, y: 40 });
  const twice = zoomedTo(once, 4, { x: 100, y: -40 });
  expect((100 - twice.x) / twice.scale).toBeCloseTo((100 - once.x) / once.scale);
  expect(zoomedTo(twice, 1, { x: 100, y: -40 })).toEqual({ scale: 1, x: 0, y: 0 });
});

test("never smaller than what fits, nor larger than the most", () => {
  expect(zoomedTo(FIT, 0.2).scale).toBe(1);
  expect(zoomedTo(FIT, 99).scale).toBe(MOST_ZOOM);
});

test("a picture is moved to its edges and no further", () => {
  const room = { width: 1000, height: 600 };
  expect(keptIn({ scale: 2, x: 900, y: 900 }, { width: 800, height: 200 }, room)).toEqual({ scale: 2, x: 300, y: 0 });
  expect(keptIn({ scale: 1, x: 50, y: -50 }, { width: 800, height: 200 }, room)).toEqual(FIT);
});

test("up is larger, down smaller, by a bounded step whatever the wheel counts in", () => {
  const turn = (deltaY: number, deltaMode = 0, ctrlKey = false) => wheelFactor({ deltaY, deltaMode, ctrlKey });
  expect(turn(-100)).toBeGreaterThan(1.2);
  expect(turn(-100) * turn(100)).toBeCloseTo(1);
  expect(turn(-3, 1)).toBeCloseTo(turn(-99));
  expect(turn(-5000)).toBe(turn(-400, 2));
  expect(turn(-5, 0, true)).toBeGreaterThan(turn(-5));
});
