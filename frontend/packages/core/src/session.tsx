// SPDX-License-Identifier: Apache-2.0
/** The logged-in user: session info, login and logout (`/web/session/*`). */

import { createContext, type ReactNode, useContext } from "react";
import { connection, jsonRequest, RpcError } from "./rpc";

export interface SessionInfo {
  uid: number;
  name: string;
  login: string;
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

const SessionContext = createContext<SessionInfo | null>(null);

export function SessionProvider({ value, children }: { value: SessionInfo; children: ReactNode }) {
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionInfo {
  const session = useContext(SessionContext);
  if (!session) throw new Error("useSession() outside of a SessionProvider");
  return session;
}

/** Today in the user's time zone, `YYYY-MM-DD` (the `today` of expressions). */
export function today(tz: string | null = null): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: tz ?? undefined,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date());
  return parts;
}
