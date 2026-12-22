// SPDX-License-Identifier: Apache-2.0
/**
 * What the user has on screen, for the assistant (PLAN P12.6): the open action, its model,
 * the open record or the selected rows. Views report it; Ora's panel reads it.
 *
 * Also the signal that records changed outside a view (Ora applied an approved change):
 * views showing those models reload, keeping unsaved edits.
 */

export interface Screen {
  /** The title of the open action ("Orders"). */
  action?: string;
  model?: string;
  /** The open record (a form). */
  id?: number | null;
  /** The selected rows (a list). */
  ids?: number[];
  /** A short label of the open record, for the panel ("SO00042"). */
  label?: string;
}

type Listener = () => void;

let current: Screen = {};
const listeners = new Set<Listener>();

export const screen = {
  get(): Screen {
    return current;
  },
  /** Replace what is on screen (a new action or record). */
  set(next: Screen): void {
    current = next;
    for (const listener of listeners) listener();
  },
  /** Change part of it (a selection), if it still shows `model`. */
  patch(model: string, part: Partial<Screen>): void {
    if (current.model !== model) return;
    current = { ...current, ...part };
    for (const listener of listeners) listener();
  },
  subscribe(listener: Listener): () => void {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },
};

const CHANGED = "modora:records-changed";

/** Tell the views that records of `models` changed (they reload). For changes of other users,
 * `ids` are the records concerned, or `null` when there are too many to list. */
export function recordsChanged(models: string[], ids?: number[] | null): void {
  if (typeof window === "undefined" || !models.length) return;
  window.dispatchEvent(new CustomEvent(CHANGED, { detail: { models, ids } }));
}

/** Follow changes made outside the view; returns a function that stops following. The handler
 * gets the models, and `ids` when others made the change (see {@link recordsChanged}). */
export function onRecordsChanged(handler: (models: string[], ids?: number[] | null) => void): () => void {
  if (typeof window === "undefined") return () => {};
  const listener = (event: Event) => {
    const { models, ids } = (event as CustomEvent<{ models: string[]; ids?: number[] | null }>).detail;
    handler(models, ids);
  };
  window.addEventListener(CHANGED, listener);
  return () => window.removeEventListener(CHANGED, listener);
}
