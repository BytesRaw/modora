// SPDX-License-Identifier: Apache-2.0
/** What the chat knows (ARCHITECTURE §9.9): the user's rooms and the messages read, kept in
 * the query cache and changed by the bus; who is online; who is typing; and the state of the
 * panel beside other screens. */

import { locale, t } from "@modora/i18n";
import { call } from "@modora/core";
import type { QueryClient } from "@tanstack/react-query";
import { useQuery } from "@tanstack/react-query";
import { useSyncExternalStore } from "react";
import { sidePanel, takeSide } from "../side";
import type { Call, CallLine } from "./call/types";

export interface Person {
  id: number;
  name: string;
}

export interface Room {
  id: number;
  kind: "open" | "private" | "direct";
  name: string;
  description: string;
  role: "owner" | "member";
  notify: "all" | "mentions" | "none";
  muted: boolean;
  pinned: boolean;
  last_read_id: number;
  /** 100: a hundred or more. */
  unread: number;
  mentions: number;
  last: { id: number; date: string; author_id: number | null; author: string | null; text: string } | null;
  /** Direct chats: everybody in it. */
  people: Person[];
  /** Made by this user. */
  mine: boolean;
  /** The call that goes on in it. */
  call: Call | null;
}

export interface RecordRef {
  model: string;
  id: number;
}

export interface Message {
  id: number;
  room_id: number;
  /** `bot`: the assistant. */
  author: (Person & { bot?: boolean }) | null;
  date: string;
  /** Made (or sanitized) by the server. */
  body: string;
  /** As it was typed; null: it was not typed. */
  text: string | null;
  mentions: number[];
  everyone: boolean;
  reply: { id: number; author: string | null; text: string | null } | null;
  files: { id: number; name: string; mimetype: string; size: number }[];
  records: RecordRef[];
  reactions: { emoji: string; users: Person[] }[];
  edited: boolean;
  deleted: boolean;
  pinned: boolean;
  /** The line of a call that ended. */
  call?: CallLine | null;
}

export interface History {
  messages: Message[];
  older: boolean;
  newer: boolean;
}

/** A message found, with the name of its room. */
export type Found = Message & { room: string };

export const ROOMS = ["discuss", "rooms"];
export const historyKey = (room: number) => ["discuss", "history", room];
export const membersKey = (room: number) => ["discuss", "members", room];
export const pinnedKey = (room: number) => ["discuss", "pinned", room];
export const PAGE = 50;

export function useRooms(enabled = true) {
  return useQuery({
    queryKey: ROOMS,
    enabled,
    staleTime: Number.POSITIVE_INFINITY,
    queryFn: () => call<Room[]>("discuss.room", "overview", { together: true }),
  });
}

/** What of a room counts in the total: its messages, or only the mentions where the user
 * asked for no more. */
export function counted(room: Room): number {
  return room.muted || room.notify !== "all" ? room.mentions : Math.max(room.unread, room.mentions);
}

// ------------------------------------------------------------------ changes to the cache
export function patchRoom(client: QueryClient, id: number, change: (room: Room) => Partial<Room>): void {
  client.setQueryData<Room[]>(ROOMS, (rooms) => rooms?.map((room) => (room.id === id ? { ...room, ...change(room) } : room)));
}

/** `history` with `messages` in it, by id. */
export function merge(history: History, messages: Message[], ends: Partial<Pick<History, "older" | "newer">> = {}): History {
  const byId = new Map(history.messages.map((message) => [message.id, message]));
  for (const message of messages) byId.set(message.id, message);
  return { ...history, ...ends, messages: [...byId.values()].sort((a, b) => a.id - b.id) };
}

/** A new message: at the end of its room, when the end is what was read. */
export function addMessage(client: QueryClient, message: Message): void {
  client.setQueryData<History>(historyKey(message.room_id), (history) => (history && !history.newer ? merge(history, [message]) : history));
}

/** A message as it is now: edited, reacted to, pinned, deleted. */
export function changeMessage(client: QueryClient, message: Message): void {
  client.setQueryData<History>(historyKey(message.room_id), (history) =>
    history?.messages.some((known) => known.id === message.id) ? merge(history, [message]) : history,
  );
}

// ------------------------------------------------------------------ small stores
function store<T>(initial: T) {
  let value = initial;
  const listeners = new Set<() => void>();
  return {
    get: () => value,
    set: (next: T) => {
      value = next;
      for (const listener of listeners) listener();
    },
    use: (): T =>
      useSyncExternalStore(
        (listener) => {
          listeners.add(listener);
          return () => listeners.delete(listener);
        },
        () => value,
      ),
  };
}

/** Who is online or away, by user id. */
export const presence = store<Record<string, "online" | "away" | "offline">>({});

export function usePresenceOf(id: number | null | undefined): "online" | "away" | null {
  const state = presence.use()[String(id)];
  return state === "online" || state === "away" ? state : null;
}

interface Typist extends Person {
  until: number;
}

/** Who is typing, by room. */
export const typists = store<Record<number, Typist[]>>({});
const TYPING_FOR = 6_000;

export function setTyping(room: number, person: Person, typing: boolean, during = TYPING_FOR): void {
  const before = typists.get()[room] ?? [];
  if (!typing && !before.length) return;
  const others = before.filter((other) => other.id !== person.id && other.until > Date.now());
  typists.set({ ...typists.get(), [room]: typing ? [...others, { ...person, until: Date.now() + during }] : others });
  if (typing) setTimeout(() => forgetTypists(room), during + 50);
}

function forgetTypists(room: number): void {
  const left = (typists.get()[room] ?? []).filter((other) => other.until > Date.now());
  if (left.length !== typists.get()[room]?.length) typists.set({ ...typists.get(), [room]: left });
}

// the rooms on screen: what is said there needs no banner
const shown = new Map<number, number>();

export function showing(room: number): () => void {
  shown.set(room, (shown.get(room) ?? 0) + 1);
  return () => void shown.set(room, (shown.get(room) ?? 1) - 1);
}

export function isShown(room: number): boolean {
  return Boolean(shown.get(room)) && !document.hidden && document.hasFocus();
}

// ------------------------------------------------------------------ the panel
export interface PanelState {
  open: boolean;
  room: number | null;
  /** Talk about this record: what was said about it, and where to say more. */
  record: (RecordRef & { label: string }) | null;
}

const OPEN_KEY = "modora.discuss.panel";

function remembered(): PanelState {
  try {
    const saved = window.sessionStorage.getItem(OPEN_KEY);
    if (saved) return { open: true, room: Number(saved) || null, record: null };
  } catch {
    // private browsing
  }
  return { open: false, room: null, record: null };
}

const panelStore = store<PanelState>(remembered());
export const usePanel = panelStore.use;
export const panel = panelStore.get;

export function setPanel(next: Partial<PanelState>): void {
  const state = { ...panelStore.get(), ...next };
  if (next.open) takeSide("discuss");
  panelStore.set(state);
  try {
    if (state.open) window.sessionStorage.setItem(OPEN_KEY, String(state.room ?? 0));
    else window.sessionStorage.removeItem(OPEN_KEY);
  } catch {
    // private browsing: the panel does not stay open across reloads
  }
}

sidePanel("discuss", () => panelStore.get().open && setPanel({ open: false }));

// ------------------------------------------------------------------ drafts
const draftKey = (room: number) => `modora.discuss.draft.${room}`; // not shown

export function readDraft(room: number): string {
  try {
    return window.localStorage.getItem(draftKey(room)) ?? "";
  } catch {
    return "";
  }
}

export function writeDraft(room: number, text: string): void {
  try {
    if (text.trim()) window.localStorage.setItem(draftKey(room), text);
    else window.localStorage.removeItem(draftKey(room));
  } catch {
    // full or not allowed: the draft lives as long as the page
  }
}

// ------------------------------------------------------------------ dates
export function moment(date: string): Date {
  return new Date(`${date.replace(" ", "T")}Z`);
}

export function clock(date: string): string {
  return moment(date).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
}

/** "Today", "Yesterday", the weekday within a week, else the date. */
export function dayName(date: string, now = new Date()): string {
  const day = moment(date);
  const start = (of: Date) => new Date(of.getFullYear(), of.getMonth(), of.getDate()).getTime();
  const days = Math.round((start(now) - start(day)) / 86_400_000);
  if (days === 0) return t("Today");
  if (days === 1) return t("Yesterday");
  if (days > 1 && days < 7) return day.toLocaleDateString(locale(), { weekday: "long" });
  return day.toLocaleDateString(locale(), { day: "numeric", month: "long", year: day.getFullYear() === now.getFullYear() ? undefined : "numeric" });
}

/** The time of today, else the day: for lists. */
export function shortDate(date: string | null): string {
  if (!date) return "";
  const name = dayName(date);
  if (name === t("Today")) return clock(date);
  return name === t("Yesterday") ? name : moment(date).toLocaleDateString(locale(), { day: "numeric", month: "short" });
}

export const errorText = (error: unknown) => (error instanceof Error ? error.message : String(error));
