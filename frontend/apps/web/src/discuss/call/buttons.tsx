// SPDX-License-Identifier: Apache-2.0
/** Calling from a conversation: the buttons in its head, the bar while a call goes on, and what
 * its line says afterwards. */
import { t } from "@modora/i18n";
import { useSession } from "@modora/core";
import { Avatar, Button, IconButton, PhoneIcon, useToast, VideoIcon } from "@modora/ui";
import { useEffect } from "react";
import { errorText, type Message, type Room } from "../store";
import { askFirst } from "./ask";
import { canCall } from "./devices";
import { resize, start, useOfCall } from "./engine";
import { type CallLine, isLive, joined } from "./types";

const callable = (room: Room, uid: number) => canCall() && (room.kind !== "direct" || room.people.some((person) => person.id !== uid));

/** What pressing *Call* in a room means now. */
const verbOf = (room: Room, uid: number) => {
  if (!isLive(room.call)) return "Call" as const;
  return room.call?.people.some((person) => person.id === uid && person.state === "ringing") ? ("Answer" as const) : ("Join" as const);
};

export function useCallIn(room: Room) {
  const { uid } = useSession();
  const toast = useToast();
  return (ring = true) => void start(room.id, uid, { ring }).catch((error: unknown) => toast.show({ message: errorText(error), tone: "danger" }));
}

/** *Call* and *Video call*: with the picture first shown to oneself. */
export function CallButtons({ room }: { room: Room }) {
  const { uid } = useSession();
  const here = useOfCall((state) => state?.room ?? null);
  const callIn = useCallIn(room);
  if (!callable(room, uid) || here === room.id || isLive(room.call)) return null;
  return (
    <>
      <IconButton icon={PhoneIcon} label={t("Call")} onClick={() => callIn()} />
      <IconButton icon={VideoIcon} label={t("Video call")} onClick={() => askFirst({ room, verb: "Call", video: true, ring: true })} />
    </>
  );
}

/** While a call goes on in the room. */
export function CallBar({ room }: { room: Room }) {
  const { uid } = useSession();
  const here = useOfCall((state) => state?.room ?? null);
  const { call } = room;
  if (!call || !isLive(call)) return null;
  const people = joined(call);
  const elsewhere = here !== room.id && people.some((person) => person.id === uid);
  const full = here !== room.id && !elsewhere && people.length >= call.limit;
  return (
    <div className="md-call-here" role="status">
      <span className="md-call-here-people">
        {people.map((person) => (
          <Avatar key={person.id} name={person.name} size={24} />
        ))}
      </span>
      <span>{elsewhere ? t("You are in this call on another device") : full ? t("The call is full: {limit} people are in it", { limit: call.limit }) : `Call: ${people.map((person) => (person.id === uid ? "you" : person.name)).join(", ")}`}</span>
      {here === room.id ? (
        <Button size="sm" onClick={() => resize("large")}>
          {t("Show")}
        </Button>
      ) : canCall() && !full ? (
        <Button size="sm" variant="primary" icon={PhoneIcon} onClick={() => askFirst({ room, verb: verbOf(room, uid), video: call.video, ring: false })}>
          {elsewhere ? t("Go on here") : { Call: t("Call"), Join: t("Join"), Answer: t("Answer") }[verbOf(room, uid)]}
        </Button>
      ) : null}
    </div>
  );
}

/** The line a call leaves in its room. */
export function CallMessage({ message, line, room }: { message: Message; line: CallLine; room: Room }) {
  const { uid } = useSession();
  const callIn = useCallIn(room);
  const missed = line.state === "missed";
  const text = new DOMParser().parseFromString(message.body, "text/html").body.textContent?.trim() || message.text || t("Call");
  const idle = useOfCall((state) => state === null);
  const Icon = line.video ? VideoIcon : PhoneIcon;
  return (
    <div className="md-call-line" data-missed={missed || undefined}>
      <Icon size={18} />
      <span>{text}</span>
      {idle && callable(room, uid) && !isLive(room.call) ? (
        <Button size="sm" onClick={() => callIn()}>
          {missed && message.author?.id !== uid ? t("Call back") : t("Call again")}
        </Button>
      ) : null}
    </div>
  );
}

/** An address with `?call=` leads to the call of its room: from a notification, a contact, a
 * meeting (`meet`: nobody is rung). */
export function useAskedToCall(room: Room | undefined, asked: string | null, done: () => void): void {
  const { uid } = useSession();
  const here = useOfCall((state) => state?.room ?? null);
  useEffect(() => {
    if (!room || !asked) return;
    done();
    if (here === room.id) return resize("large");
    if (callable(room, uid)) askFirst({ room, verb: asked === "meet" ? "Join" : verbOf(room, uid), video: room.call?.video ?? asked === "meet", ring: asked !== "meet" });
  }, [room?.id, asked]);
}
