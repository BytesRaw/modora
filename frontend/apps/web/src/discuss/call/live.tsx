// SPDX-License-Identifier: Apache-2.0
/** The part of calls that is always there: who is calling, the sound of the call this page is
 * in, and its window (loaded with the first call). It is outside the router, so changing
 * screens does not touch it. */
import { t } from "@modora/i18n";
import { call as rpc, isQuiet, useSession, useUnsaved } from "@modora/core";
import { Avatar, Button, PhoneIcon, PhoneOffIcon, useToast, VideoIcon } from "@modora/ui";
import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import { errorText, type Room, useRooms } from "../store";
import { useAsked } from "./ask";
import { canCall } from "./devices";
import { heard, onCallEnd, start, useCall, useOfCall } from "./engine";
import { Sound } from "./media";
import { sound } from "./tone";
import type { Call } from "./types";

const CallWindow = lazy(() => import("./window"));
const Ready = lazy(() => import("./setup").then((setup) => ({ default: setup.Ready })));

export function CallLive({ onOpen }: { onOpen: (room: number) => void }) {
  const session = useSession();
  const toast = useToast();
  const rooms = useRooms();
  const asked = useAsked();
  const inCall = useOfCall((state) => state !== null);
  const alone = useOfCall((state) => Boolean(state?.call?.people.some((person) => person.state === "ringing")) && state?.since === null);
  useUnsaved(inCall);
  useEffect(() => onCallEnd((ending) => ending && toast.show(ending)), [toast]);
  // what the list of rooms says of a call: after a lost connection the bus may have missed it
  useEffect(() => rooms.data?.forEach((room) => room.call && heard(room.call)), [rooms.data]);
  useEffect(() => (alone ? sound("wait") : undefined), [alone]);
  const ringing = useMemo(
    () => (isQuiet(session) ? [] : (rooms.data ?? []).filter((room) => room.call && !room.muted && room.notify !== "none" && rung(room.call, session.uid))),
    [rooms.data, session],
  );
  return (
    <>
      <Sounds />
      {ringing.length ? (
        <section className="md-rings" aria-label={t("Incoming calls")}>
          {ringing.map((room) => (
            <Ring key={(room.call as Call).id} room={room} call={room.call as Call} onOpen={onOpen} />
          ))}
        </section>
      ) : null}
      <Suspense fallback={null}>
        {inCall ? <CallWindow /> : null}
        {asked ? <Ready key={asked.room.id} asked={asked} /> : null}
      </Suspense>
    </>
  );
}

const rung = (call: Call, uid: number) => call.people.find((person) => person.id === uid && person.state === "ringing" && (person.left ?? 0) > 0);

function Sounds() {
  const call = useCall();
  const [silent, setSilent] = useState(false);
  if (!call) return null;
  return (
    <>
      {Object.entries(call.people).map(([id, view]) => (view.audio ? <Sound key={id} track={view.audio} speaker={call.speaker} onSilent={setSilent} /> : null))}
      {silent ? <p className="md-call-silent" role="alert">{t("Press anywhere to hear the others.")}</p> : null}
    </>
  );
}

/** Somebody calls. */
function Ring({ room, call, onOpen }: { room: Room; call: Call; onOpen: (room: number) => void }) {
  const session = useSession();
  const toast = useToast();
  const busy = useOfCall((state) => state !== null);
  const me = rung(call, session.uid);
  const [over, setOver] = useState(false);
  useEffect(() => {
    // the server says so too; this is for a page that does not hear it
    const timer = setTimeout(() => setOver(true), 1_000 * (me?.left ?? 0) + 2_000);
    setOver(false);
    return () => clearTimeout(timer);
  }, [call.id, call.version, me?.left]);
  useEffect(() => (over ? undefined : sound(busy ? "wait" : "ring")), [over, busy]);
  if (over) return null;
  const failed = (error: unknown) => toast.show({ message: errorText(error), tone: "danger" });
  const answer = (video: boolean) => {
    onOpen(room.id);
    start(room.id, session.uid, { video }).catch(failed);
  };
  const caller = me?.by ?? call.by?.name ?? t("Somebody");
  return (
    <div className="md-ring md-glass md-glass-float" role="alertdialog" aria-label={t("{caller} is calling you", { caller })}>
      <Avatar name={caller} size={48} />
      <div className="md-ring-text">
        <strong>{caller}</strong>
        <span>
          {call.video ? t("Video call") : t("Call")}
          {room.kind === "direct" && room.people.length < 3 ? "" : t(" in {room}", { room: room.name })}
          {busy ? " · answering ends the call you are in" : ""}
        </span>
      </div>
      <div className="md-ring-actions">
        <Button variant="danger" icon={PhoneOffIcon} onClick={() => rpc("discuss.call", "decline", { ids: [call.id] }).catch(failed)}>
          {t("Decline")}
        </Button>
        {canCall() ? (
          <>
            <Button icon={VideoIcon} onClick={() => answer(true)}>
              {t("With video")}
            </Button>
            <Button variant="primary" icon={PhoneIcon} onClick={() => answer(false)}>
              {t("Answer")}
            </Button>
          </>
        ) : null}
      </div>
    </div>
  );
}
