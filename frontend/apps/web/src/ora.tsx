// SPDX-License-Identifier: Apache-2.0
/**
 * Ora, the assistant, in a side panel on every screen (PLAN P12.6).
 *
 * The top-bar button (or Ctrl/⌘+J) opens it. A question goes with what the user has on screen
 * (`screen`: the action, the open record or the selected rows). The answer streams over the
 * bus (`ai.chat/delta`, `message`, `action`, `done`, `open` on `user:<uid>`); changes Ora
 * proposes show as cards to approve or decline, and once applied the views showing those
 * models reload.
 */

import { t } from "@modora/i18n";
import { call, type Screen, screen, useSession } from "@modora/core";
import { Orb } from "@modora/ui";
import { useQuery } from "@tanstack/react-query";
import { lazy, Suspense, useEffect, useSyncExternalStore } from "react";
import { sidePanel, takeSide } from "./side";

export interface PanelInfo {
  name: string;
  available: boolean;
  chats: { id: number; name: string; last_date: string | null }[];
}

export interface Proposed {
  id: number;
  summary: string;
  state: "pending" | "approved" | "declined" | "done" | "failed";
  tool: string;
  /** Pictures the change sets, shown instead of their bytes. */
  images?: { label: string; src: string }[];
}

export interface ChatMessage {
  id: number;
  role: "user" | "assistant";
  content: string;
  actions: Proposed[];
}

export interface ChatData {
  id: number;
  name: string;
  messages: ChatMessage[];
  state: "running" | "waiting" | "done" | "error" | "limit" | "cancelled" | null;
  error: string | null;
}

// ------------------------------------------------------------------ panel state
/** Open or not, and the chat shown: kept across screens (each route renders its own shell). */
interface PanelState {
  open: boolean;
  chatId: number | null;
  /** The panel has been drawn since it opened: it grows out of the orb only the first time. */
  shown?: boolean;
  /** A question from elsewhere (the palette), asked in a new chat once the panel is there. */
  ask?: string;
}

const OPEN_KEY = "modora.ora.open";
export let state: PanelState = { open: readOpen(), chatId: null };
const listeners = new Set<() => void>();

function readOpen(): boolean {
  try {
    return window.sessionStorage.getItem(OPEN_KEY) === "1";
  } catch {
    return false;
  }
}

export function setState(next: Partial<PanelState>) {
  if (next.open) takeSide("ora");
  state = { ...state, ...next };
  if (next.open === false) state.shown = false;
  try {
    window.sessionStorage.setItem(OPEN_KEY, state.open ? "1" : "0");
  } catch {
    // private browsing: the panel just does not stay open across reloads
  }
  for (const listener of listeners) listener();
}

sidePanel("ora", () => state.open && setState({ open: false }));

function usePanel(): PanelState {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => state,
  );
}

// whether Ora is working: the top bar's orb turns faster meanwhile
let busyNow = false;
const busyListeners = new Set<() => void>();

export function setBusy(busy: boolean) {
  if (busy === busyNow) return;
  busyNow = busy;
  for (const listener of busyListeners) listener();
}

function useBusy(): boolean {
  return useSyncExternalStore(
    (listener) => {
      busyListeners.add(listener);
      return () => busyListeners.delete(listener);
    },
    () => busyNow,
  );
}

export function useScreen(): Screen {
  return useSyncExternalStore(screen.subscribe, screen.get);
}

export const PANEL_KEY = ["ora", "panel"];
export const chatKey = (id: number | null) => ["ora", "chat", id];

function usePanelInfo(enabled: boolean) {
  return useQuery({
    queryKey: PANEL_KEY,
    enabled,
    staleTime: 60_000,
    queryFn: () => call<PanelInfo>("ai.chat", "panel"),
  });
}

// ------------------------------------------------------------------ top-bar button
/** The top-bar button (and the Ctrl/⌘+J shortcut) that opens the panel. */
export function OraButton() {
  const session = useSession();
  const installed = session.modules.includes("ai");
  const info = usePanelInfo(installed);
  const panel = usePanel();
  const available = installed && Boolean(info.data?.available);
  const busy = useBusy();
  useEffect(() => {
    if (!available) return;
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === "j") {
        event.preventDefault();
        setState({ open: !state.open });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [available]);
  if (!available) return null;
  const name = info.data?.name ?? t("Ora");
  return (
    <button
      type="button"
      className="md-icon-button md-ora-button"
      aria-label={t("Ask {name}", { name })}
      aria-pressed={panel.open}
      aria-keyshortcuts="Control+J Meta+J"
      title={t("Ask {name} (Ctrl+J)", { name })}
      onClick={() => setState({ open: !panel.open })}
    >
      <Orb size={26} busy={busy} />
    </button>
  );
}

// ------------------------------------------------------------------ the panel
/** Whether the panel is open: the shell makes room for it on wide screens. */
export function useOraOpen(): boolean {
  const session = useSession();
  const panel = usePanel();
  const installed = session.modules.includes("ai");
  const info = usePanelInfo(installed);
  return installed && panel.open && Boolean(info.data?.available);
}

/** The assistant's name when the user can ask it, else null. */
export function useOra(): string | null {
  const installed = useSession().modules.includes("ai");
  const info = usePanelInfo(installed);
  return installed && info.data?.available ? (info.data.name ?? t("Ora")) : null;
}

/** The side panel; renders nothing while closed. */
export function OraPanel() {
  const session = useSession();
  const panel = usePanel();
  const installed = session.modules.includes("ai");
  const info = usePanelInfo(installed);
  if (!installed || !panel.open || !info.data?.available) return null;
  return (
    <Suspense fallback={null}>
      <Panel info={info.data} chatId={panel.chatId} ask={panel.ask} />
    </Suspense>
  );
}

/** The panel's body loads when Ora first opens: it is not part of the first page. */
const Panel = lazy(() => import("./ora-panel"));

