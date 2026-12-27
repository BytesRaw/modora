// SPDX-License-Identifier: Apache-2.0
/**
 * Notifications of this device while Modora is closed (Web Push, ARCHITECTURE §10.4). The server
 * keeps the devices of a user (`mail.device`); the browser keeps its subscription. A
 * subscription belongs to who made it: signing out ends it, another user of the same browser
 * does not inherit it.
 */
import { call, connection, onSignOut, type SessionInfo } from "@modora/core";
import { appWorker, isApple, isInstalled } from "./pwa";

/** Who turned it on in this browser (`<database>:<user>`). */
const OWNER = "modora.push";

export interface Devices {
  key: string;
  text: string;
  texts: { value: string; label: string }[];
  kinds: { name: string; label: string; on: boolean }[];
  devices: { id: number; name: string; here: boolean }[];
}

export const loadDevices = () => call<Devices>("mail.device", "overview");

/** `ready`; `install`: iOS allows it only in the installed app; `denied` by the user in the
 * browser; `none`: not possible here. */
export type PushSupport = "ready" | "install" | "denied" | "none";

export function pushSupport(): PushSupport {
  if (isApple() && !isInstalled()) return "install";
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || typeof Notification === "undefined") return "none";
  return Notification.permission === "denied" ? "denied" : "ready";
}

/** The key of the server as browsers take it. */
export function keyBytes(key: string): Uint8Array<ArrayBuffer> {
  const text = atob(key.replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(text, (letter) => letter.charCodeAt(0));
}

/** The browser and the system, for the list of devices. */
export function deviceName(agent = navigator.userAgent): string {
  const find = (known: [RegExp, string][], other: string) => known.find(([pattern]) => pattern.test(agent))?.[1] ?? other;
  const browser = find([[/Edg/, "Edge"], [/OPR|Opera/, "Opera"], [/Firefox|FxiOS/, "Firefox"], [/Chrome|CriOS/, "Chrome"], [/Safari/, "Safari"]], "Browser");
  const system = find([[/iPhone/, "iPhone"], [/iPad/, "iPad"], [/Android/, "Android"], [/Windows/, "Windows"], [/Mac OS/, "Mac"], [/Linux/, "Linux"]], "");
  return system ? `${browser} on ${system}` : browser;
}

const ownerOf = (session: SessionInfo) => `${connection.database ?? ""}:${session.uid}`;

function owner(value?: string | null): string | null {
  try {
    if (value === null) localStorage.removeItem(OWNER);
    else if (value !== undefined) localStorage.setItem(OWNER, value);
    return localStorage.getItem(OWNER);
  } catch {
    return null;
  }
}

async function subscription(): Promise<PushSubscription | null> {
  if (!("PushManager" in window)) return null;
  return (await (await appWorker())?.pushManager.getSubscription()) ?? null;
}

const register = (made: PushSubscription) => call("mail.device", "register", { args: [made.toJSON(), deviceName()] });

/** Turn notifications on here: asks the user, so call it from a click. */
export async function turnOn(session: SessionInfo, key: string): Promise<void> {
  if ((await Notification.requestPermission()) !== "granted") throw new Error("The browser does not allow notifications for Modora.");
  const worker = await appWorker();
  if (!worker) throw new Error("Notifications need a secure address (https).");
  const old = await worker.pushManager.getSubscription();
  await old?.unsubscribe(); // it may be of another key
  const made = await worker.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(key) });
  try {
    await register(made);
  } catch (error) {
    await made.unsubscribe();
    throw error;
  }
  owner(ownerOf(session));
}

export async function turnOff(): Promise<void> {
  const made = await subscription();
  owner(null);
  if (!made) return;
  await Promise.allSettled([call("mail.device", "unregister", { args: [made.endpoint] }), made.unsubscribe()]);
}

/** Whether this browser is told of the user's news (known once {@link keepDevice} ran). */
let on = false;
export const pushIsOn = () => on;

/** With each new session: tell the server where this browser is reached now; drop what somebody
 * else left. */
export async function keepDevice(session: SessionInfo): Promise<void> {
  if (!session.modules.includes("mail")) return;
  const made = await subscription();
  if (!made) return void (on = false);
  if (owner() !== ownerOf(session)) await turnOff();
  else {
    await register(made);
    on = true;
  }
}

onSignOut(turnOff);
