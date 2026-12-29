// SPDX-License-Identifier: Apache-2.0
/** The part of the chat that is always there: it follows the user's rooms on the bus, counts
 * what is unread, shows banners and browser notifications, tells the server that the user is
 * here, and draws the button and the panel. The conversations load when one opens. */

import { t } from "@modora/i18n";
import { bus, type BusMessage, call, isQuiet, type SessionInfo, useSession } from "@modora/core";
import { Avatar, ChatIcon, CountBadge, type BannerOptions, useBanner } from "@modora/ui";
import { type QueryClient, useQueryClient } from "@tanstack/react-query";
import { lazy, Suspense, useEffect, useMemo, useRef } from "react";
import { pushIsOn } from "../push";
import { appWorker } from "../pwa";
import { askFirst } from "./call/ask";
import { canCall } from "./call/devices";
import { heard, inCall } from "./call/engine";
import { CallLive } from "./call/live";
import { type Call, isLive } from "./call/types";
import {
  addMessage, changeMessage, counted, historyKey, isShown, membersKey, type Message, patchRoom, pinnedKey, presence, ROOMS, type Room, setPanel, setTyping,
  usePanel, useRooms,
} from "./store";

const Panel = lazy(() => import("./panel"));
const channelOf = (room: number) => `discuss.room:${room}`;

export function useDiscuss(): boolean {
  return useSession().modules.includes("discuss");
}

function plain(message: Message): string {
  const text = new DOMParser().parseFromString(message.body, "text/html").body.textContent?.trim() ?? "";
  return text || (message.files.length ? message.files.map((file) => file.name).join(", ") : "sent something");
}

function notifyBrowser(title: string, body: string, room: number, message: number, open: () => void) {
  if (typeof Notification === "undefined" || Notification.permission !== "granted") return;
  const tag = `discuss-${message}`;
  try {
    // one for all the pages of the user: they use the same tag
    const shown = new Notification(title, { body, tag, icon: document.querySelector<HTMLLinkElement>("link[rel=icon]")?.href });
    shown.onclick = () => {
      window.focus();
      open();
      shown.close();
    };
  } catch {
    // phones only take them from the service worker
    const data = { url: `/web/discuss/${room}?message=${message}` };
    void appWorker().then((worker) => worker?.showNotification(title, { body, tag, data }));
  }
}

interface Context {
  client: QueryClient;
  session: SessionInfo;
  show: (banner: BannerOptions) => unknown;
  open: (room: number, message?: number) => void;
}

function received(message: BusMessage, { client, session, show, open }: Context) {
  const reload = () => client.invalidateQueries({ queryKey: ROOMS });
  switch (message.type) {
    case "discuss.message/new": {
      const said = message.payload as Message;
      const mine = said.author?.id === session.uid;
      const room = client.getQueryData<Room[]>(ROOMS)?.find((known) => known.id === said.room_id);
      if (!room || (room.last && room.last.id >= said.id)) return;
      const mentioned = !mine && (said.mentions.includes(session.uid) || (said.everyone && !room.muted));
      addMessage(client, said);
      if (said.author) setTyping(said.room_id, said.author, false);
      patchRoom(client, said.room_id, (now) => ({
        last: { id: said.id, date: said.date, author_id: said.author?.id ?? null, author: said.author?.name ?? null, text: said.text ?? plain(said) },
        ...(mine
          ? { unread: 0, last_read_id: said.id }
          : { unread: Math.min(100, now.unread + 1), mentions: now.mentions + (mentioned ? 1 : 0) }),
      }));
      // a list being fetched may be from before this message, and would replace what was counted
      if (client.isFetching({ queryKey: ROOMS })) void reload();
      if (mine || said.call || isShown(said.room_id) || isQuiet(session)) return; // a missed call is in the inbox
      if (!mentioned && (room.muted || room.notify !== "all")) return;
      const author = said.author?.name ?? t("Someone");
      const title = room.kind === "direct" && room.people.length < 3 ? author : `${author} · ${room.name}`;
      const go = () => open(said.room_id, said.id);
      // the server tells this device of mentions and direct messages itself (./push)
      if (!isLooking() && !(pushIsOn() && (mentioned || room.kind === "direct"))) notifyBrowser(title, plain(said), said.room_id, said.id, go);
      // a mention is in the inbox too, which shows its own banner
      if (!document.hidden && !mentioned) {
        show({ title, body: plain(said), leading: <Avatar name={author} size={36} />, actions: [{ label: t("Open"), onClick: go }] });
      }
      return;
    }
    case "discuss.message/changed": {
      const changed = message.payload as Message;
      changeMessage(client, changed);
      client.invalidateQueries({ queryKey: pinnedKey(changed.room_id) });
      if (changed.deleted || client.getQueryData<Room[]>(ROOMS)?.some((room) => room.last?.id === changed.id)) reload();
      return;
    }
    case "discuss.room/typing": {
      const who = message.payload as { id: number; uid: number; name: string; for?: number };
      if (who.uid !== session.uid) setTyping(who.id, { id: who.uid, name: who.name }, true, who.for ? who.for * 1_000 : undefined);
      return;
    }
    case "discuss.call/changed": {
      const now = message.payload as Call;
      const room = client.getQueryData<Room[]>(ROOMS)?.find((known) => known.id === now.room_id);
      const before = room?.call;
      if (before && before.id > now.id) return;
      if (!before || before.id !== now.id || before.version <= now.version) patchRoom(client, now.room_id, () => ({ call: isLive(now) ? now : null }));
      heard(now);
      // one that rings has a card of its own (./call/live); this one waits for who likes to join
      const first = now.waits && now.version === 1 && now.by?.id !== session.uid;
      if (!first || !room || isShown(room.id) || isQuiet(session) || room.muted || room.notify === "none" || document.hidden || inCall()) return;
      const who = now.by?.name ?? t("Someone");
      show({
        title: t("{who} started a call", { who }),
        body: room.name,
        leading: <Avatar name={who} size={36} />,
        actions: canCall() ? [{ label: t("Join"), onClick: () => askFirst({ room, verb: "Join", video: now.video, ring: false }) }] : [{ label: t("Open"), onClick: () => open(room.id) }],
      });
      return;
    }
    case "discuss.room/members":
      client.invalidateQueries({ queryKey: membersKey((message.payload as { id: number }).id) });
      return;
    case "discuss.room/changed":
    case "discuss.room/closed":
      reload();
      return;
  }
}

/** Whether the user has this page in front of them: on a computer it may be beside or behind the
 * window they work in, and nobody sees a banner there. */
const isLooking = () => !document.hidden && document.hasFocus();

/** Is the user here? Away when the page is hidden, or untouched for five minutes. */
function usePresenceSaid(enabled: boolean) {
  useEffect(() => {
    if (!enabled) return;
    let touched = Date.now();
    let said: "online" | "away" | null = null;
    let looked = false;
    const say = () => {
      const state = document.hidden || Date.now() - touched > 5 * 60_000 ? "away" : "online";
      const looking = state === "online" && isLooking();
      if (state !== said || looking !== looked) bus.say((said = state), (looked = looking));
    };
    // once the focus has settled: it may only have moved into a frame of this page
    const left = () => void setTimeout(say);
    const touch = () => {
      touched = Date.now();
      if (said !== "online" || !looked) say();
    };
    const events = ["pointermove", "keydown", "focus"] as const;
    for (const event of events) window.addEventListener(event, touch, { passive: true });
    window.addEventListener("blur", left);
    document.addEventListener("visibilitychange", say);
    const timer = setInterval(say, 30_000);
    say();
    return () => {
      for (const event of events) window.removeEventListener(event, touch);
      window.removeEventListener("blur", left);
      document.removeEventListener("visibilitychange", say);
      clearInterval(timer);
      bus.say(null);
    };
  }, [enabled]);
}

/** Follows everything while the client is open; draws only calls. `onOpen` shows a room. */
export function DiscussLive({ onOpen }: { onOpen: (room: number, message?: number) => void }) {
  return useDiscuss() ? <Live onOpen={onOpen} /> : null;
}

function Live({ onOpen }: { onOpen: (room: number, message?: number) => void }) {
  const session = useSession();
  const client = useQueryClient();
  const banner = useBanner();
  const rooms = useRooms();
  const context = useRef<Context>(null as unknown as Context);
  context.current = { client, session, show: banner.show, open: onOpen };
  usePresenceSaid(true);

  // the channels of the rooms, changed one by one but said to the server together
  const following = useRef(new Map<number, () => void>());
  const catchUp = useRef<(() => void) | null>(null);
  const ids = useMemo(() => (rooms.data ?? []).map((room) => room.id), [rooms.data]);
  useEffect(() => {
    const now = following.current;
    const wanted = new Set(ids);
    if ([...wanted].every((id) => now.has(id)) && now.size === wanted.size) return;
    bus.batch(() => {
      for (const [id, stop] of now) {
        if (wanted.has(id)) continue;
        stop();
        now.delete(id);
      }
      for (const id of wanted) {
        if (!now.has(id)) now.set(id, bus.subscribe(channelOf(id), (message) => received(message, context.current)));
      }
    });
    // what was said between the list and the first message of the bus
    const first = ids[0];
    if (first === undefined) return;
    catchUp.current?.(); // kept when the list changes meanwhile: only another start replaces it
    catchUp.current = bus.whenFollowing(channelOf(first), () => void client.invalidateQueries({ queryKey: ROOMS }));
  }, [ids, client]);
  useEffect(
    () => () => {
      catchUp.current?.();
      bus.batch(() => {
        for (const stop of following.current.values()) stop();
        following.current.clear();
      });
    },
    [],
  );

  useEffect(
    () =>
      bus.subscribe(`user:${session.uid}`, (message) => {
        const payload = (message.payload ?? {}) as { room_id: number; last_read_id?: number };
        if (message.type === "discuss.room/joined" || message.type === "discuss.room/left") {
          client.invalidateQueries({ queryKey: ROOMS });
          if (message.type === "discuss.room/left") client.removeQueries({ queryKey: historyKey(payload.room_id) });
        } else if (message.type === "discuss.room/read") {
          patchRoom(client, payload.room_id, (room) => {
            const read = payload.last_read_id ?? 0;
            const all = !room.last || read >= room.last.id;
            return { last_read_id: Math.max(room.last_read_id, read), mentions: 0, ...(all ? { unread: 0 } : {}) };
          });
        } else if (message.type === "discuss.room/choices") {
          const { room_id, ...choices } = payload;
          patchRoom(client, room_id, () => choices);
        }
      }),
    [client, session.uid],
  );

  useEffect(() => {
    const load = () => call<Record<string, "online" | "away">>("sys.presence", "who", { together: true }).then(presence.set, () => undefined);
    void load();
    const stop = bus.subscribe("presence", (message) => presence.set({ ...presence.get(), ...(message.payload as object) }));
    const back = bus.onReturn(() => {
      void load();
      client.invalidateQueries({ queryKey: ["discuss"] });
    });
    return () => {
      stop();
      back();
    };
  }, [client]);

  // the tab says how much is unread
  const total = (rooms.data ?? []).reduce((sum, room) => sum + counted(room), 0);
  useEffect(() => {
    const title = document.title.replace(/^\(\d+\+?\) /, "");
    document.title = total ? `(${total > 99 ? "99+" : total}) ${title}` : title;
  }, [total]);
  return <CallLive onOpen={onOpen} />;
}

/** How many messages are unread, `null` without the chat (or before it is known). */
export function useChatCount(): number | null {
  const installed = useDiscuss();
  const rooms = useRooms(installed);
  return installed && rooms.data ? rooms.data.reduce((sum, room) => sum + counted(room), 0) : null;
}

export const openChat = () => setPanel({ open: true, record: null });
export const closeChat = () => setPanel({ open: false, record: null });

/** The top bar's button: the unread total, and the panel. */
export function DiscussButton({ here = false }: { here?: boolean }) {
  const total = useChatCount();
  const panel = usePanel();
  if (total === null) return null;
  const label = total ? t("Chat, {total} unread", { total: total > 99 ? t("more than 99") : total }) : t("Chat");
  return (
    <button
      type="button"
      className="md-icon-button md-inbox-button"
      aria-label={label}
      title={t("Chat")}
      aria-pressed={here ? undefined : panel.open}
      disabled={here}
      onClick={() => setPanel({ open: !panel.open, record: null })}
    >
      <ChatIcon />
      <CountBadge count={total} className="md-inbox-badge" />
    </button>
  );
}

/** Whether the panel takes room at the side. */
export function useDiscussOpen(): boolean {
  const installed = useDiscuss();
  return usePanel().open && installed;
}

export function DiscussPanel() {
  if (!useDiscussOpen()) return null;
  return (
    <Suspense fallback={null}>
      <Panel />
    </Suspense>
  );
}
