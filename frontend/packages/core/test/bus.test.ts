// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it, vi } from "vitest";
import { Bus, type BusMessage, busUrl } from "../src/bus";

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

  it("closes when nothing is followed any more", () => {
    const bus = new Bus((url) => new FakeSocket(url) as unknown as WebSocket);
    const stop = bus.subscribe("user:1", () => {});
    const socket = FakeSocket.last as FakeSocket;
    const close = vi.spyOn(socket, "close");
    stop();
    expect(close).toHaveBeenCalled();
  });
});
