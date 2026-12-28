// SPDX-License-Identifier: Apache-2.0
/** How good a picture is sent, decided once a second from what the other side reports. The
 * sound is never touched: the picture gives way first (ARCHITECTURE §9.10). */

export interface Level {
  /** The picture is this many times smaller, on each side. */
  smaller: number;
  fps: number;
  /** Bits a second; 0: no picture is sent. */
  rate: number;
}

export const LEVELS: readonly Level[] = [
  { smaller: 1, fps: 30, rate: 1_200_000 },
  { smaller: 1.5, fps: 24, rate: 600_000 },
  { smaller: 2, fps: 15, rate: 300_000 },
  { smaller: 4, fps: 10, rate: 100_000 },
  { smaller: 4, fps: 1, rate: 0 },
];

/** What the last second was like, on the way to one person. */
export interface Sample {
  /** The share of the packets that were lost, 0 to 1. */
  lost: number;
  /** There and back, in milliseconds. */
  delay: number;
}

export interface Quality {
  level: number;
  /** Seconds in a row that were bad, or good. */
  bad: number;
  good: number;
  /** The connection is weak: the user is told. */
  weak: boolean;
}

const LOST = 0.05;
const DELAY = 500;
/** Seconds of a bad connection before the picture gives way, and of a good one before it
 * comes back a step. */
const DOWN = 2;
const UP = 10;
/** Good seconds after which nobody has to be told any more. */
const CALM = 3;

/** The best level for a call with this many others: each gets a picture of their own. */
export const bestLevel = (others: number, sharing = false): number => Math.min(3, Math.max(0, others - 1) + (sharing ? 1 : 0));

export const fresh = (best: number): Quality => ({ level: best, bad: 0, good: 0, weak: false });

export function next(before: Quality, sample: Sample | null, best: number): Quality {
  const level = Math.max(best, before.level);
  if (!sample) return { ...before, level };
  if (sample.lost > LOST || sample.delay > DELAY) {
    const bad = before.bad + 1;
    // a connection that loses a lot does not wait for the second bad second
    const down = bad >= DOWN || sample.lost > 4 * LOST;
    return down ? { level: Math.min(LEVELS.length - 1, level + 1), bad: 0, good: 0, weak: true } : { ...before, level, bad, good: 0 };
  }
  const good = before.good + 1;
  const weak = before.weak && good < CALM;
  return good < UP ? { level, bad: 0, good, weak } : { level: Math.max(best, level - 1), bad: 0, good: 0, weak: false };
}
