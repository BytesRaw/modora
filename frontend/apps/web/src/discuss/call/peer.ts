// SPDX-License-Identifier: Apache-2.0
/**
 * The connection to one other person in a call (ARCHITECTURE §9.10).
 *
 * The page with the higher seat makes every offer (`offers`), so two never cross. An offer has
 * the number of its connection (`run`) and its own (`turn`); an answer and network addresses
 * name them, and what belongs to an earlier one is dropped. There are three places from the
 * start, for sound, camera and screen: what is sent in them is swapped without asking again.
 * A channel between the two carries what each has turned on.
 *
 * A connection that breaks is mended by whoever offers: first by looking for a new way with the
 * same connection, then with a new one. The other side asks for it (`again`).
 */
import { bestLevel, fresh, LEVELS, next, type Quality, type Sample } from "./quality";
import type { Network } from "./types";

/** What two pages tell each other through the server. */
export type Signal =
  | { offer: string; run: number; turn: number }
  | { answer: string; run: number; turn: number }
  | { ice: RTCIceCandidateInit[]; run: number }
  | { again: true; anew: boolean };

export interface Sent {
  audio: MediaStreamTrack | null;
  camera: MediaStreamTrack | null;
  screen: MediaStreamTrack | null;
}

export interface Told {
  mic: boolean;
  camera: boolean;
}

export type Link = "connecting" | "connected" | "lost";

export interface PeerView extends Told {
  link: Link;
  /** Sound or pictures arrive or leave badly. */
  weak: boolean;
  audio: MediaStreamTrack | null;
  video: MediaStreamTrack | null;
  screen: MediaStreamTrack | null;
}

export interface PeerOptions {
  offers: boolean;
  network: () => Promise<Network>;
  /** Hands a signal to the other page; false or an error: it did not arrive. */
  send: (signal: Signal) => Promise<unknown>;
  onChange: () => void;
}

const PLACES = ["audio", "camera", "screen"] as const;
/** Seconds without a connection before it is mended, between two tries, and how many tries
 * go by before a new connection is made. */
const PATIENCE = 4;
const BETWEEN = 6;
/** Seconds more for a connection that was only just begun. */
const FIRST = 4;
const ANEW = 3;
const SOUND_RATE = 40_000;
const SCREEN_RATE = 2_500_000;

export class Peer {
  view: PeerView = { link: "connecting", weak: false, mic: true, camera: false, audio: null, video: null, screen: null };
  private pc: RTCPeerConnection | null = null;
  private channel: RTCDataChannel | null = null;
  private senders: Partial<Record<(typeof PLACES)[number], RTCRtpSender>> = {};
  private run = 0;
  private turn = 0;
  private early: { run: number; ice: RTCIceCandidateInit[] }[] = [];
  private found: RTCIceCandidateInit[] = [];
  private flushing: ReturnType<typeof setTimeout> | undefined;
  /** Signals leave, and are taken, one after the other. */
  private leaving: Promise<unknown> = Promise.resolve();
  private taking: Promise<unknown> = Promise.resolve();
  private without = 0;
  private tries = 0;
  private mended = 0;
  private quality: Quality = fresh(0);
  private applied = -1;
  private counted: { lost: number; got: number } | null = null;
  private closed = false;

  constructor(
    private readonly options: PeerOptions,
    private sent: Sent,
    private told: Told,
  ) {}

  /** Begin: the one who offers does, the other waits for it. */
  start(): void {
    if (this.options.offers) void this.anew();
  }

  close(): void {
    this.closed = true;
    clearTimeout(this.flushing);
    this.drop();
  }

  // ---------------------------------------------------------------- the connection
  private change(view: Partial<PeerView>): void {
    if (this.closed) return;
    this.view = { ...this.view, ...view };
    this.options.onChange();
  }

  private drop(): void {
    const { pc } = this;
    this.pc = null;
    this.channel = null;
    this.senders = {};
    this.found = [];
    if (!pc) return;
    pc.onicecandidate = pc.ontrack = pc.onconnectionstatechange = null;
    pc.close();
  }

  private async make(run: number): Promise<RTCPeerConnection | null> {
    const network = await this.options.network();
    if (this.closed) return null;
    this.drop();
    this.run = run;
    this.without = -FIRST;
    this.applied = -1;
    this.counted = null;
    const pc = new RTCPeerConnection({
      iceServers: network.servers,
      iceTransportPolicy: network.relay_only ? "relay" : "all",
      bundlePolicy: "max-bundle",
    });
    this.pc = pc;
    pc.onicecandidate = ({ candidate }) => {
      if (!candidate?.candidate) return;
      this.found.push(candidate.toJSON());
      this.flushing ??= setTimeout(() => this.flush(), 100);
    };
    pc.onconnectionstatechange = () => this.moved();
    pc.ontrack = ({ transceiver, track }) => {
      const place = PLACES[pc.getTransceivers().indexOf(transceiver)];
      if (place === "audio") this.change({ audio: track });
      else if (place === "camera") this.change({ video: track });
      else if (place === "screen") this.change({ screen: track });
    };
    const channel = pc.createDataChannel("state", { negotiated: true, id: 0 });
    this.channel = channel;
    channel.onopen = () => this.tell();
    channel.onmessage = ({ data }) => {
      try {
        const { mic, camera } = JSON.parse(String(data)) as Told;
        this.change({ mic: Boolean(mic), camera: Boolean(camera) });
      } catch {
        // of another release
      }
    };
    return pc;
  }

  private moved(): void {
    const state = this.pc?.connectionState;
    if (state === "connected") {
      this.without = this.tries = 0;
      this.change({ link: "connected" });
      void this.limit();
    } else if (state === "failed" || state === "disconnected") {
      this.change({ link: "lost" });
      if (state === "failed") this.without = Math.max(this.without, PATIENCE);
    }
  }

  private async anew(): Promise<void> {
    const pc = await this.make(this.run + 1);
    if (!pc) return;
    for (const place of PLACES) {
      const { sender } = pc.addTransceiver(place === "audio" ? "audio" : "video", { direction: "sendrecv" });
      this.senders[place] = sender;
      void sender.replaceTrack(this.sent[place]);
    }
    await this.offer(pc);
  }

  private async offer(pc: RTCPeerConnection, restart = false): Promise<void> {
    const offer = await pc.createOffer({ iceRestart: restart });
    if (pc !== this.pc) return;
    await pc.setLocalDescription(offer);
    this.turn += 1;
    this.send({ offer: offer.sdp ?? "", run: this.run, turn: this.turn });
  }

  private flush(): void {
    this.flushing = undefined;
    const ice = this.found.splice(0);
    if (ice.length) this.send({ ice, run: this.run });
  }

  private send(signal: Signal): void {
    // one that gets lost is made good by the next try
    this.leaving = this.leaving.then(() => (this.closed ? undefined : this.options.send(signal))).catch(() => undefined);
  }

  /** What the other page sent. */
  take(signal: Signal): Promise<unknown> {
    this.taking = this.taking
      .then(() => (this.closed ? undefined : this.taken(signal)))
      .catch((error: unknown) => console.warn("a signal of a call was not used", error));
    return this.taking;
  }

  private async taken(signal: Signal): Promise<void> {
    if ("again" in signal) {
      // both sides notice a break at the same time: one search is enough
      if (this.options.offers && Date.now() - this.mended > 2_000) await this.mend(signal.anew);
    } else if ("offer" in signal) {
      if (this.options.offers || signal.run < this.run) return;
      let { pc } = this;
      const first = !pc || signal.run > this.run;
      if (first) pc = await this.make(signal.run);
      if (!pc) return;
      await pc.setRemoteDescription({ type: "offer", sdp: signal.offer });
      if (first) {
        for (const [i, transceiver] of pc.getTransceivers().entries()) {
          const place = PLACES[i];
          if (!place) break;
          transceiver.direction = "sendrecv";
          this.senders[place] = transceiver.sender;
          await transceiver.sender.replaceTrack(this.sent[place]);
        }
      }
      await this.addEarly(pc);
      const answer = await pc.createAnswer();
      if (pc !== this.pc) return;
      await pc.setLocalDescription(answer);
      this.send({ answer: answer.sdp ?? "", run: signal.run, turn: signal.turn });
    } else if ("answer" in signal) {
      const { pc } = this;
      if (!pc || signal.run !== this.run || signal.turn !== this.turn || pc.signalingState !== "have-local-offer") return;
      await pc.setRemoteDescription({ type: "answer", sdp: signal.answer });
      await this.addEarly(pc);
    } else if (signal.run >= this.run) {
      this.early.push(signal);
      if (this.pc?.remoteDescription) await this.addEarly(this.pc);
    }
  }

  private async addEarly(pc: RTCPeerConnection): Promise<void> {
    const mine = this.early.filter((one) => one.run === this.run);
    this.early = this.early.filter((one) => one.run > this.run);
    for (const { ice } of mine) {
      // one of an earlier search does no harm, but the browser says so
      for (const candidate of ice) await pc.addIceCandidate(candidate).catch(() => undefined);
    }
  }

  /** Look for a new way to the other: `anew`, or after some tries, with a new connection. */
  private async mend(anew = false): Promise<void> {
    this.without = PATIENCE - BETWEEN; // the next try, if this one does not help
    this.tries += 1;
    this.mended = Date.now();
    if (!this.options.offers) {
      this.send({ again: true, anew: this.tries > ANEW });
      return;
    }
    const { pc } = this;
    if (!pc || anew || this.tries > ANEW || pc.signalingState === "closed") {
      this.tries = 0;
      await this.anew();
    } else await this.offer(pc, true);
  }

  /** The network came back, or is another one: do not wait. */
  hurry(): void {
    if (this.view.link !== "connected") this.without = Math.max(this.without, PATIENCE);
  }

  // ---------------------------------------------------------------- what is sent
  use(place: (typeof PLACES)[number], track: MediaStreamTrack | null): void {
    this.sent = { ...this.sent, [place]: track };
    void this.senders[place]?.replaceTrack(track).then(() => this.limit(true), () => undefined);
  }

  say(told: Told): void {
    this.told = told;
    this.tell();
  }

  private tell(): void {
    if (this.channel?.readyState === "open") this.channel.send(JSON.stringify(this.told));
  }

  /** Once a second: mend what is broken, and send as good a picture as gets through. */
  async second(others: number): Promise<void> {
    if (this.closed) return;
    if (this.view.link !== "connected") {
      this.without += 1;
      if (this.without >= PATIENCE) await this.mend();
      return;
    }
    const sample = await this.sample();
    if (this.closed) return;
    this.quality = next(this.quality, sample, bestLevel(others, this.sent.screen !== null));
    if (this.quality.weak !== this.view.weak) this.change({ weak: this.quality.weak });
    await this.limit();
  }

  private async sample(): Promise<Sample | null> {
    const stats = await this.pc?.getStats().catch(() => null);
    if (!stats) return null;
    let [lost, delay, heard, missing, got] = [0, 0, false, 0, 0];
    stats.forEach((entry) => {
      if (entry.type === "remote-inbound-rtp") {
        heard = true;
        lost = Math.max(lost, Number(entry.fractionLost) || 0);
        delay = Math.max(delay, 1_000 * (Number(entry.roundTripTime) || 0));
      } else if (entry.type === "inbound-rtp") {
        missing += Number(entry.packetsLost) || 0;
        got += Number(entry.packetsReceived) || 0;
      }
    });
    const before = this.counted;
    this.counted = { lost: missing, got };
    if (before && got > before.got) {
      heard = true;
      const gone = Math.max(0, missing - before.lost);
      lost = Math.max(lost, gone / (gone + got - before.got));
    }
    return heard ? { lost, delay } : null;
  }

  private async limit(again = false): Promise<void> {
    const { level } = this.quality;
    if (level === this.applied && !again) return;
    this.applied = level;
    const { smaller, fps, rate } = LEVELS[level];
    await Promise.all([
      this.set("audio", { maxBitrate: SOUND_RATE, priority: "high", networkPriority: "high" }),
      this.set("camera", { active: rate > 0, scaleResolutionDownBy: smaller, maxFramerate: fps, priority: "low", ...(rate ? { maxBitrate: rate } : {}) }),
      // every pixel of a screen, rather than many pictures
      this.set("screen", { maxBitrate: SCREEN_RATE, maxFramerate: level > 2 ? 3 : 10, priority: "medium" }, "maintain-resolution"),
    ]);
  }

  private async set(place: (typeof PLACES)[number], values: RTCRtpEncodingParameters & { maxFramerate?: number }, prefer?: RTCDegradationPreference): Promise<void> {
    const sender = this.senders[place];
    if (!sender) return;
    const parameters = sender.getParameters();
    if (!parameters.encodings?.length) return; // nothing was agreed yet
    Object.assign(parameters.encodings[0], values);
    if (prefer) parameters.degradationPreference = prefer;
    await sender.setParameters(parameters).catch(() => undefined);
  }

  /** How loud the other is, 0 to 1. */
  loudness(): number {
    const receiver = this.pc?.getTransceivers()[0]?.receiver;
    const source = receiver?.getSynchronizationSources?.()[0];
    return source?.audioLevel ?? 0;
  }
}
