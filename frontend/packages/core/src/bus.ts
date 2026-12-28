// SPDX-License-Identifier: Apache-2.0
/**
 * Bus notifications pushed by the server over `/websocket` (ARCHITECTURE §8, PLAN P7.1).
 *
 * `bus.subscribe("user:7", handler)` follows a channel; the connection opens on the first
 * subscription, sends `{"subscribe": [...], "last": id}` whenever the channels change, and
 * reconnects with growing delays, asking for the messages it missed by the last id it saw.
 * A channel followed with `opening` (a record) also tells the others there that this page has
 * it open. `bus.say("online")` tells the server that the page is in use (`sys.presence`), again after
 * each reconnection and every minute. A connection the server refuses because the session has ended is
 * not tried again: `signedOut` says so.
 */

import { connection, PAGE, signedOut } from "./rpc";

export interface BusMessage {
  id: number;
  channel: string;
  type: string;
  payload: unknown;
}

export type BusHandler = (message: BusMessage) => void;

type Frame =
  | { event: "subscribed"; channels: string[]; last: number }
  | { event: "messages"; messages: BusMessage[] };

/** The address of the bus endpoint for the current page and database. */
export function busUrl(location: { protocol: string; host: string }, database: string | null): string {
  const scheme = location.protocol === "https:" ? "wss:" : "ws:";
  const query = database ? `?db=${encodeURIComponent(database)}` : "";
  return `${scheme}//${location.host}/websocket${query}`;
}

/** Presence is repeated this often: the server forgets a page it does not hear from. */
const REPEAT = 60_000;
/** How many delivered ids are remembered. */
const SEEN = 1_000;

export class Bus {
  private socket: WebSocket | null = null;
  private handlers = new Map<string, Set<BusHandler>>();
  /** The last message id seen (`null`: none yet, so the server starts from now). */
  private last: number | null = null;
  /** Of each channel the server confirmed, the id it is followed from. */
  private from = new Map<string, number>();
  /** The ids delivered lately: the server may send one twice, or after a higher one. */
  private seen = new Set<number>();
  private retries = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private closed = false;
  private waiting = new Map<() => void, string>();
  private returned = new Set<() => void>();
  /** Records to tell the others of with the next message, and those told but not confirmed. */
  private opening = new Set<string>();
  private told = new Set<string>();
  /** The connection was lost since the server last answered. */
  private lost = false;
  /** This connection was made after the session was said to have ended. */
  private anew = false;
  private presence: { presence: "online" | "away"; looking: boolean } | null = null;
  private beat: ReturnType<typeof setInterval> | null = null;
  private held = 0;

  constructor(private readonly makeSocket: (url: string) => WebSocket = (url) => new WebSocket(url)) {}

  /** Follow `channel`; returns a function that stops following it. With `opening`, the others
   * who follow it hear (`record/presence`) that this page has the record open, once it follows
   * it itself, so that it misses none of their answers. */
  subscribe(channel: string, handler: BusHandler, opening = false): () => void {
    let set = this.handlers.get(channel);
    const added = !set;
    if (!set) {
      set = new Set();
      this.handlers.set(channel, set);
    }
    set.add(handler);
    if (opening) this.opening.add(channel);
    this.closed = false;
    if (!this.socket) this.connect();
    else if (added || opening) this.sendChannels();
    return () => {
      const current = this.handlers.get(channel);
      if (!current) return;
      current.delete(handler);
      if (!current.size) {
        this.handlers.delete(channel);
        this.from.delete(channel);
        this.opening.delete(channel);
        this.told.delete(channel);
        if (!this.handlers.size && !this.held) this.close();
        else this.sendChannels();
      }
    };
  }

  /** Run `action` once the server confirms that `channel` is followed; returns a function that
   * gives it up. */
  whenFollowing(channel: string, action: () => void): () => void {
    this.waiting.set(action, channel);
    return () => void this.waiting.delete(action);
  }

  /** Follow or leave several channels with one message to the server. */
  batch(change: () => void): void {
    this.held += 1;
    try {
      change();
    } finally {
      this.held -= 1;
      if (!this.held && !this.handlers.size) this.close();
      else if (!this.held) this.sendChannels();
    }
  }

  /** Call `handler` each time the connection is back after it was lost: what changed in
   * between may be older than the messages the server keeps. */
  onReturn(handler: () => void): () => void {
    this.returned.add(handler);
    return () => void this.returned.delete(handler);
  }

  /** Tell the server whether the user is here (`null`: say nothing any more), and whether they are
   * looking at this page: who is not is told of news on their devices at once. */
  say(presence: "online" | "away" | null, looking = presence === "online"): void {
    this.presence = presence && { presence, looking };
    if (this.beat) clearInterval(this.beat);
    this.beat = presence ? setInterval(() => this.sendPresence(), REPEAT) : null;
    this.sendPresence();
  }

  /** Close the connection (subscribing again reopens it). */
  close(): void {
    this.closed = true;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    const socket = this.socket;
    this.socket = null;
    socket?.close();
  }

  /** Deliver one frame from the server (exposed for tests). */
  receive(frame: Frame): void {
    if (frame.event === "subscribed") {
      this.last = Math.max(this.last ?? 0, frame.last);
      // a channel followed before goes on where it was: what it missed comes after this frame
      this.from = new Map(frame.channels.map((channel) => [channel, this.from.get(channel) ?? frame.last]));
      this.retries = 0;
      // one from before still answers for a while, which says nothing about the session
      if (this.anew) signedOut.set(false);
      this.anew = false;
      for (const channel of frame.channels) this.told.delete(channel);
      for (const [action, channel] of [...this.waiting]) {
        if (!frame.channels.includes(channel)) continue;
        this.waiting.delete(action);
        action();
      }
      if (this.lost) {
        this.lost = false;
        for (const handler of [...this.returned]) handler();
      }
      return;
    }
    for (const message of frame.messages) {
      if (this.seen.has(message.id) || message.id <= (this.from.get(message.channel) ?? Infinity)) continue;
      this.seen.add(message.id);
      this.last = Math.max(this.last ?? 0, message.id);
      for (const handler of this.handlers.get(message.channel) ?? []) {
        try {
          handler(message);
        } catch (error) {
          console.error("bus handler failed", error);
        }
      }
    }
    if (this.seen.size > 2 * SEEN) this.seen = new Set([...this.seen].slice(-SEEN));
  }

  private connect(): void {
    if (typeof window === "undefined") return;
    const socket = this.makeSocket(busUrl(window.location, connection.database));
    this.socket = socket;
    this.anew = signedOut.get();
    socket.onopen = () => {
      this.sendChannels();
      this.sendPresence();
    };
    socket.onmessage = (event) => {
      try {
        this.receive(JSON.parse(String(event.data)) as Frame);
      } catch (error) {
        console.error("bad bus frame", error);
      }
    };
    socket.onclose = (event) => {
      if (this.socket !== socket) return;
      this.socket = null;
      this.lost = true;
      for (const channel of this.told) this.opening.add(channel); // perhaps never heard: again
      this.told.clear();
      if (event.code === 4401 && !this.closed) signedOut.set(true);
      // 4401/4403: not (or no longer) allowed; reconnecting would fail the same way
      if (this.closed || event.code === 4401 || event.code === 4403) return;
      const delay = Math.min(30_000, 500 * 2 ** this.retries++);
      this.timer = setTimeout(() => {
        this.timer = null;
        if (!this.closed && this.handlers.size) this.connect();
      }, delay);
    };
  }

  private sendChannels(): void {
    const socket = this.socket;
    if (this.held || !socket || socket.readyState !== 1) return;
    const opened = this.opening.size ? { open: [...this.opening], client: PAGE } : {};
    socket.send(JSON.stringify({ subscribe: [...this.handlers.keys()], last: this.last, ...opened }));
    for (const channel of this.opening) this.told.add(channel);
    this.opening.clear();
  }

  private sendPresence(): void {
    if (this.presence && this.socket?.readyState === 1) this.socket.send(JSON.stringify(this.presence));
  }
}

/** The bus of the web client. */
export const bus = new Bus();
