// SPDX-License-Identifier: Apache-2.0
/**
 * Notifications of this device while Modora is closed (Web Push, ARCHITECTURE §10.4). The server
 * keeps the devices of a user (`mail.device`); the browser keeps its subscription. A
 * subscription belongs to who made it: signing out ends it, another user of the same browser
 * does not inherit it.
 */
import { t } from "@modora/i18n";
import { call, connection, onSignOut, reportClientError, type SessionInfo } from "@modora/core";
import { appWorker, isApple, isInstalled } from "./pwa";
import { readFlag, writeFlag } from "./theme";

/** Who turned it on in this browser (`<database>:<user>`). */
const OWNER = "modora.push";
/** Set when the user did not want it when the app asked. */
const LATER = "modora.push.later";

export interface Devices {
  key: string;
  text: string;
  texts: { value: string; label: string }[];
  kinds: { name: string; label: string; on: boolean }[];
  devices: { id: number; name: string; here: boolean }[];
}

/** The key of {@link loadDevices} in the query cache. */
export const DEVICES = ["profile-devices"];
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
  const browser = find([[/Edg/, t("Edge")], [/OPR|Opera/, t("Opera")], [/Firefox|FxiOS/, t("Firefox")], [/Chrome|CriOS/, t("Chrome")], [/Safari/, t("Safari")]], t("Browser"));
  const system = find([[/iPhone/, "iPhone"], [/iPad/, "iPad"], [/Android/, t("Android")], [/Windows/, t("Windows")], [/Mac OS/, t("Mac")], [/Linux/, t("Linux")]], "");
  return system ? t("{browser} on {system}", { browser, system }) : browser;
}

/** Where a computer holds back what the browser shows: it says nothing of it to the page. */
export function whereHeldBack(agent = navigator.userAgent): string {
  const browser = deviceName(agent).split(" on ")[0];
  if (/Windows/.test(agent))
    return t("Nothing appears? In the settings of Windows, under System, Notifications, turn on notifications and those of {browser} (or Modora, once installed), and turn off \"Do not disturb\".", { browser });
  if (/Mac OS/.test(agent) && !/iPhone|iPad/.test(agent) && !isApple())
    return t("Nothing appears? In the settings of the Mac, under Notifications, allow {browser} (or Modora, once installed), and check that no Focus is on.", { browser });
  return "";
}

/** Whether this browser is told of the user's news (known once {@link keepDevice} ran). */
let on = false;
export const pushIsOn = () => on;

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

const register = (made: PushSubscription) => call<number>("mail.device", "register", { args: [made.toJSON(), deviceName()] });

/** What `step` gives, or an error when the browser does not answer in time. */
function inTime<T>(step: Promise<T>, seconds: number): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const late = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new Error(t("Your browser did not answer. Close Modora, open it again and try once more."))), seconds * 1000);
  });
  return Promise.race([step, late]).finally(() => clearTimeout(timer));
}

/** Turn notifications on here and send the first one, which shows that they arrive. Asks the
 * user, so call it from a click. What goes wrong is in the server's log too: it happens in
 * browsers nobody else sees. */
export async function turnOn(session: SessionInfo, key: string): Promise<void> {
  const allowed = await Notification.requestPermission();
  if (allowed === "denied") throw new Error(whyDenied());
  if (allowed !== "granted") throw new Error(t("Notifications stay off until you allow them."));
  let step = "worker";
  let made: PushSubscription | undefined;
  try {
    const worker = await inTime(appWorker(), 15);
    if (!worker) throw new Error(t("Notifications need a secure address (https)."));
    step = "old subscription";
    const old = await inTime(worker.pushManager.getSubscription(), 15);
    if (old) await inTime(old.unsubscribe(), 15); // it may be of another key
    step = "subscription";
    made = await inTime(worker.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(key) }), 30);
    step = "server";
    const device = await register(made);
    owner(ownerOf(session));
    on = true;
    await call("mail.device", "test", { ids: [device] }).catch(() => undefined); // it is on all the same
  } catch (error) {
    await made?.unsubscribe().catch(() => undefined);
    const said = error instanceof Error ? `${error.name}: ${error.message}` : String(error);
    if (step !== "server") reportClientError("error", new Error(`Notifications were not turned on (${step}): ${said}`));
    throw error;
  }
}

/** Where the user allows again what they refused. */
export const whyDenied = () =>
  isInstalled()
    ? t("Notifications of Modora are not allowed on this device. Allow them in its settings, under Notifications.")
    : t("Your browser does not allow notifications for Modora. Allow them in the settings of the browser for this site.");

/** Whether the installed app asks its user to turn notifications on: they are off, possible,
 * and the user has not said "not now" since signing in. */
export async function offersPush(session: SessionInfo): Promise<boolean> {
  if (!isInstalled() || !session.modules.includes("mail") || pushSupport() !== "ready" || readFlag(LATER)) return false;
  return !(await subscription()) || owner() !== ownerOf(session);
}
export const notNow = () => writeFlag(LATER, true);

export async function turnOff(): Promise<void> {
  const made = await subscription();
  owner(null);
  on = false;
  if (!made) return;
  await Promise.allSettled([call("mail.device", "unregister", { args: [made.endpoint] }), made.unsubscribe()]);
}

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
