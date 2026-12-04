// SPDX-License-Identifier: Apache-2.0
/** The logged-in user: session info, login and logout (`/web/session/*`). */

import { createContext, type ReactNode, useContext } from "react";
import { call, connection, jsonRequest, RpcError } from "./rpc";

/** The colour scheme of the web client; `system` follows the device. */
export type Theme = "system" | "light" | "dark";

export interface SessionInfo {
  uid: number;
  name: string;
  login: string;
  email: string | null;
  theme: Theme;
  lang: string | null;
  tz: string | null;
  db: string | null;
  is_admin: boolean;
  company_id: number | null;
  allowed_companies: { id: number; name: string }[];
  csrf_token: string;
  server_version: string;
  registry_sequence: number;
  modules: string[];
  /** Prebuilt widget modules of installed addons (ARCHITECTURE §10). */
  assets: string[];
}

export function applySession(info: SessionInfo): void {
  connection.csrfToken = info.csrf_token;
  connection.database = info.db;
  connection.context = {
    lang: info.lang ?? "en_US",
    tz: info.tz ?? "UTC",
    uid: info.uid,
    ...(info.company_id ? { allowed_company_ids: [info.company_id] } : {}),
  };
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

export async function login(user: string, password: string, db?: string): Promise<SessionInfo> {
  if (db) connection.database = db;
  const info = await jsonRequest<SessionInfo>("/web/session/login", { login: user, password });
  applySession(info);
  return info;
}

export async function logout(): Promise<void> {
  await jsonRequest("/web/session/logout", {});
  connection.csrfToken = "";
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
  /** With the mail module: how the user hears about new inbox items. */
  notify_by?: "inbox" | "email" | "digest";
}

export function updatePreferences(values: Preferences): Promise<boolean> {
  return call<boolean>("auth.user", "update_preferences", { args: [values] });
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
  if (!state) throw new Error("useSession() outside of a SessionProvider");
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
