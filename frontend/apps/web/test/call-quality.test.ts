// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";
import { clockOf } from "../src/discuss/call/types";
import { bestLevel, fresh, LEVELS, next, type Quality, type Sample } from "../src/discuss/call/quality";

const after = (from: Quality, samples: (Sample | null)[], best = 0) => samples.reduce((quality, sample) => next(quality, sample, best), from);
const good: Sample = { lost: 0, delay: 40 };
const bad: Sample = { lost: 0.1, delay: 40 };
const times = <T>(count: number, value: T) => Array.from({ length: count }, () => value);

describe("the picture gives way to the sound", () => {
  it("gets worse after two bad seconds, not after one", () => {
    expect(after(fresh(0), [bad])).toMatchObject({ level: 0, weak: false });
    expect(after(fresh(0), [bad, good, bad])).toMatchObject({ level: 0, weak: false });
    expect(after(fresh(0), [bad, bad])).toMatchObject({ level: 1, weak: true });
    expect(after(fresh(0), [{ lost: 0, delay: 900 }, { lost: 0, delay: 900 }]).level).toBe(1);
  });

  it("does not wait when much is lost, and stops the picture in the end", () => {
    expect(after(fresh(0), [{ lost: 0.4, delay: 40 }]).level).toBe(1);
    const worst = after(fresh(0), times(20, { lost: 0.4, delay: 40 }));
    expect(worst.level).toBe(LEVELS.length - 1);
    expect(LEVELS[worst.level].rate).toBe(0);
  });

  it("comes back a step each ten good seconds, and says sooner that all is well", () => {
    const low = after(fresh(0), times(6, bad));
    expect(low).toMatchObject({ level: 3, weak: true });
    expect(after(low, times(3, good))).toMatchObject({ level: 3, weak: false });
    expect(after(low, times(10, good)).level).toBe(2);
    expect(after(low, times(60, good)).level).toBe(0);
  });

  it("starts lower with more people, and lower still beside a screen", () => {
    expect([1, 2, 3].map((others) => bestLevel(others))).toEqual([0, 1, 2]);
    expect(bestLevel(3, true)).toBe(3);
    expect(LEVELS[bestLevel(9, true)].rate).toBeGreaterThan(0);
    expect(after(fresh(0), [good], 2).level).toBe(2);
    expect(after(fresh(2), times(40, good), 2).level).toBe(2);
  });

  it("changes nothing without a report", () => {
    expect(after(fresh(1), [null, null], 1)).toEqual(fresh(1));
  });
});

it("shows how long a call lasts", () => {
  expect([0, 65, 3_729].map(clockOf)).toEqual(["0:00", "1:05", "1:02:09"]);
});
