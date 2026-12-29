// SPDX-License-Identifier: Apache-2.0
/**
 * The call this page is in: one at a time, kept outside React and the router, so that changing
 * screens does not touch it (ARCHITECTURE §9.10). Components read it with {@link useCall};
 * the news of the room comes in through {@link heard}.
 */
import { t } from "@modora/i18n";
import { bus, type BusMessage, call as rpc, type CallOptions, RpcError } from "@modora/core";
import { useSyncExternalStore } from "react";
import { type Choice, openCamera, openMic, openScreen, remember, remembered, whyNot } from "./devices";
import { Peer, type PeerView, type Sent, type Signal } from "./peer";
import { type Call, isLive, joined, type Network } from "./types";

export interface InCall {
  /** `joining`: asking for the microphone and the server's word. */
  phase: "joining" | "in";
  room: number;
  call: Call | null;
  seat: number;
  mic: boolean;
  camera: boolean;
  sharing: boolean;
  /** This person's own pictures. */
  picture: MediaStreamTrack | null;
  screen: MediaStreamTrack | null;
  /** The others, by user id. */
  people: Record<number, PeerView>;
  /** Who is speaking, this user too. */
  speaking: number[];
  /** When the second person came, by the clock of this device. */
  since: number | null;
  size: "small" | "large";
  /** The server does not hear this page: what the others do may be old. */
  offline: boolean;
  /** What the user has to know: a device that does not work. */
  trouble: string | null;
  speaker: string | undefined;
}

export interface StartOptions {
  video?: boolean;
  /** Ring the others (direct chats). */
  ring?: boolean;
  /** Join with the microphone off. */
  muted?: boolean;
}

/** How a call ended, for a word to the user. */
export type Ending = { tone?: "danger"; message: string } | null;

const BEAT = 15;
/** Relay passwords work for six hours. */
const NETWORK_FOR = 4 * 3_600_000;
const LOUD = 0.02;
/** How often it is asked who speaks: a short word must not fall between two looks. */
const LISTEN = 50;
const SPOKE = 700;

let state: InCall | null = null;
let me = 0;
let key = "";
let peers = new Map<number, { seat: number; peer: Peer }>();
let sent: Sent = { audio: null, camera: null, screen: null };
let network: { value: Network; at: number } | null = null;
let stops: (() => void)[] = [];
let ticks = 0;
let spoke = new Map<number, number>();
/** Goes up with each call begun and ended: what an earlier one still waits for is dropped. */
let current = 0;
let onEnd: (ending: Ending, call: Call | null) => void = () => undefined;

const listeners = new Set<() => void>();
const emit = () => listeners.forEach((listener) => listener());
const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => void listeners.delete(listener);
};

function set(values: Partial<InCall>): void {
  if (!state) return;
  state = { ...state, ...values };
  emit();
}

export const inCall = (): InCall | null => state;
export const useCall = (): InCall | null => useSyncExternalStore(subscribe, inCall);
/** One thing about the call: a component that reads only that is not drawn for the rest. */
export const useOfCall = <T extends string | number | boolean | null>(read: (state: InCall | null) => T): T => useSyncExternalStore(subscribe, () => read(state));

/** Hear how calls end. */
export function onCallEnd(listener: typeof onEnd): () => void {
  onEnd = listener;
  return () => void (onEnd = () => undefined);
}

const ask = <T>(method: string, options: CallOptions = {}): Promise<T> => rpc<T>("discuss.call", method, { ...options, ids: state?.call ? [state.call.id] : [] });
const messageOf = (error: unknown) => (error instanceof Error ? error.message : String(error));

// ------------------------------------------------------------------ joining and leaving
/** Join the call of a room, or begin one. Errors are for the user. */
export async function start(room: number, uid: number, { video = false, ring = true, muted = false }: StartOptions = {}): Promise<void> {
  if (state) {
    if (state.room === room) return set({ size: "large" });
    await leave();
  }
  const mine = ++current;
  me = uid;
  key = crypto.randomUUID();
  state = {
    phase: "joining", room, call: null, seat: 0, mic: !muted, camera: video, sharing: false, picture: null, screen: null, people: {}, speaking: [], since: null,
    size: video ? "large" : "small", offline: false, trouble: null, speaker: remembered().speaker,
  };
  emit();
  let trouble: string | null = null;
  const [audio, camera] = await Promise.all([
    openMic().catch((error: unknown) => void (trouble = t("{microphone} The others cannot hear you.", { microphone: whyNot(error, "microphone") }))),
    video ? openCamera().catch((error: unknown) => void (trouble ??= whyNot(error, "camera"))) : undefined,
  ]);
  if (mine !== current) return [audio, camera].forEach((track) => track?.stop());
  sent = { audio: audio ?? null, camera: camera ?? null, screen: null };
  if (audio) audio.enabled = !muted;
  watch(sent.audio, "audio");
  watch(sent.camera, "camera");
  set({ trouble, mic: Boolean(audio) && !muted, camera: Boolean(camera), picture: camera ?? null });
  try {
    await follow();
    if (mine !== current) return;
    await join(video, ring);
    if (mine !== current) return;
    begin();
  } catch (error) {
    if (mine === current) finish(null);
    throw error;
  }
}

/** Follow this page's own channel, before anybody can write to it. */
function follow(): Promise<void> {
  const channel = `discuss.call:${me}:${key}`;
  return new Promise((done, failed) => {
    const timer = setTimeout(() => failed(new Error(t("The live connection to the server is missing. Try again in a moment."))), 10_000);
    const given = bus.whenFollowing(channel, () => {
      clearTimeout(timer);
      done();
    });
    stops.push(bus.subscribe(channel, private_), given, () => clearTimeout(timer));
  });
}

async function join(video: boolean, ring: boolean): Promise<void> {
  const mine = current;
  const room = state?.room;
  const answer = await rpc<{ call: Call; seat: number } & Network>("discuss.room", "join_call", { ids: [room as number], kwargs: { key, video, ring } });
  const { call, seat, ...found } = answer;
  if (mine !== current) return void rpc("discuss.call", "leave", { ids: [call.id], args: [key] }).catch(() => undefined);
  network = { value: found, at: Date.now() };
  set({ phase: "in", seat, offline: false });
  take(call);
}

function begin(): void {
  ticks = 0;
  const second = setInterval(() => void everySecond(), 1_000);
  const listen = setInterval(hearWho, LISTEN);
  const back = bus.onReturn(() => {
    void beat();
    peers.forEach(({ peer }) => peer.hurry());
  });
  const online = () => {
    void beat();
    peers.forEach(({ peer }) => peer.hurry());
  };
  // closing the page hangs up; going on to another page of the browser asks first
  const gone = () => {
    if (state?.call) void ask("leave", { args: [key], keepalive: true }).catch(() => undefined);
  };
  const sure = (event: BeforeUnloadEvent) => event.preventDefault();
  window.addEventListener("online", online);
  window.addEventListener("pagehide", gone);
  window.addEventListener("beforeunload", sure);
  let awake: WakeLockSentinel | undefined;
  let over = false;
  const stayAwake = () => {
    if (document.hidden) return;
    navigator.wakeLock?.request("screen").then((lock) => (over ? void lock.release() : void (awake = lock)), () => undefined);
  };
  stayAwake();
  document.addEventListener("visibilitychange", stayAwake);
  stops.push(back, () => {
    over = true;
    clearInterval(second);
    clearInterval(listen);
    window.removeEventListener("online", online);
    window.removeEventListener("pagehide", gone);
    window.removeEventListener("beforeunload", sure);
    document.removeEventListener("visibilitychange", stayAwake);
    void awake?.release().catch(() => undefined);
  });
}

/** Hang up. */
export async function leave(): Promise<void> {
  const call = state?.call;
  const page = key;
  finish(null);
  if (call) await rpc("discuss.call", "leave", { ids: [call.id], args: [page] }).catch(() => undefined);
}

function finish(ending: Ending): void {
  if (!state) return;
  const { call } = state;
  current += 1;
  stops.splice(0).forEach((stop) => stop());
  peers.forEach(({ peer }) => peer.close());
  peers = new Map();
  spoke = new Map();
  for (const track of Object.values(sent) as (MediaStreamTrack | null)[]) track?.stop();
  sent = { audio: null, camera: null, screen: null };
  network = null;
  state = null;
  emit();
  onEnd(ending, call);
}

// ------------------------------------------------------------------ news
/** News of a call, from its room. */
export function heard(call: Call): void {
  if (state?.call?.id === call.id) take(call);
}

function take(call: Call): void {
  if (!state || (state.call && call.version < state.call.version)) return;
  if (!isLive(call)) {
    const declined = call.people.some((person) => person.state === "declined");
    finish(call.state === "missed" ? { message: declined ? t("The call was declined.") : t("Nobody answered.") } : null);
    return;
  }
  const mine = call.people.find((person) => person.id === me);
  if (mine?.state === "joined" && mine.seat !== state.seat) return finish({ message: t("The call goes on on your other device.") });
  if (mine?.state !== "joined") return void rejoin();
  const since = call.seconds === null ? null : (state.since ?? Date.now() - 1_000 * call.seconds);
  // somebody else shares now, or the server took it back
  if (state.sharing && state.call?.sharing === me && call.sharing !== me) dropScreen();
  set({ call, since });
  const others = joined(call).filter((person) => person.id !== me);
  for (const [id, { seat, peer }] of peers) {
    if (others.some((person) => person.id === id && person.seat === seat)) continue;
    peer.close();
    peers.delete(id);
  }
  for (const person of others) meet(person.id, person.seat ?? 0);
  showPeople();
}

/** The connection to this seat of a person, made when there is none. */
function meet(id: number, seat: number): Peer {
  const known = peers.get(id);
  if (known && known.seat >= seat) return known.peer;
  known?.peer.close();
  const call = state?.call?.id;
  const peer = new Peer(
    {
      offers: (state?.seat ?? 0) > seat,
      network: freshNetwork,
      send: (signal) => rpc("discuss.call", "signal", { ids: [call as number], args: [key, id, seat, signal] }),
      onChange: showPeople,
    },
    sent,
    { mic: Boolean(state?.mic), camera: Boolean(state?.camera) },
  );
  peers.set(id, { seat, peer });
  peer.start();
  return peer;
}

async function freshNetwork(): Promise<Network> {
  if (!network || Date.now() - network.at > NETWORK_FOR) network = { value: await rpc<Network>("discuss.call", "network"), at: Date.now() };
  return network.value;
}

const showPeople = () => set({ people: Object.fromEntries([...peers].map(([id, { peer }]) => [id, peer.view])) });

/** What comes on this page's own channel. */
function private_(message: BusMessage): void {
  const said = message.payload as { id: number; from: number; seat: number; data: Signal };
  if (message.type === "discuss.call/moved") {
    if (state?.call?.id === said.id) finish({ message: t("The call goes on on your other device.") });
  } else if (message.type === "discuss.call/signal" && state?.call?.id === said.id) {
    const known = peers.get(said.from);
    if (known && known.seat > said.seat) return; // of a page that left
    void meet(said.from, said.seat).take(said.data);
  }
}

async function beat(): Promise<void> {
  const mine = current;
  if (!state?.call) return;
  try {
    const call = await ask<Call>("stay", { args: [key] });
    if (mine !== current) return;
    if (state?.offline) set({ offline: false });
    take(call);
  } catch (error) {
    if (mine !== current) return;
    if (error instanceof RpcError && error.type === "AccessError") void rejoin();
    else set({ offline: true });
  }
}

let rejoining = false;
/** The server took this page for gone: come back while the same call goes on. */
async function rejoin(): Promise<void> {
  if (rejoining || !state?.call) return;
  rejoining = true;
  const mine = current;
  const { room, call } = state;
  try {
    const now = await rpc<{ call: Call | null }>("discuss.room", "room_info", { ids: [room] });
    if (mine !== current) return;
    if (now.call?.id !== call.id) return finish({ message: t("The call has ended.") });
    peers.forEach(({ peer }) => peer.close());
    peers = new Map();
    state = { ...state, call: null };
    await join(call.video, false);
  } catch (error) {
    if (mine !== current) return;
    if (error instanceof RpcError && error.status < 500) finish({ tone: "danger", message: messageOf(error) });
    else set({ offline: true, call });
  } finally {
    rejoining = false;
  }
}

async function everySecond(): Promise<void> {
  ticks += 1;
  // while the server is not heard, sooner: the first answer brings everybody back
  if (ticks % (state?.offline ? 5 : BEAT) === 0) void beat();
  await Promise.all([...peers.values()].map(({ peer }) => peer.second(peers.size)));
}

// ------------------------------------------------------------------ who is speaking
let meter: { track: MediaStreamTrack; read: () => number; stop: () => void } | null = null;

/** Reads how loud a microphone is, 0 to 1. */
export function loudnessOf(track: MediaStreamTrack): { read: () => number; stop: () => void } {
  const context = new AudioContext();
  const analyser = context.createAnalyser();
  analyser.fftSize = 2048; // about as long as the time between two looks
  context.createMediaStreamSource(new MediaStream([track])).connect(analyser);
  const values = new Float32Array(analyser.fftSize);
  return {
    read: () => {
      analyser.getFloatTimeDomainData(values);
      return Math.sqrt(values.reduce((sum, value) => sum + value * value, 0) / values.length);
    },
    stop: () => void context.close().catch(() => undefined),
  };
}

function hearWho(): void {
  if (!state) return;
  const now = Date.now();
  if (meter && meter.track !== sent.audio) {
    meter.stop();
    meter = null;
  }
  if (!meter && sent.audio) {
    const made = { track: sent.audio, ...loudnessOf(sent.audio) };
    meter = made;
    stops.push(() => {
      made.stop();
      if (meter === made) meter = null;
    });
  }
  if (state.mic && (meter?.read() ?? 0) > LOUD) spoke.set(me, now);
  for (const [id, { peer }] of peers) if (peer.view.mic && peer.loudness() > LOUD) spoke.set(id, now);
  const speaking = [...spoke].filter(([, at]) => now - at < SPOKE).map(([id]) => id).sort((a, b) => a - b);
  if (speaking.join() !== state.speaking.join()) set({ speaking });
}

// ------------------------------------------------------------------ what the user turns on and off
const tellAll = () => peers.forEach(({ peer }) => peer.say({ mic: Boolean(state?.mic), camera: Boolean(state?.camera) }));

function swap(place: keyof Sent, track: MediaStreamTrack | null): void {
  sent[place]?.stop();
  sent = { ...sent, [place]: track };
  if (track) watch(track, place);
  peers.forEach(({ peer }) => peer.use(place, track));
}

/** A device that is pulled out, or a screen the browser's own control stops. */
function watch(track: MediaStreamTrack | null, place: keyof Sent): void {
  track?.addEventListener("ended", () => {
    if (sent[place] !== track) return;
    if (place === "screen") return void stopSharing();
    if (place === "camera") {
      swap("camera", null);
      set({ camera: false, picture: null, trouble: "The camera was disconnected." });
      return tellAll();
    }
    // another microphone, if there is one
    openMic().then(
      (other) => {
        if (sent.audio !== track || !state) return other.stop();
        other.enabled = state.mic;
        swap("audio", other);
      },
      (error: unknown) => set({ trouble: `${whyNot(error, "microphone")} The others cannot hear you.` }),
    );
  });
}

export async function toggleMic(): Promise<void> {
  if (!state) return;
  if (!sent.audio) {
    const mine = current;
    try {
      const track = await openMic();
      if (mine !== current) return track.stop();
      swap("audio", track);
      set({ mic: true, trouble: null });
    } catch (error) {
      return set({ trouble: whyNot(error, "microphone") });
    }
  } else {
    const mic = !state.mic;
    sent.audio.enabled = mic;
    set({ mic });
  }
  tellAll();
}

export async function toggleCamera(): Promise<void> {
  if (!state) return;
  if (state.camera) {
    swap("camera", null); // its light goes out
    set({ camera: false, picture: null });
  } else {
    const mine = current;
    try {
      const track = await openCamera();
      if (mine !== current || !state || state.camera) return track.stop();
      swap("camera", track);
      set({ camera: true, picture: track, trouble: null });
    } catch (error) {
      return set({ trouble: whyNot(error, "camera") });
    }
  }
  tellAll();
}

/** Show a screen, window or tab to the others. */
export async function share(): Promise<void> {
  if (!state?.call || state.sharing) return;
  const mine = current;
  let track: MediaStreamTrack;
  try {
    track = await openScreen();
  } catch (error) {
    // closing the browser's question is an answer
    if (!(error instanceof Error && error.name === "NotAllowedError")) set({ trouble: whyNot(error, "screen") });
    return;
  }
  if (mine !== current) return track.stop();
  try {
    await ask("share", { args: [key, true] });
  } catch (error) {
    track.stop();
    return set({ trouble: messageOf(error) });
  }
  if (mine !== current) return track.stop();
  if (track.readyState === "ended") return void (await ask("share", { args: [key, false] }).catch(() => undefined));
  swap("screen", track);
  set({ sharing: true, screen: track });
}

function dropScreen(): void {
  swap("screen", null);
  set({ sharing: false, screen: null });
}

export async function stopSharing(): Promise<void> {
  if (!state?.sharing) return;
  dropScreen();
  await ask("share", { args: [key, false] }).catch(() => undefined);
}

export async function choose(choice: Choice): Promise<void> {
  remember(choice);
  const mine = current;
  if (!state) return;
  if (choice.speaker !== undefined) set({ speaker: choice.speaker });
  try {
    if (choice.mic !== undefined) {
      const track = await openMic(choice.mic);
      if (mine !== current) return track.stop();
      track.enabled = state.mic;
      swap("audio", track);
    }
    if (choice.camera !== undefined && state.camera) {
      const track = await openCamera(choice.camera);
      if (mine !== current) return track.stop();
      swap("camera", track);
      set({ picture: track });
    }
    set({ trouble: null });
  } catch (error) {
    if (mine === current) set({ trouble: whyNot(error, choice.mic !== undefined ? "microphone" : "camera") });
  }
}

export const ringPeople = (ids: number[]): Promise<unknown> => ask("ring", { args: [key, ids] });
export const resize = (size: InCall["size"]): void => set({ size });
export const forgetTrouble = (): void => set({ trouble: null });
