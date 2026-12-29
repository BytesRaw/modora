// SPDX-License-Identifier: Apache-2.0
/** The chat beside any other screen: the rooms, one conversation, or what was said about a
 * record and where to say more. */

import { t } from "@modora/i18n";
import { call, useSession } from "@modora/core";
import { Avatar, ChevronLeftIcon, CloseIcon, ExternalIcon, IconButton } from "@modora/ui";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useState } from "react";
import { CallButtons } from "./call/buttons";
import { Conversation } from "./conversation";
import { routeOf } from "../trail";
import { RoomList } from "./rooms";
import { RoomTitle } from "./screen";
import { type Found, setPanel, shortDate, usePanel, useRooms } from "./store";

export default function Panel() {
  const session = useSession();
  const navigate = useNavigate();
  const panel = usePanel();
  const rooms = useRooms();
  const [around, setAround] = useState<number | null>(null);
  const room = rooms.data?.find((known) => known.id === panel.room);
  const record = panel.record;
  const go = (url: string) => void navigate(routeOf(url));
  const open = (id: number, message?: number) => {
    setAround(message ?? null);
    setPanel({ room: id });
  };
  return (
    <aside className="md-side md-glass md-discuss-panel" aria-label={t("Chat")} onKeyDown={(event) => event.key === "Escape" && !event.defaultPrevented && setPanel({ open: false })}>
      <header className="md-discuss-head">
        {room ? <IconButton icon={ChevronLeftIcon} label={t("All rooms")} onClick={() => setPanel({ room: null })} /> : null}
        {room ? <RoomTitle room={room} uid={session.uid} /> : <strong className="md-discuss-title">{record ? record.label : t("Chat")}</strong>}
        {room ? <CallButtons room={room} /> : null}
        <IconButton icon={ExternalIcon} label={t("Open in Discuss")} onClick={() => go(room ? `/web/discuss/${room.id}` : "/web/discuss")} />
        <IconButton icon={CloseIcon} label={t("Close chat")} onClick={() => setPanel({ open: false, record: null })} />
      </header>
      {room ? (
        <Conversation key={room.id} room={room} around={around} onGo={go} record={record} onRecordGone={() => setPanel({ record: null })} autoFocus />
      ) : (
        <div className="md-discuss-pick">
          {record ? (
            <>
              <Said model={record.model} id={record.id} onOpen={open} />
              <p className="md-discuss-where">{t("Where do you want to talk about it?")}</p>
            </>
          ) : null}
          <RoomList uid={session.uid} current={null} onOpen={open} />
        </div>
      )}
    </aside>
  );
}

/** What was said about a record in the user's rooms. */
function Said({ model, id, onOpen }: { model: string; id: number; onOpen: (room: number, message: number) => void }) {
  const query = useQuery({ queryKey: ["discuss", "about", model, id], staleTime: 0, queryFn: () => call<Found[]>("discuss.message", "about", { args: [model, id] }) });
  if (!query.data?.length) return null;
  return (
    <section className="md-discuss-said" aria-label={t("Said about this record")}>
      <h2>{t("Said about it")}</h2>
      <ul>
        {query.data.map((message) => (
          <li key={message.id}>
            <button type="button" className="md-room md-room-found" onClick={() => onOpen(message.room_id, message.id)}>
              <Avatar name={message.author?.name ?? "?"} size={30} />
              <span className="md-room-text">
                <span className="md-room-name">
                  <strong>{message.author?.name ?? t("Former user")}</strong>
                  <time>{shortDate(message.date)}</time>
                </span>
                <span className="md-room-last" dir="auto">{message.text}</span>
                <small>{message.room}</small>
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
