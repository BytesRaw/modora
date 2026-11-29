// SPDX-License-Identifier: Apache-2.0
/**
 * Bus notifications pushed by the server over `/websocket` (ARCHITECTURE §8, PLAN P7.1).
 *
 * `bus.subscribe("user:7", handler)` follows a channel; the connection opens on the first
 * subscription, sends `{"subscribe": [...], "last": id}` whenever the channels change, and
 * reconnects with growing delays, asking for the messages it missed by the last id it saw.
 */

import { connection } from "./rpc";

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

export class Bus {
  private socket: WebSocket | null = null;
  private handlers = new Map<string, Set<BusHandler>>();
  /** The last message id seen (`null`: none yet, so the server starts from now). */
  private last: number | null = null;
  private retries = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private closed = false;

  constructor(private readonly makeSocket: (url: string) => WebSocket = (url) => new WebSocket(url)) {}

  /** Follow `channel`; returns a function that stops following it. */
  subscribe(channel: string, handler: BusHandler): () => void {
    let set = this.handlers.get(channel);
    const added = !set;
    if (!set) {
      set = new Set();
      this.handlers.set(channel, set);
    }
    set.add(handler);
    this.closed = false;
    if (!this.socket) this.connect();
    else if (added) this.sendChannels();
    return () => {
      const current = this.handlers.get(channel);
      if (!current) return;
      current.delete(handler);
      if (!current.size) {
        this.handlers.delete(channel);
        if (!this.handlers.size) this.close();
        else this.sendChannels();
      }
    };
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
      this.retries = 0;
      return;
    }
    for (const message of frame.messages) {
      if (this.last !== null && message.id <= this.last) continue;
      this.last = message.id;
      for (const handler of this.handlers.get(message.channel) ?? []) {
        try {
          handler(message);
        } catch (error) {
          console.error("bus handler failed", error);
        }
      }
    }
  }

  private connect(): void {
    if (typeof window === "undefined") return;
    const socket = this.makeSocket(busUrl(window.location, connection.database));
    this.socket = socket;
    socket.onopen = () => this.sendChannels();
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
    if (!socket || socket.readyState !== 1) return;
    socket.send(JSON.stringify({ subscribe: [...this.handlers.keys()], last: this.last }));
  }
}

/** The bus of the web client. */
export const bus = new Bus();
