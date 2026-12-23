// SPDX-License-Identifier: Apache-2.0
/** JSON calls to the server: `/rpc/<model>/<method>` and the session routes (ARCHITECTURE §8). */

export class RpcError extends Error {
  readonly type: string;
  readonly status: number;
  /** More than the message, for some types (`ConflictError`: the values the record has now). */
  readonly data: unknown;

  constructor(message: string, type: string, status: number, data?: unknown) {
    super(message);
    this.name = "RpcError";
    this.type = type;
    this.status = status;
    this.data = data;
  }
}

interface Connection {
  csrfToken: string;
  database: string | null;
  context: Record<string, unknown>;
}

/** This page, as the server names it to the others when it changes records. */
export const PAGE = Math.random().toString(36).slice(2) + Date.now().toString(36);

/** Set by the session once the user is known; sent with every call. */
export const connection: Connection = { csrfToken: "", database: null, context: {} };

let confirmIdentity: ((message: string) => Promise<boolean>) | null = null;

/** Set who asks the user to prove who they are when the server wants it before a call (a
 * `ConfirmIdentity` error). It answers whether they did; the call is then sent again. */
export function onConfirmIdentity(ask: ((message: string) => Promise<boolean>) | null): void {
  confirmIdentity = ask;
}

export async function jsonRequest<T = unknown>(
  url: string,
  body?: unknown,
  method: "GET" | "POST" = "POST",
  keepalive = false,
): Promise<T> {
  try {
    return await sendRequest<T>(url, body, method, keepalive);
  } catch (error) {
    if (!(error instanceof RpcError) || error.type !== "ConfirmIdentity" || !confirmIdentity) throw error;
    if (!(await confirmIdentity(error.message))) throw error;
    return sendRequest<T>(url, body, method, keepalive);
  }
}

async function sendRequest<T>(url: string, body: unknown, method: "GET" | "POST", keepalive: boolean): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json", "X-Modora-Client": PAGE };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (connection.csrfToken) headers["X-CSRF-Token"] = connection.csrfToken;
  if (connection.database) headers["X-Modora-Database"] = connection.database;
  const response = await fetch(url, {
    method,
    headers,
    credentials: "same-origin",
    keepalive,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await response.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    throw new RpcError(text || response.statusText, "ServerError", response.status);
  }
  if (!response.ok) {
    const error = (data as { error?: { message?: string; type?: string; data?: unknown } } | null)?.error;
    throw new RpcError(
      error?.message ?? response.statusText,
      error?.type ?? "ServerError",
      response.status,
      error?.data,
    );
  }
  return data as T;
}

export interface CallOptions {
  ids?: (number | string)[];
  args?: unknown[];
  kwargs?: Record<string, unknown>;
  context?: Record<string, unknown>;
  /** Sent even when the page goes away. */
  keepalive?: boolean;
}

/** Call a public method of a model: `call("contact.contact", "search_read", {kwargs})`. */
export function call<T = unknown>(model: string, method: string, options: CallOptions = {}) {
  const body = {
    ids: options.ids ?? [],
    args: options.args ?? [],
    kwargs: options.kwargs ?? {},
    context: { ...connection.context, ...(options.context ?? {}) },
  };
  return jsonRequest<T>(`/rpc/${encodeURIComponent(model)}/${encodeURIComponent(method)}`, body, "POST", options.keepalive);
}

/** POST JSON and save the file the server answers with (exports). */
export async function downloadFile(url: string, body: unknown, fallbackName = "download"): Promise<void> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (connection.csrfToken) headers["X-CSRF-Token"] = connection.csrfToken;
  if (connection.database) headers["X-Modora-Database"] = connection.database;
  const response = await fetch(url, { method: "POST", headers, credentials: "same-origin", body: JSON.stringify(body) });
  if (!response.ok) {
    let message = response.statusText;
    try {
      message = ((await response.json()) as { error?: { message?: string } }).error?.message ?? message;
    } catch {
      /* not JSON */
    }
    throw new RpcError(message, "ServerError", response.status);
  }
  const disposition = response.headers.get("content-disposition") ?? "";
  const match = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
  const name = match ? decodeURIComponent(match[1]) : fallbackName;
  const blob = await response.blob();
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 10_000);
}
