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

  it("closes when nothing is followed any more", () => {
    const bus = new Bus((url) => new FakeSocket(url) as unknown as WebSocket);
    const stop = bus.subscribe("user:1", () => {});
    const socket = FakeSocket.last as FakeSocket;
    const close = vi.spyOn(socket, "close");
    stop();
    expect(close).toHaveBeenCalled();
  });
});
