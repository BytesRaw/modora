// SPDX-License-Identifier: Apache-2.0
/** The inbox in the top bar (PLAN P11.3): the user's mentions, assignments, messages on records
 * they follow and activities due, with an unread badge kept live by the bus (`user:<uid>`). */

import { bus, call, useSession } from "@modora/core";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useEffect } from "react";
import { BellIcon } from "./icons";

interface InboxItem {
  id: number;
  kind: "mention" | "assignment" | "message" | "activity";
  date: string | null;
  summary: string;
  /** Sanitized by the server. */
  body: string;
  record_name: string;
  url: string | null;
  author: string | null;
  is_read: boolean;
}

interface InboxData {
  unread: number;
  items: InboxItem[];
}

const KEY = ["inbox"];

function ago(date: string | null): string {
  if (!date) return "";
  const moment = new Date(`${date.replace(" ", "T")}Z`);
  const minutes = Math.round((Date.now() - moment.getTime()) / 60_000);
  if (Number.isNaN(minutes)) return date;
  if (minutes < 1) return "now";
  if (minutes < 60) return `${minutes} min`;
  if (minutes < 24 * 60) return `${Math.round(minutes / 60)} h`;
  return moment.toLocaleDateString();
}

export function Inbox() {
  const session = useSession();
  const client = useQueryClient();
  const navigate = useNavigate();
  const query = useQuery({
    queryKey: KEY,
    queryFn: () => call<InboxData>("mail.inbox", "load", { kwargs: { limit: 30 } }),
  });
  useEffect(
    () => bus.subscribe(`user:${session.uid}`, (message) => {
      if (message.type === "mail.inbox/changed") client.invalidateQueries({ queryKey: KEY });
    }),
    [client, session.uid],
  );
  const unread = query.data?.unread ?? 0;
  const open = async (item: InboxItem) => {
    if (!item.is_read) await call("mail.inbox", "mark_read", { ids: [item.id] });
    client.invalidateQueries({ queryKey: KEY });
    if (item.url?.startsWith("/web/")) navigate({ to: "/web/$", params: { _splat: item.url.slice(5) } });
  };
  return (
    <DropdownMenu.Root modal={false}>
      <DropdownMenu.Trigger className="md-icon-button md-inbox-button" aria-label={unread ? `Inbox, ${unread} unread` : "Inbox"}>
        <BellIcon />
        {unread ? (
          <span className="md-inbox-badge" data-testid="inbox-unread">
            {unread > 99 ? "99+" : unread}
          </span>
        ) : null}
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content className="md-popover md-inbox-popover" align="end" sideOffset={6} aria-label="Inbox">
          <div className="md-inbox-head">
            <strong>Inbox</strong>
            {unread ? (
              <button
                type="button"
                className="md-link"
                onClick={async () => {
                  await call("mail.inbox", "mark_all_read");
                  client.invalidateQueries({ queryKey: KEY });
                }}
              >
                Mark all read
              </button>
            ) : null}
          </div>
          {query.data?.items.length ? (
            query.data.items.map((item) => (
              <DropdownMenu.Item
                key={item.id}
                className={`md-menu-item md-inbox-item md-inbox-${item.kind}${item.is_read ? "" : " md-unread"}`}
                onSelect={() => open(item)}
              >
                <div>
                  <div className="md-inbox-summary">
                    <strong>{item.summary}</strong>
                    <time>{ago(item.date)}</time>
                  </div>
                  {item.record_name ? <div className="md-inbox-record">{item.record_name}</div> : null}
                  {/* sanitized by the server (modora.tools.html) */}
                  {item.body ? <div className="md-inbox-body" dangerouslySetInnerHTML={{ __html: item.body }} /> : null}
                </div>
              </DropdownMenu.Item>
            ))
          ) : (
            <div className="md-inbox-empty">{query.isLoading ? "Loading…" : "Nothing new"}</div>
          )}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}
