// SPDX-License-Identifier: Apache-2.0
/**
 * The ids of the screens in the address (one for each of its actions), kept in the browser's
 * history entry: what a screen remembers (`screenMemory` of `@modora/core`) is found by them.
 * Moving within the trail (a record of the list, a breadcrumb, another view) keeps the ids of
 * the actions that stay; a menu gives a new one, so its screen opens as the first time.
 */

import type { Step } from "@modora/core";
import { Link, type LinkProps } from "@tanstack/react-router";
import type { AnchorHTMLAttributes } from "react";

declare module "@tanstack/react-router" {
  interface HistoryState {
    trail?: string[];
    /** The key of the entry this one repeats (see `BackClosesSheets`). */
    repeats?: string;
  }
}

let last = 0;

/** An id no other screen of this tab has, also after a reload. */
export function newScreenId(): string {
  last += 1;
  return `${Date.now().toString(36)}-${last}`;
}

/** The history state of a screen opened afresh (from a menu). */
export const freshTrail = () => ({ trail: [newScreenId()] });

/** The ids of the actions `steps` of a history entry. An entry opened by its address has
 * none yet: they come from the entry's own key. The action's name is part of the id, so one
 * action never finds what another kept. */
export function screenIds(steps: Step[], state: { trail?: string[]; repeats?: string; __TSR_key?: string }): string[] {
  return steps.map((step, i) => state.trail?.[i] ?? `${state.repeats ?? state.__TSR_key ?? ""}.${i}:${step.ref}`);
}

/** A link that opens a menu's action afresh, also when it is the one already shown. */
export function MenuLink({ target, ...rest }: { target: string | undefined } & Omit<LinkProps, "to" | "params" | "state" | "target"> & Omit<AnchorHTMLAttributes<HTMLAnchorElement>, "target">) {
  return <Link to="/web/$" params={{ _splat: target }} state={freshTrail} {...rest} />;
}

/** The first parts of the addresses the server answers itself (`RESERVED_PATHS` of the addon `web`). */
const RESERVED = /^\/web\/(client|content|database|export|health|hooks|personal-data|ready|session|static|upload)(\/|\?|$)/;

/** Whether `url` is a page of the client. */
export const isPage = (url: string): boolean => url.startsWith("/web/") && !RESERVED.test(url);

/** Where the router goes for an address of the client (`/web/discuss/3?message=12`). */
export function routeOf(url: string): { to: "/web/$"; params: { _splat: string }; search: { view?: string; message?: number; call?: string } } {
  const [path, query] = url.replace(/^\/web\/?/, "").split("?");
  const search = new URLSearchParams(query);
  const message = Number(search.get("message"));
  return {
    to: "/web/$",
    params: { _splat: path },
    search: { ...(search.get("view") ? { view: search.get("view") as string } : {}), ...(message ? { message } : {}), ...(search.get("call") ? { call: search.get("call") as string } : {}) },
  };
}
