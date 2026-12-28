// SPDX-License-Identifier: Apache-2.0
/** A call as the server tells it (`discuss.call`, ARCHITECTURE §9.10). */

export interface CallPerson {
  id: number;
  name: string;
  state: "ringing" | "joined" | "left" | "declined" | "missed";
  /** Which page of theirs is in it: counts up with each that joins. */
  seat: number | null;
  /** Who had them rung. */
  by: string | null;
  /** Seconds their devices still ring. */
  left: number | null;
}

export interface Call {
  id: number;
  room_id: number;
  state: "ringing" | "open" | "ended" | "missed";
  /** Counts the changes: older news is dropped. */
  version: number;
  video: boolean;
  /** Nobody is rung: the others join when they like. */
  waits: boolean;
  by: { id: number; name: string } | null;
  /** Since the second person came; null: nobody did yet. */
  seconds: number | null;
  /** Who shares their screen. */
  sharing: number | null;
  people: CallPerson[];
  limit: number;
}

/** What the message of a call says of it. */
export interface CallLine {
  state: Call["state"];
  video: boolean;
  seconds: number | null;
  people: number[];
}

export interface Network {
  servers: RTCIceServer[];
  relay: boolean;
  relay_only: boolean;
  limit: number;
}

export const isLive = (call: Pick<Call, "state"> | null | undefined): boolean => call?.state === "ringing" || call?.state === "open";
export const joined = (call: Call): CallPerson[] => call.people.filter((person) => person.state === "joined");

/** `4:05`, `1:02:09`. */
export function clockOf(seconds: number): string {
  const whole = Math.max(0, Math.floor(seconds));
  const two = (value: number) => String(value).padStart(2, "0");
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor(whole / 60) % 60;
  return hours ? `${hours}:${two(minutes)}:${two(whole % 60)}` : `${minutes}:${two(whole % 60)}`;
}
