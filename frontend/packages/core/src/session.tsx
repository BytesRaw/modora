// SPDX-License-Identifier: Apache-2.0
/** The logged-in user: session info, login and logout (`/web/session/*`). */

import { t } from "@modora/i18n";
import { createContext, type ReactNode, useContext } from "react";
import { forgetUser, runSignOut } from "./device";
import { sendWaitingErrors } from "./errors";
import { forgetScreens } from "./memory";
import { call, connection, jsonRequest, RpcError, signedOut } from "./rpc";

/** The colour scheme of the web client; `system` follows the device. */
export type Theme = "system" | "light" | "dark";
/** How much of the wallpaper shows through floating bars and panels. */
export type Glass = "clear" | "tinted";

/** A company the user may work in. */
export interface Company {
  id: number;
  name: string;
  /** Of a branch: the company it belongs to. */
  parent_id: number | null;
  logo: boolean;
}

export interface SessionInfo {
  uid: number;
  name: string;
  login: string;
  email: string | null;
  theme: Theme;
  glass?: Glass;
  lang: string | null;
  tz: string | null;
  /** Whether the user has a time zone; `tz` is UTC without one. */
  tz_known?: boolean;
  db: string | null;
  is_admin: boolean;
  /** With the studio module: whether the user may change screens for everyone. */
  studio?: boolean;
  company_id: number | null;
  allowed_companies: Company[];
  /** The companies the session works with; the first is the current one. */
  company_ids?: number[];
  csrf_token: string;
  server_version: string;
  registry_sequence: number;
  modules: string[];
  /** Prebuilt widget modules of installed addons (ARCHITECTURE §10). */
  assets: string[];
  /** Whether the user signs in with a code from an authenticator app too. */
  totp_enabled?: boolean;
  /** With the mail module: from and until when no banners show (hours of the day). */
  quiet?: [number, number] | null;
}

/** Whether it is a quiet hour for the user now, in their time zone. */
export function isQuiet(session: Pick<SessionInfo, "quiet" | "tz">, now = new Date()): boolean {
  if (!session.quiet) return false;
  const [from, to] = session.quiet;
  const parts = new Intl.DateTimeFormat("en-GB", {
    hour: "2-digit", minute: "2-digit", hourCycle: "h23", timeZone: session.tz ?? undefined,
  }).formatToParts(now);
  const of = (type: string) => Number(parts.find((part) => part.type === type)?.value ?? 0);
  const hour = of("hour") + of("minute") / 60;
  return from < to ? hour >= from && hour < to : hour >= from || hour < to;
}

/** The answer to a password when the user also needs a code from their app. */
export interface SecondFactor {
  second_factor: "totp";
  ticket: string;
}

export function applySession(info: SessionInfo): void {
  signedOut.set(false);
  connection.csrfToken = info.csrf_token;
  connection.database = info.db;
  connection.context = {
    lang: info.lang ?? "en_US",
    tz: info.tz ?? "UTC",
    uid: info.uid,
    ...(info.company_ids?.length
      ? { allowed_company_ids: info.company_ids }
      : info.company_id
        ? { allowed_company_ids: [info.company_id] }
        : {}),
  };
  sendWaitingErrors();
}

/** Choose the companies the session works with (the first is the current one). */
export async function switchCompanies(companyIds: number[]): Promise<SessionInfo> {
  const info = await jsonRequest<SessionInfo>("/web/session/companies", { company_ids: companyIds });
  applySession(info);
  return info;
}

/** The session, or `null` when nobody is logged in. */
export async function loadSession(): Promise<SessionInfo | null> {
  try {
    const info = await jsonRequest<SessionInfo>("/web/session/info", undefined, "GET");
    applySession(info);
    return info;
  } catch (error) {
    if (error instanceof RpcError && (error.status === 401 || error.status === 404)) return null;
    throw error;
  }
}

export async function login(user: string, password: string, db?: string): Promise<SessionInfo | SecondFactor> {
  if (db) connection.database = db;
  const info = await jsonRequest<SessionInfo | SecondFactor>("/web/session/login", { login: user, password });
  if ("uid" in info) applySession(info);
  return info;
}

/** The second sign-in step: the code of the user's authenticator app. */
export async function loginWithCode(ticket: string, code: string): Promise<SessionInfo> {
  const info = await jsonRequest<SessionInfo>("/web/session/totp", { ticket, code });
  applySession(info);
  return info;
}

/** Ask for a password reset email (the answer is the same for unknown logins). */
export function requestReset(user: string): Promise<{ sent: boolean }> {
  return jsonRequest("/web/session/reset", { login: user });
}

/** What an invitation or reset link is for. */
export function tokenInfo(token: string): Promise<{ purpose: "invite" | "reset"; login: string; name: string }> {
  return jsonRequest("/web/session/token", { token });
}

/** Choose the password through an invitation or reset link (works once). */
export function setPasswordWithToken(token: string, password: string): Promise<{ login: string }> {
  return jsonRequest("/web/session/password", { token, password });
}

/** The OpenID Connect providers users may sign in with. */
export function loginProviders(): Promise<{ id: number; name: string }[]> {
  return jsonRequest("/web/session/providers", undefined, "GET");
}

// ---------------------------------------------------------------- passkeys
export function fromBase64Url(text: string): ArrayBuffer {
  const base64 = text.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (text.length % 4)) % 4);
  const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
  return bytes.buffer;
}

export function toBase64Url(buffer: ArrayBuffer | ArrayBufferView): string {
  const bytes = buffer instanceof ArrayBuffer ? new Uint8Array(buffer) : new Uint8Array(buffer.buffer, buffer.byteOffset, buffer.byteLength);
  let text = "";
  for (const byte of bytes) text += String.fromCharCode(byte);
  return btoa(text).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** Whether this browser can use passkeys. */
export function passkeysSupported(): boolean {
  return typeof window !== "undefined" && typeof window.PublicKeyCredential === "function";
}

/** The answer of a passkey to a new challenge: what the sign-in and confirm routes take. */
async function passkeyAnswer(): Promise<{ ticket: string; credential: unknown }> {
  const start = await jsonRequest<{ ticket: string; options: { challenge: string; rpId: string; timeout: number; userVerification: UserVerificationRequirement } }>(
    "/web/session/passkey/challenge",
    {},
  );
  const credential = (await navigator.credentials.get({
    publicKey: { ...start.options, challenge: fromBase64Url(start.options.challenge) },
  })) as PublicKeyCredential | null;
  if (!credential) throw new Error(t("No passkey was chosen."));
  const response = credential.response as AuthenticatorAssertionResponse;
  return {
    ticket: start.ticket,
    credential: {
      id: credential.id,
      type: credential.type,
      response: {
        clientDataJSON: toBase64Url(response.clientDataJSON),
        authenticatorData: toBase64Url(response.authenticatorData),
        signature: toBase64Url(response.signature),
        userHandle: response.userHandle ? toBase64Url(response.userHandle) : null,
      },
    },
  };
}

/** Sign in with a passkey kept by the device or a password manager. */
export async function passkeyLogin(): Promise<SessionInfo> {
  const info = await jsonRequest<SessionInfo>("/web/session/passkey", await passkeyAnswer());
  applySession(info);
  return info;
}

/** Prove again who is signed in: with a passkey, or the password (and the two-factor code). */
export async function confirmSession(proof: "passkey" | { password: string; code?: string }): Promise<void> {
  if (proof === "passkey") await jsonRequest("/web/session/passkey/confirm", await passkeyAnswer());
  else await jsonRequest("/web/session/confirm", proof);
}

/** Create a passkey for the current user on this device. */
export async function registerPasskey(name: string): Promise<{ id: number; name: string }> {
  // the options as the server sends them (base64url strings), converted below
  const begun = await jsonRequest<{ ticket: string; options: any }>("/web/session/passkey/new", {});
  const options = begun.options;
  const credential = (await navigator.credentials.create({
    publicKey: {
      ...options,
      challenge: fromBase64Url(options.challenge),
      user: { ...options.user, id: fromBase64Url(options.user.id) },
      excludeCredentials: options.excludeCredentials.map((item: { type: "public-key"; id: string }) => ({
        ...item,
        id: fromBase64Url(item.id),
      })),
    },
  })) as PublicKeyCredential | null;
  if (!credential) throw new Error(t("No passkey was created."));
  const response = credential.response as AuthenticatorAttestationResponse;
  return jsonRequest("/web/session/passkey/register", {
    ticket: begun.ticket,
    name,
    credential: {
      id: credential.id,
      type: credential.type,
      response: {
        clientDataJSON: toBase64Url(response.clientDataJSON),
        attestationObject: toBase64Url(response.attestationObject),
      },
    },
  });
}

/** End the session; nothing about the user stays on the device. */
export async function logout(): Promise<void> {
  await runSignOut();
  await jsonRequest("/web/session/logout", {});
  connection.csrfToken = "";
  forgetScreens();
  await forgetUser();
}

export async function listDatabases(): Promise<string[]> {
  try {
    return await jsonRequest<string[]>("/web/database/list", undefined, "GET");
  } catch {
    return [];
  }
}

/** Preferences users may change on their own record (`auth.user.update_preferences`). */
export interface Preferences {
  name?: string;
  email?: string | false;
  lang?: string;
  tz?: string;
  theme?: Theme;
  glass?: Glass;
  /** With the mail module: how the user hears about new inbox items. */
  notify_by?: "inbox" | "email" | "digest";
  quiet_from?: number;
  quiet_to?: number;
}

/** Save the user's own preferences. `keepalive`: Firefox and Safari drop the request otherwise
 * when the page is left right after the choice. */
export function updatePreferences(values: Preferences): Promise<boolean> {
  return call<boolean>("auth.user", "update_preferences", { args: [values], keepalive: true });
}

/** Give a user without a time zone that of this browser: PDFs, emails and "today" go by it, as the
 * times on the screen do. One that was chosen stays. Returns the session to start with. */
export async function keepTimeZone(info: SessionInfo): Promise<SessionInfo> {
  if (info.tz_known !== false) return info;
  const tz = new Intl.DateTimeFormat().resolvedOptions().timeZone;
  if (!tz) return info;
  try {
    await updatePreferences({ tz });
  } catch {
    return info; // a zone the server does not know: UTC, as before
  }
  const known = { ...info, tz, tz_known: true };
  applySession(known);
  return known;
}

/** Change the current user's password; the user's other sessions end. */
export function changePassword(oldPassword: string, newPassword: string): Promise<boolean> {
  return call<boolean>("auth.user", "change_password", { args: [oldPassword, newPassword] });
}

interface SessionState {
  info: SessionInfo;
  refresh: () => Promise<void>;
}

const SessionContext = createContext<SessionState | null>(null);

/** Provide the session; `refresh` reloads it (after the user changed their preferences). */
export function SessionProvider({
  value,
  refresh = async () => {},
  children,
}: {
  value: SessionInfo;
  refresh?: () => Promise<void>;
  children: ReactNode;
}) {
  return <SessionContext.Provider value={{ info: value, refresh }}>{children}</SessionContext.Provider>;
}

function useSessionState(): SessionState {
  const state = useContext(SessionContext);
  if (!state) throw new Error(t("useSession() outside of a SessionProvider"));
  return state;
}

export function useSession(): SessionInfo {
  return useSessionState().info;
}

/** Reload the session info from the server. */
export function useRefreshSession(): () => Promise<void> {
  return useSessionState().refresh;
}

// One formatter per time zone: building an Intl formatter costs about 100 times more than
// using one, and views ask for `today` once per row and cell.
const todayFormats = new Map<string, Intl.DateTimeFormat>();

/** Today in the user's time zone, `YYYY-MM-DD` (the `today` of expressions). */
export function today(tz: string | null = null): string {
  const key = tz ?? "";
  let format = todayFormats.get(key);
  if (!format) {
    format = new Intl.DateTimeFormat("en-CA", {
      timeZone: tz ?? undefined,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    });
    todayFormats.set(key, format);
  }
  return format.format(new Date());
}
