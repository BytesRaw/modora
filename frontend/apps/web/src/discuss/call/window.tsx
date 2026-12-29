// SPDX-License-Identifier: Apache-2.0
/** The call on the screen: over the page, or a small window beside the work. */
import { rich, t } from "@modora/i18n";
import { call as rpc, useSession } from "@modora/core";
import {
  Avatar, Button, cx, Dialog, ExpandIcon, MicIcon, MicOffIcon, PhoneOffIcon, PlusIcon, ScreenIcon, SettingsIcon, ShrinkIcon, useOpenSheet, usePhone, VideoIcon, VideoOffIcon,
  WeakIcon,
} from "@modora/ui";
import { useQuery } from "@tanstack/react-query";
import { type PointerEvent, useEffect, useRef, useState } from "react";
import { errorText, type Person, useRooms } from "../store";
import { canShare } from "./devices";
import { forgetTrouble, type InCall, leave, resize, ringPeople, share, stopSharing, toggleCamera, toggleMic, useCall } from "./engine";
import { Picture } from "./media";
import { ChangeDevices, Round } from "./setup";
import { clockOf, joined } from "./types";

/** `4:05`, once there is somebody to talk with. */
function Clock({ since }: { since: number }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1_000);
    return () => clearInterval(timer);
  }, []);
  return <span className="md-call-clock">{clockOf((now - since) / 1_000)}</span>;
}

function status(call: InCall): string {
  if (call.phase === "joining" || !call.call) return t("Connecting…");
  if (call.call.people.some((person) => person.state === "ringing")) return t("Ringing…");
  return joined(call.call).length < 2 ? t("Waiting for the others") : "";
}

interface Shown {
  id: number;
  name: string;
  mine: boolean;
  video: MediaStreamTrack | null;
  mic: boolean;
  /** Said under the name: ringing, connecting, weak. */
  note: string | null;
  weak: boolean;
}

function everybody(call: InCall, uid: number, name: string): Shown[] {
  const me: Shown = { id: uid, name, mine: true, video: call.camera ? call.picture : null, mic: call.mic, note: null, weak: false };
  const others = (call.call?.people ?? [])
    .filter((person) => person.id !== uid && (person.state === "joined" || person.state === "ringing"))
    .map((person): Shown => {
      const view = call.people[person.id];
      const note = person.state === "ringing" ? t("Ringing…") : !view || view.link === "connecting" ? t("Connecting…") : view.link === "lost" ? t("Reconnecting…") : view.weak ? t("Weak connection") : null;
      return { id: person.id, name: person.name, mine: false, video: view?.camera && view.link !== "connecting" ? view.video : null, mic: view?.mic ?? true, note, weak: Boolean(view?.weak || view?.link === "lost") };
    });
  return [...others, me];
}

function Tile({ person, speaking }: { person: Shown; speaking: boolean }) {
  return (
    <li className="md-call-tile" data-person={person.id} data-speaking={speaking || undefined} aria-label={`${person.mine ? t("You") : person.name}${speaking ? ", speaking" : ""}`}>
      {person.video ? <Picture track={person.video} mirrored={person.mine} label={person.mine ? t("Your picture") : t("Picture of {person}", { person: person.name })} /> : <Avatar name={person.name} size={84} />}
      <span className="md-call-name">
        {person.mic ? null : <MicOffIcon size={15} aria-label={t("Microphone off")} />}
        <span>{person.mine ? t("You") : person.name}</span>
        {person.note ? (
          <em data-weak={person.weak || undefined}>
            {person.weak ? <WeakIcon size={14} /> : null}
            {person.note}
          </em>
        ) : null}
      </span>
    </li>
  );
}

export default function CallWindow() {
  const call = useCall();
  const session = useSession();
  const rooms = useRooms();
  const phone = usePhone();
  const [devices, setDevices] = useState(false);
  const [adding, setAdding] = useState(false);
  const large = call?.size === "large";
  useOpenSheet(Boolean(phone && large), () => resize("small"));
  if (!call) return null;
  const room = rooms.data?.find((known) => known.id === call.room);
  const name = room?.name ?? t("Call");
  const people = everybody(call, session.uid, session.name);
  const sharer = call.call?.sharing ?? null;
  const theirs = sharer !== null && sharer !== session.uid ? call.people[sharer]?.screen : null;
  const sharerName = call.call?.people.find((person) => person.id === sharer)?.name;
  const text = status(call);
  const state = text || (call.since ? <Clock since={call.since} /> : null);
  const buttons = (
    <>
      <Round icon={call.mic ? MicIcon : MicOffIcon} label={call.mic ? t("Turn the microphone off") : t("Turn the microphone on")} off={!call.mic} onClick={() => void toggleMic()} />
      <Round icon={call.camera ? VideoIcon : VideoOffIcon} label={call.camera ? t("Turn the camera off") : t("Turn the camera on")} off={!call.camera} onClick={() => void toggleCamera()} />
    </>
  );
  const hangUp = <Round icon={PhoneOffIcon} label={t("Hang up")} tone="danger" onClick={() => void leave()} />;
  const notes = (
    <>
      {call.sharing ? (
        <div className="md-call-sharing" role="status">
          <ScreenIcon size={18} />
          <span>{t("The others see your screen")}</span>
          <Button size="sm" variant="danger" onClick={() => void stopSharing()}>
            {t("Stop sharing")}
          </Button>
        </div>
      ) : null}
      {call.offline ? (
        <div className="md-call-trouble" role="status">
          <WeakIcon size={18} /> <span>{t("No connection to the server. Trying again…")}</span>
        </div>
      ) : null}
      {call.trouble ? (
        <div className="md-call-trouble" role="alert">
          <span>{call.trouble}</span>
          <Button size="sm" onClick={forgetTrouble}>
            {t("OK")}
          </Button>
        </div>
      ) : null}
    </>
  );
  const dialogs = (
    <>
      {devices ? <ChangeDevices onClose={() => setDevices(false)} /> : null}
      {adding && call.call ? <AddPeople call={call} onClose={() => setAdding(false)} /> : null}
    </>
  );

  if (!large) {
    const others = people.filter((person) => !person.mine);
    const first = others.find((person) => call.speaking.includes(person.id) && person.video) ?? others.find((person) => person.video) ?? others[0];
    return (
      <Small name={name}>
        {theirs ? <Picture track={theirs} className="md-call-screen" label={t("Screen of {sharerName}", { sharerName })} /> : first?.video ? <Picture track={first.video} label={t("Picture of {first}", { first: first.name })} /> : null}
        <div className="md-call-small-head">
          {!theirs && !first?.video ? <Avatar name={first?.name ?? name} size={36} /> : null}
          <div>
            <strong>{name}</strong>
            <small>{others.some((person) => person.weak) ? t("Weak connection") : state}</small>
          </div>
        </div>
        {notes}
        <div className="md-call-bar">
          {buttons}
          <Round icon={ExpandIcon} label={t("Show the call large")} onClick={() => resize("large")} />
          {hangUp}
        </div>
        {dialogs}
      </Small>
    );
  }
  const full = (call.call?.people.filter((person) => person.state === "joined" || person.state === "ringing").length ?? 0) >= (call.call?.limit ?? 4);
  return (
    <section className="md-call" aria-label={`Call: ${name}`} onKeyDown={(event) => event.key === "Escape" && !event.defaultPrevented && resize("small")}>
      <header className="md-call-head">
        <div>
          <strong>{name}</strong>
          <small role="status">{state}</small>
        </div>
        <Round icon={ShrinkIcon} label={t("Go on working, with the call in a small window")} onClick={() => resize("small")} />
      </header>
      {notes}
      {theirs ? (
        <div className="md-call-stage">
          <Picture track={theirs} className="md-call-screen" label={t("Screen of {sharerName}", { sharerName })} />
          <span className="md-call-name">{rich("{sharerName} shares their screen", { sharerName })}</span>
        </div>
      ) : null}
      <ul className="md-call-people" data-count={people.length} data-strip={theirs ? "" : undefined} aria-label={t("People in the call")}>
        {people.map((person) => (
          <Tile key={person.id} person={person} speaking={call.speaking.includes(person.id)} />
        ))}
      </ul>
      <footer className="md-call-bar" role="toolbar" aria-label={t("Call")}>
        {buttons}
        {canShare() ? (
          <Round
            icon={ScreenIcon}
            label={call.sharing ? t("Stop sharing your screen") : sharer !== null ? t("{Somebody} is sharing already", { Somebody: sharerName ?? t("Somebody") }) : t("Share your screen")}
            tone={call.sharing ? "on" : undefined}
            disabled={!call.call || (sharer !== null && !call.sharing)}
            onClick={() => void (call.sharing ? stopSharing() : share())}
          />
        ) : null}
        <Round icon={PlusIcon} label={full ? t("The call is full") : t("Add people")} disabled={full || !call.call} onClick={() => setAdding(true)} />
        <Round icon={SettingsIcon} label={t("Microphone and camera")} onClick={() => setDevices(true)} />
        {hangUp}
      </footer>
      {dialogs}
    </section>
  );
}

/** The small window: it can be moved out of the way. */
function Small({ name, children }: { name: string; children: React.ReactNode }) {
  const box = useRef<HTMLElement>(null);
  const place = useRef({ x: 0, y: 0 });
  const grip = useRef<{ x: number; y: number } | null>(null);
  const down = (event: PointerEvent) => {
    if ((event.target as Element).closest("button")) return;
    grip.current = { x: event.clientX - place.current.x, y: event.clientY - place.current.y };
    box.current?.setPointerCapture(event.pointerId);
  };
  const move = (event: PointerEvent) => {
    const element = box.current;
    if (!grip.current || !element) return;
    const rect = element.getBoundingClientRect();
    const home = { x: rect.left - place.current.x, y: rect.top - place.current.y };
    const within = (value: number, least: number, most: number) => Math.max(least, Math.min(most, value));
    place.current = {
      x: within(event.clientX - grip.current.x, 8 - home.x, window.innerWidth - rect.width - 8 - home.x),
      y: within(event.clientY - grip.current.y, 8 - home.y, window.innerHeight - rect.height - 8 - home.y),
    };
    element.style.translate = `${place.current.x}px ${place.current.y}px`;
  };
  const up = () => void (grip.current = null);
  return (
    <section ref={box} className="md-call-small" aria-label={`Call: ${name}`} onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}>
      {children}
    </section>
  );
}

function AddPeople({ call, onClose }: { call: InCall; onClose: () => void }) {
  const [error, setError] = useState<string | null>(null);
  const members = useQuery({
    queryKey: ["discuss", "members", call.room, "to-ring"],
    queryFn: () => rpc<{ members: Person[] }>("discuss.room", "members", { ids: [call.room], kwargs: { limit: 200 } }),
  });
  const there = new Set((call.call?.people ?? []).filter((person) => person.state === "joined" || person.state === "ringing").map((person) => person.id));
  const others = members.data?.members.filter((person) => !there.has(person.id));
  const ring = (id: number) => ringPeople([id]).then(onClose, (reason: unknown) => setError(errorText(reason)));
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()} title={t("Add people")} size="sm">
      {error ? <p className="md-error" role="alert">{error}</p> : null}
      {others && !others.length ? <p>{t("Everybody of this conversation is in the call. Invite others into the room first.")}</p> : null}
      <ul className={cx("md-call-add")}>
        {others?.map((person) => (
          <li key={person.id}>
            <Avatar name={person.name} size={30} />
            <span>{person.name}</span>
            <Button size="sm" onClick={() => void ring(person.id)}>
              {t("Ring")}
            </Button>
          </li>
        ))}
      </ul>
    </Dialog>
  );
}
