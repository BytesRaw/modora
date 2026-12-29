// SPDX-License-Identifier: Apache-2.0
/** The records the user opened last, for the palette: where they are, kept in the browser. The
 * server gives their names when they are shown, so none is stored here and those deleted, or no
 * longer for the user, are left out. */

import { parseSteps, type SessionInfo, screen } from "@modora/core";
import { useEffect } from "react";

export interface Recent {
  model: string;
  id: number;
  /** The action it was opened in, as addresses name it. */
  ref: string;
}

const KEPT = 12;

const keyOf = (session: SessionInfo) => `modora.recent.${session.db ?? ""}.${session.uid}`; // not shown

export function readRecents(session: SessionInfo): Recent[] {
  try {
    const rows = JSON.parse(window.localStorage.getItem(keyOf(session)) ?? "[]");
    return Array.isArray(rows) ? rows.filter((row) => row && typeof row.model === "string" && Number.isInteger(row.id) && typeof row.ref === "string") : [];
  } catch {
    return [];
  }
}

/** Keeps the list while the shell is shown: each record opened in a form comes first. */
export function useRecents(session: SessionInfo): void {
  useEffect(
    () =>
      screen.subscribe(() => {
        const { model, id } = screen.get();
        if (!model || !id) return;
        const step = parseSteps(window.location.pathname.replace(/^\/web\/?/, "")).pop();
        if (!step || step.id !== id) return; // a dialog, or an address still changing
        const rows = readRecents(session);
        if (rows[0]?.model === model && rows[0].id === id) return;
        const next = [{ model, id, ref: step.ref }, ...rows.filter((row) => row.model !== model || row.id !== id)];
        try {
          window.localStorage.setItem(keyOf(session), JSON.stringify(next.slice(0, KEPT)));
        } catch {
          // private browsing: nothing is remembered
        }
      }),
    [session],
  );
}
