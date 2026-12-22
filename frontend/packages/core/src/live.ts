// SPDX-License-Identifier: Apache-2.0
/**
 * Working with others (PLAN P13.9): what they change on screen, and who has a record open.
 *
 * The server tells on `records:<model>` that records of a model changed, once per transaction
 * and with the page that did it, so a page does not reload for its own changes. On
 * `record:<model>:<id>` the pages that show a record say so to each other: one that opens it
 * says `open`, the others answer `here`, and `closed` ends it. A page that goes away without a
 * word is forgotten when it stops repeating `here`.
 */

import { useEffect, useState } from "react";
import { bus } from "./bus";
import { call, PAGE } from "./rpc";
import { recordsChanged } from "./screen";

/** Views reload at most this often for the changes of others. */
const PAUSE = 3_000;

/** Reload what shows records of `model` when others change them. */
export function useFollowRecords(model: string): void {
  useEffect(() => {
    if (!model) return;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let last = 0;
    let ids: Set<number> | null = new Set(); // null: too many to know
    const tell = () => {
      timer = null;
      if (document.hidden) return; // told when the page is looked at again
      last = Date.now();
      const changed = ids;
      ids = new Set();
      recordsChanged([model], changed ? [...changed] : null);
    };
    const wait = () => {
      // a little apart, so the pages of many users do not all ask at the same moment
      timer ??= setTimeout(tell, Math.max(PAUSE - (Date.now() - last), 100 + Math.random() * 500));
    };
    const stop = bus.subscribe(`records:${model}`, (message) => {
      const change = message.payload as { ids: number[] | null; client: string | null };
      if (change.client === PAGE) return;
      if (change.ids && ids) for (const id of change.ids) ids.add(id);
      else ids = null;
      wait();
    });
    const seen = () => {
      if (!document.hidden && (ids === null || ids.size)) wait();
    };
    document.addEventListener("visibilitychange", seen);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", seen);
      if (timer) clearTimeout(timer);
    };
  }, [model]);
}

export interface Present {
  uid: number;
  name: string;
}

interface Said extends Present {
  client: string;
  state: "open" | "here" | "closed";
}

const REPEAT = 40_000;
const FORGET = 100_000;

/** The other users who have this record open, by name. */
export function usePresence(model: string, id: number | null, uid: number): Present[] {
  const [others, setOthers] = useState<Present[]>([]);
  useEffect(() => {
    setOthers([]);
    if (!model || !id) return;
    const pages = new Map<string, Present & { at: number }>();
    const say = (state: Said["state"], leaving = false) => {
      call("sys.bus", "announce", { args: [model, id, state], keepalive: leaving }).catch(() => undefined);
    };
    const show = () => {
      const users = new Map([...pages.values()].map(({ uid: of, name }) => [of, { uid: of, name }]));
      const next = [...users.values()].sort((a, b) => a.name.localeCompare(b.name));
      setOthers((now) => (JSON.stringify(now) === JSON.stringify(next) ? now : next));
    };
    const stop = bus.subscribe(`record:${model}:${id}`, (message) => {
      if (message.type !== "record/presence") return;
      const said = message.payload as Said;
      if (said.uid === uid || !said.client) return; // the user's own pages
      if (said.state === "closed") pages.delete(said.client);
      else pages.set(said.client, { uid: said.uid, name: said.name, at: Date.now() });
      if (said.state === "open") say("here");
      show();
    });
    const leave = () => pages.size && say("closed", true);
    // once the bus follows the record, so no answer is missed
    const ready = bus.whenFollowing(`record:${model}:${id}`, () => say("open"));
    const timer = setInterval(() => {
      if (!pages.size) return; // alone: nothing to repeat
      for (const [client, page] of pages) if (Date.now() - page.at > FORGET) pages.delete(client);
      say("here");
      show();
    }, REPEAT);
    window.addEventListener("pagehide", leave);
    return () => {
      ready();
      stop();
      clearInterval(timer);
      window.removeEventListener("pagehide", leave);
      leave();
    };
  }, [model, id, uid]);
  return others;
}
