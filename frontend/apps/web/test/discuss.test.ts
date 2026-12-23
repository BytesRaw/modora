// SPDX-License-Identifier: Apache-2.0
import { QueryClient } from "@tanstack/react-query";
import { expect, it, vi } from "vitest";
import { addMessage, changeMessage, counted, type History, historyKey, merge, type Message, type Room, setTyping, typists } from "../src/discuss/store";

const message = (id: number, body = ""): Message => ({
  id, room_id: 1, author: { id: 7, name: "Ana" }, date: "2026-12-22 10:00:00", body, text: body, mentions: [], everyone: false, reply: null,
  files: [], records: [], reactions: [], edited: false, deleted: false, pinned: false,
});
const page = (...ids: number[]): History => ({ messages: ids.map((id) => message(id)), older: true, newer: false });
const ids = (history: History | undefined) => history?.messages.map((known) => known.id);

it("puts pages and messages together once, in their order", () => {
  const all = merge(page(5, 6), [message(6), message(3), message(4)], { older: false });
  expect(ids(all)).toEqual([3, 4, 5, 6]);
  expect(all.older).toBe(false);
});

it("adds a message at the end only when the end was read, and changes the ones it has", () => {
  const client = new QueryClient();
  addMessage(client, message(9)); // the room was never opened
  expect(client.getQueryData(historyKey(1))).toBeUndefined();
  client.setQueryData(historyKey(1), page(5, 6));
  addMessage(client, message(7));
  addMessage(client, message(7)); // the answer to the post, then the bus
  expect(ids(client.getQueryData(historyKey(1)))).toEqual([5, 6, 7]);
  changeMessage(client, message(6, "edited"));
  changeMessage(client, message(1, "not shown"));
  const now = client.getQueryData<History>(historyKey(1));
  expect(ids(now)).toEqual([5, 6, 7]);
  expect(now?.messages[1].text).toBe("edited");
  client.setQueryData(historyKey(1), { ...page(1, 2), newer: true });
  addMessage(client, message(8)); // looking at old messages: it comes with their page
  expect(ids(client.getQueryData(historyKey(1)))).toEqual([1, 2]);
});

it("counts all messages, or only the mentions", () => {
  const room = { unread: 5, mentions: 1, notify: "all", muted: false } as Room;
  expect(counted(room)).toBe(5);
  expect(counted({ ...room, muted: true })).toBe(1);
  expect(counted({ ...room, notify: "mentions" })).toBe(1);
  expect(counted({ ...room, notify: "none", mentions: 0 })).toBe(0);
});

it("forgets who stopped typing", () => {
  vi.useFakeTimers();
  try {
    setTyping(1, { id: 7, name: "Ana" }, true);
    setTyping(1, { id: 8, name: "Ora" }, true, 60_000);
    expect(typists.get()[1].map((one) => one.name)).toEqual(["Ana", "Ora"]);
    vi.advanceTimersByTime(6_100);
    expect(typists.get()[1].map((one) => one.name)).toEqual(["Ora"]);
    setTyping(1, { id: 8, name: "Ora" }, false);
    expect(typists.get()[1]).toEqual([]);
  } finally {
    vi.useRealTimers();
  }
});
