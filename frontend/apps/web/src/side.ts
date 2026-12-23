// SPDX-License-Identifier: Apache-2.0
/** The place at the side of the page has room for one panel (Ora's or the chat's): opening one
 * closes the other. */

const closers = new Map<string, () => void>();

/** `close` closes the panel `name` when another one opens. */
export function sidePanel(name: string, close: () => void): void {
  closers.set(name, close);
}

/** The panel `name` opens. */
export function takeSide(name: string): void {
  for (const [other, close] of closers) if (other !== name) close();
}
