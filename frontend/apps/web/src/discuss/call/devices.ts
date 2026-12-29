// SPDX-License-Identifier: Apache-2.0
import { t } from "@modora/i18n";
/** Microphones, cameras and loudspeakers: which to use, remembered in this browser. */

export interface Choice {
  mic?: string;
  camera?: string;
  speaker?: string;
}

const KEY = "modora.call.devices";

export function remembered(): Choice {
  try {
    return (JSON.parse(localStorage.getItem(KEY) ?? "{}") ?? {}) as Choice;
  } catch {
    return {};
  }
}

export function remember(choice: Choice): Choice {
  const all = { ...remembered(), ...choice };
  try {
    localStorage.setItem(KEY, JSON.stringify(all));
  } catch {
    // private browsing: for this page only
  }
  return all;
}

/** Whether this page may use a microphone at all (not on an insecure address). */
export const canCall = (): boolean => typeof RTCPeerConnection !== "undefined" && Boolean(navigator.mediaDevices?.getUserMedia);
export const canShare = (): boolean => typeof navigator.mediaDevices?.getDisplayMedia === "function";
export const canChooseSpeaker = (): boolean => "setSinkId" in HTMLMediaElement.prototype;

const wanted = (id: string | undefined, more: MediaTrackConstraints): MediaTrackConstraints => ({ ...more, ...(id ? { deviceId: { ideal: id } } : {}) });

export async function openMic(id = remembered().mic): Promise<MediaStreamTrack> {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: wanted(id, { echoCancellation: true, noiseSuppression: true, autoGainControl: true }),
  });
  return stream.getAudioTracks()[0];
}

export async function openCamera(id = remembered().camera): Promise<MediaStreamTrack> {
  const stream = await navigator.mediaDevices.getUserMedia({
    video: wanted(id, { width: { ideal: 1280 }, height: { ideal: 720 }, frameRate: { ideal: 30, max: 30 } }),
  });
  const track = stream.getVideoTracks()[0];
  track.contentHint = "motion";
  return track;
}

/** A screen, window or tab the user picks: every pixel of it, not many pictures a second. */
export async function openScreen(): Promise<MediaStreamTrack> {
  const stream = await navigator.mediaDevices.getDisplayMedia({ video: { frameRate: { ideal: 10, max: 15 } }, audio: false });
  const track = stream.getVideoTracks()[0];
  track.contentHint = "text";
  return track;
}

export interface Devices {
  mics: MediaDeviceInfo[];
  cameras: MediaDeviceInfo[];
  speakers: MediaDeviceInfo[];
}

/** What is there. Browsers name the devices only once one may be used. */
export async function listDevices(): Promise<Devices> {
  const all = (await navigator.mediaDevices?.enumerateDevices?.()) ?? [];
  const of = (kind: MediaDeviceKind) => all.filter((device) => device.kind === kind && device.deviceId);
  return { mics: of("audioinput"), cameras: of("videoinput"), speakers: of("audiooutput") };
}

/** Why a device did not open, for the user. */
export function whyNot(error: unknown, device: "microphone" | "camera" | "screen"): string {
  const what = { microphone: t("microphone"), camera: t("camera"), screen: t("screen") }[device];
  const name = error instanceof Error ? error.name : "";
  if (name === "NotAllowedError" || name === "SecurityError") return t("Your browser does not allow Modora to use the {what}. Allow it in the settings of the browser for this site.", { what });
  if (name === "NotFoundError" || name === "OverconstrainedError") return t("No {what} was found on this device.", { what });
  if (name === "NotReadableError" || name === "AbortError") return t("The {what} is used by another program.", { what });
  return `${t("The {what} cannot be used.", { what })}${error instanceof Error && error.message ? ` (${error.message})` : ""}`;
}
