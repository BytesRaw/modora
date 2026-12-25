// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { bus } from "../src/bus";
import { LONGEST, LONGEST_SHOWN, nextPause, PAUSE, useFollowRecords } from "../src/live";
import { onRecordsChanged } from "../src/screen";

describe("the pause between two reloads", () => {
  it("doubles while others keep changing records, and is short again after a quiet time", () => {
    let pause = PAUSE;
    const seen = [];
    for (let n = 0; n < 7; n++) seen.push((pause = nextPause(pause, pause + 100)));
    expect(seen).toEqual([6_000, 12_000, 24_000, 48_000, LONGEST, LONGEST, LONGEST]);
    expect(nextPause(pause, 2 * LONGEST)).toBe(PAUSE);
    expect(nextPause(PAUSE, Date.now())).toBe(PAUSE); // the first reload
  });
});

describe("following the records of a model", () => {
  let change: (ids: number[] | null) => void = () => undefined;
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(bus, "subscribe").mockImplementation((_channel, handler) => {
      change = (ids) => handler({ payload: { ids, client: "another page" } } as never);
      return () => undefined;
    });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  /** The seconds after which the page reloaded while somebody changes `id` every second. */
  function reloads(id: number | null, seconds: number): number[] {
    const start = Date.now();
    const times: number[] = [];
    const stop = onRecordsChanged(() => times.push(Math.round((Date.now() - start) / 1000)));
    const { unmount } = renderHook(() => useFollowRecords("x.order", () => new Set([1, 2])));
    for (let n = 0; n < seconds; n++) {
      act(() => {
        change(id === null ? null : [id]);
        vi.advanceTimersByTime(1000);
      });
    }
    unmount();
    stop();
    return times;
  }

  it("reloads less and less often in a steady stream of changes", () => {
    const others = reloads(99, 300);
    expect(others[0]).toBeLessThanOrEqual(1);
    expect(others.length).toBeLessThanOrEqual(9);
    const gaps = others.slice(1).map((at, n) => at - others[n]);
    expect(Math.max(...gaps)).toBeLessThanOrEqual(LONGEST / 1000 + 2);
  });

  it("keeps up with changes of the records on the screen", () => {
    for (const id of [1, null]) {
      const times = reloads(id, 120);
      const gaps = times.slice(1).map((at, n) => at - times[n]);
      expect(Math.max(...gaps)).toBeLessThanOrEqual(LONGEST_SHOWN / 1000 + 2);
    }
  });

  it("does not let a change on the screen wait for the others", () => {
    const start = Date.now();
    reloads(99, 200); // the pause is long now, in a page of its own
    const times: number[] = [];
    const stop = onRecordsChanged(() => times.push(Date.now()));
    const { unmount } = renderHook(() => useFollowRecords("x.order", () => new Set([1])));
    for (let n = 0; n < 100; n++) act(() => (change([99]), vi.advanceTimersByTime(1000)));
    const at = Date.now();
    act(() => (change([1]), vi.advanceTimersByTime(LONGEST_SHOWN + 1000)));
    expect(times.some((time) => time >= at && time <= at + LONGEST_SHOWN + 1000)).toBe(true);
    expect(at).toBeGreaterThan(start);
    unmount();
    stop();
  });
});
