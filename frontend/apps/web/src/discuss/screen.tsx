// SPDX-License-Identifier: Apache-2.0
/** The Discuss app: the rooms, the conversation and what there is to know about it. A phone
 * shows one of them at a time. */

import { t } from "@modora/i18n";
import { type ScreenProps, useSession, useShellSlots } from "@modora/core";
import { ChatIcon, ChevronLeftIcon, EmptyState, IconButton, InfoIcon, PhoneTrail, PinIcon, useMedia, usePhone } from "@modora/ui";
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { useNavigate } from "@tanstack/react-router";
import { CallButtons, useAskedToCall } from "./call/buttons";
import { Conversation } from "./conversation";
import { RoomDetails } from "./details";
import { routeOf } from "../trail";
import { RoomFace, RoomList } from "./rooms";
import { type Room, usePresenceOf, useRooms } from "./store";

export default function DiscussScreen({ action, id, query, onOpen }: ScreenProps) {
  const session = useSession();
  const navigate = useNavigate();
  const slots = useShellSlots();
  const rooms = useRooms();
  const [details, setDetails] = useState(false);
  const phone = useMedia("(max-width: 860px)"); // one column at a time
  const narrow = usePhone(); // the top bar has the way back
  const room = rooms.data?.find((known) => known.id === id);
  const around = Number(query.get("message")) || null;
  const [jump, setJump] = useState<number | null>(null);
  useEffect(() => setJump(null), [id, around]);
  const open = (next: number | null, message?: number) => {
    if (message && next) void navigate(routeOf(`/web/${action.path ?? "discuss"}/${next}?message=${message}`));
    else onOpen(next);
  };
  const go = (url: string) => void navigate(routeOf(url));
  // once: going back to this address, or a reload, does not ask again
  useAskedToCall(room, query.get("call"), () => void navigate({ ...routeOf(window.location.pathname), replace: true }));
  const title = <h1 className="md-crumb-here">{room && phone ? room.name : action.name}</h1>;
  const about = <IconButton icon={InfoIcon} label={t("About this conversation")} pressed={details} onClick={() => setDetails(!details)} />;
  const trail = narrow ? (
    <PhoneTrail title={room?.name ?? action.name} back={room ? { label: "all rooms", onClick: () => (details ? setDetails(false) : open(null)) } : undefined}>
      {room ? <CallButtons room={room} /> : null}
      {room ? about : null}
    </PhoneTrail>
  ) : (
    <nav className="md-breadcrumbs" aria-label={t("Breadcrumbs")}>{title}</nav>
  );
  return (
    <div className="md-discuss" data-room={room ? "" : undefined} data-details={room && details ? "" : undefined}>
      {slots.crumbs ? createPortal(trail, slots.crumbs) : null}
      {!phone || !room ? <RoomList uid={session.uid} current={id} onOpen={open} /> : null}
      {room ? (
        <div className="md-discuss-room">
          {narrow ? null : (
            <header className="md-discuss-head">
              {phone ? <IconButton icon={ChevronLeftIcon} label={t("All rooms")} onClick={() => open(null)} /> : null}
              <RoomTitle room={room} uid={session.uid} />
              <CallButtons room={room} />
              {about}
            </header>
          )}
          <Conversation key={room.id} room={room} around={jump ?? around} onGo={go} autoFocus={!phone} />
        </div>
      ) : !phone && !rooms.isPending ? (
        <div className="md-discuss-room">
          <EmptyState icon={ChatIcon} title={id !== null ? t("You are not in this room") : t("Pick a conversation")}>
            {id !== null ? t("It may be by invitation, or closed.") : t("Or search for a colleague to start one.")}
          </EmptyState>
        </div>
      ) : null}
      {phone && id !== null && !room && !rooms.isPending ? <p className="md-rooms-none">{t("You are not in this room.")}</p> : null}
      {room && details ? (
        <RoomDetails
          key={room.id}
          room={room}
          uid={session.uid}
          onClose={() => setDetails(false)}
          onJump={(message) => {
            setJump(message);
            if (phone) setDetails(false);
          }}
          onLeft={() => {
            setDetails(false);
            open(null);
          }}
        />
      ) : null}
    </div>
  );
}

export function RoomTitle({ room, uid }: { room: Room; uid: number }) {
  const other = room.kind === "direct" && room.people.length === 2 ? room.people.find((person) => person.id !== uid) : null;
  const presence = usePresenceOf(other?.id);
  const hint = other ? (presence === "online" ? t("Online") : presence === "away" ? t("Away") : t("Offline")) : room.description;
  return (
    <div className="md-discuss-title">
      <RoomFace room={room} uid={uid} size={34} />
      <div>
        <strong>
          {room.name} {room.pinned ? <PinIcon size={14} aria-label={t("Pinned")} /> : null}
        </strong>
        {hint ? <small>{hint}</small> : null}
      </div>
    </div>
  );
}
