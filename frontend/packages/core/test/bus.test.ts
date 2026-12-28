// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it, vi } from "vitest";
import { Bus, type BusMessage, busUrl } from "../src/bus";
import { PAGE, signedOut } from "../src/rpc";

class FakeSocket {
  static last: FakeSocket | null = null;
  readyState = 0;
  sent: unknown[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;
  constructor(readonly url: string) {
    FakeSocket.last = this;
  }
  send(data: string) {
    this.sent.push(JSON.parse(data));
  }
  close() {
    this.onclose?.({ code: 1000 });
  }
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
}

const message = (id: number, channel: string): BusMessage => ({ id, channel, type: "t", payload: id });

describe("bus", () => {
  it("builds the endpoint address", () => {
    expect(busUrl({ protocol: "https:", host: "x.test" }, "acme")).toBe("wss://x.test/websocket?db=acme");
    expect(busUrl({ protocol: "http:", host: "localhost:8069" }, null)).toBe("ws://localhost:8069/websocket");
  });

  it("subscribes, dispatches by channel, skips seen ids and resubscribes from the last id", () => {
    const bus = new Bus((url) => new FakeSocket(url) as unknown as WebSocket);
    const mine = vi.fn();
    const other = vi.fn();
    const stop = bus.subscribe("user:7", mine);
    const socket = FakeSocket.last as FakeSocket;
    socket.open();
    expect(socket.sent).toEqual([{ subscribe: ["user:7"], last: null }]);
    bus.subscribe("broadcast", other);
    expect(socket.sent.at(-1)).toEqual({ subscribe: ["user:7", "broadcast"], last: null });
    bus.receive({ event: "subscribed", channels: ["user:7", "broadcast"], last: 10 });
    bus.receive({ event: "messages", messages: [message(9, "user:7"), message(11, "user:7"), message(12, "broadcast")] });
    expect(mine).toHaveBeenCalledTimes(1);
    expect(mine.mock.calls[0][0].id).toBe(11);
    expect(other).toHaveBeenCalledTimes(1);
    stop();
    expect(socket.sent.at(-1)).toEqual({ subscribe: ["broadcast"], last: 12 });
  });

  it("delivers what it missed while reconnecting, and late messages, once", () => {
    const bus = new Bus((url) => new FakeSocket(url) as unknown as WebSocket);
    const mine = vi.fn();
    bus.subscribe("user:7", mine);
    (FakeSocket.last as FakeSocket).open();
    bus.receive({ event: "subscribed", channels: ["user:7"], last: 10 });
    // connected again, and following one more channel: 11 and 12 were missed
    const record = vi.fn();
    bus.subscribe("record:x:1", record);
    bus.receive({ event: "subscribed", channels: ["user:7", "record:x:1"], last: 12 });
    bus.receive({ event: "messages", messages: [message(11, "user:7"), message(12, "record:x:1")] });
    expect(mine.mock.calls.map(([m]) => m.id)).toEqual([11]);
    expect(record).not.toHaveBeenCalled(); // said before this page followed it
    // committed after one with a higher id; and a repeated one
    bus.receive({ event: "messages", messages: [message(14, "user:7")] });
    bus.receive({ event: "messages", messages: [message(13, "user:7"), message(14, "user:7")] });
    expect(mine.mock.calls.map(([m]) => m.id)).toEqual([11, 14, 13]);
  });

  it("acts on a channel once it is followed", () => {
    const bus = new Bus((url) => new FakeSocket(url) as unknown as WebSocket);
    bus.subscribe("user:1", () => {});
    const action = vi.fn();
    const cancelled = vi.fn();
    bus.whenFollowing("record:x:1", action);
    bus.whenFollowing("record:x:1", cancelled)();
    bus.receive({ event: "subscribed", channels: ["user:1"], last: 1 });
    expect(action).not.toHaveBeenCalled();
    bus.receive({ event: "subscribed", channels: ["user:1", "record:x:1"], last: 1 });
    bus.receive({ event: "subscribed", channels: ["user:1", "record:x:1"], last: 1 });
    expect(action).toHaveBeenCalledTimes(1);
    expect(cancelled).not.toHaveBeenCalled();
  });

  it("says which record the page opens, with the message that follows it", () => {
    vi.useFakeTimers();
    const bus = new Bus((url) => new FakeSocket(url) as unknown as WebSocket);
    bus.subscribe("user:1", () => {});
    let socket = FakeSocket.last as FakeSocket;
    socket.open();
    const said = () => socket.sent.at(-1) as { subscribe: string[]; open?: string[] };
    expect(said().open).toBeUndefined();
    const stop = bus.subscribe("record:x:1", () => {}, true);
    expect(said()).toMatchObject({ subscribe: ["user:1", "record:x:1"], open: ["record:x:1"], client: PAGE });
    bus.subscribe("other", () => {});
    expect(said().open).toBeUndefined(); // once
    // the connection breaks before the server has answered: said again on the next one
    socket.onclose?.({ code: 1006 });
    vi.advanceTimersByTime(1000);
    socket = FakeSocket.last as FakeSocket;
    socket.open();
    const again = (socket.sent as { subscribe?: string[]; open?: string[] }[]).find((frame) => frame.subscribe);
    expect(again?.open).toEqual(["record:x:1"]);
    bus.receive({ event: "subscribed", channels: ["user:1", "record:x:1", "other"], last: 1 });
    // left, and opened again: the others hear of it again
    stop();
    expect(said().subscribe).toEqual(["user:1", "other"]);
    bus.subscribe("record:x:1", () => {}, true);
    expect(said().open).toEqual(["record:x:1"]);
    vi.useRealTimers();
  });

  it("closes when nothing is followed any more", () => {
    const bus = new Bus((url) => new FakeSocket(url) as unknown as WebSocket);
    const stop = bus.subscribe("user:1", () => {});
    const socket = FakeSocket.last as FakeSocket;
    const close = vi.spyOn(socket, "close");
    stop();
    expect(close).toHaveBeenCalled();
  });

  it("sends several changes of channels together", () => {
    const bus = new Bus((url) => new FakeSocket(url) as unknown as WebSocket);
    const stop = bus.subscribe("a", () => {});
    const socket = FakeSocket.last as FakeSocket;
    socket.open();
    const before = socket.sent.length;
    bus.batch(() => {
      stop();
      for (const channel of ["b", "c", "d"]) bus.subscribe(channel, () => {});
    });
    expect(socket.sent.length).toBe(before + 1);
    expect(socket.sent.at(-1)).toEqual({ subscribe: ["b", "c", "d"], last: null });
  });

  it("says who is here, again after a lost connection, and tells when it is back", () => {
    vi.useFakeTimers();
    try {
      const bus = new Bus((url) => new FakeSocket(url) as unknown as WebSocket);
      const back = vi.fn();
      bus.onReturn(back);
      bus.subscribe("a", () => {});
      const first = FakeSocket.last as FakeSocket;
      bus.say("online");
      expect(first.sent).toEqual([]); // not open yet
      first.open();
      const said = (socket: FakeSocket) => socket.sent.filter((frame) => "presence" in (frame as object));
      expect(said(first)).toEqual([{ presence: "online", looking: true }]);
      vi.advanceTimersByTime(61_000);
      expect(said(first).length).toBe(2);
      bus.receive({ event: "subscribed", channels: ["a"], last: 1 });
      expect(back).not.toHaveBeenCalled();
      first.onclose?.({ code: 1006 });
      vi.advanceTimersByTime(60_000);
      const second = FakeSocket.last as FakeSocket;
      expect(second).not.toBe(first);
      second.open();
      bus.receive({ event: "subscribed", channels: ["a"], last: 1 });
      expect(said(second)[0]).toEqual({ presence: "online", looking: true });
      expect(back).toHaveBeenCalledTimes(1);
      bus.say(null);
    } finally {
      vi.useRealTimers();
    }
  });

  it("says that the session has ended, and does not ask again", () => {
    vi.useFakeTimers();
    try {
      const bus = new Bus((url) => new FakeSocket(url) as unknown as WebSocket);
      const heard = vi.fn();
      const stop = signedOut.subscribe(heard);
      bus.subscribe("user:7", vi.fn());
      const socket = FakeSocket.last as FakeSocket;
      socket.open();
      socket.onclose?.({ code: 1006 }); // the network: again
      vi.advanceTimersByTime(1_000);
      const second = FakeSocket.last as FakeSocket;
      expect(second).not.toBe(socket);
      expect(signedOut.get()).toBe(false);
      second.open();
      second.onclose?.({ code: 4401 });
      vi.advanceTimersByTime(120_000);
      expect(FakeSocket.last).toBe(second);
      expect(signedOut.get()).toBe(true);
      expect(heard).toHaveBeenCalledTimes(1);
      stop();
    } finally {
      signedOut.set(false);
      vi.useRealTimers();
    }
  });

  it("lets only a connection made after the session ended take that back", () => {
    vi.useFakeTimers();
    const subscribed = (last: number) => ({ data: JSON.stringify({ event: "subscribed", channels: ["user:7"], last }) });
    try {
      const bus = new Bus((url) => new FakeSocket(url) as unknown as WebSocket);
      bus.subscribe("user:7", vi.fn());
      const old = FakeSocket.last as FakeSocket;
      old.open();
      old.onmessage?.(subscribed(1));
      signedOut.set(true); // a call was refused, while the connection still stands
      old.onmessage?.(subscribed(2)); // the answer to a screen that follows something
      expect(signedOut.get()).toBe(true);
      old.onclose?.({ code: 1006 });
      vi.advanceTimersByTime(1_000);
      const next = FakeSocket.last as FakeSocket;
      next.open();
      next.onmessage?.(subscribed(3)); // signed in again, in another tab
      expect(signedOut.get()).toBe(false);
    } finally {
      signedOut.set(false);
      vi.useRealTimers();
    }
  });

  it("says whether the page is looked at", () => {
    const bus = new Bus((url) => new FakeSocket(url) as unknown as WebSocket);
    bus.subscribe("user:7", vi.fn());
    const socket = FakeSocket.last as FakeSocket;
    socket.open();
    bus.say("online", false);
    expect(socket.sent.at(-1)).toEqual({ presence: "online", looking: false });
    bus.say("away");
    expect(socket.sent.at(-1)).toEqual({ presence: "away", looking: false });
    bus.say(null);
  });
});
