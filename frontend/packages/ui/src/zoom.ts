// SPDX-License-Identifier: Apache-2.0
/** How large a file is shown, and where: with the wheel or two fingers at the point they are at,
 * by drag, by button. A size of 1 is what fits. */

export interface Zoomed {
  scale: number;
  /** How far the middle of the picture is from the middle of the room it has, in pixels. */
  x: number;
  y: number;
}

export const FIT: Zoomed = { scale: 1, x: 0, y: 0 };
export const MOST_ZOOM = 10;

const between = (value: number, least: number, most: number) => Math.min(most, Math.max(least, value));

/** How much one turn of the wheel changes the size. A notch of a mouse is about 100 pixels, and
 * two fingers on a touchpad come as many small turns with Ctrl. */
export function wheelFactor(event: Pick<WheelEvent, "deltaY" | "deltaMode" | "ctrlKey">): number {
  const pixels = event.deltaY * (event.deltaMode === 1 ? 33 : event.deltaMode === 2 ? 400 : 1);
  return 2 ** between(-pixels / (event.ctrlKey ? 100 : 300), -0.5, 0.5);
}

/** `now` at another size, with the point `at` (from the middle of the room) staying where it is. */
export function zoomedTo(now: Zoomed, scale: number, at: { x: number; y: number } = { x: 0, y: 0 }): Zoomed {
  const next = between(scale, 1, MOST_ZOOM);
  const by = next / now.scale;
  return { scale: next, x: at.x - (at.x - now.x) * by, y: at.y - (at.y - now.y) * by };
}

/** Kept in the room: moved no further than its edges, and in the middle where it fits. */
export function keptIn(now: Zoomed, picture: { width: number; height: number }, room: { width: number; height: number }): Zoomed {
  const x = Math.max(0, (picture.width * now.scale - room.width) / 2);
  const y = Math.max(0, (picture.height * now.scale - room.height) / 2);
  // (+ 0: never a minus zero)
  return { scale: now.scale, x: between(now.x, -x, x) + 0, y: between(now.y, -y, y) + 0 };
}
