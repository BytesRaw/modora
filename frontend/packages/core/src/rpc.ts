// SPDX-License-Identifier: Apache-2.0
/** JSON calls to the server: `/rpc/<model>/<method>` and the session routes (ARCHITECTURE §8). */

export class RpcError extends Error {
  readonly type: string;
  readonly status: number;

  constructor(message: string, type: string, status: number) {
    super(message);
    this.name = "RpcError";
    this.type = type;
    this.status = status;
  }
}

interface Connection {
  csrfToken: string;
  database: string | null;
  context: Record<string, unknown>;
}

/** Set by the session once the user is known; sent with every call. */
export const connection: Connection = { csrfToken: "", database: null, context: {} };

export async function jsonRequest<T = unknown>(
  url: string,
  body?: unknown,
  method: "GET" | "POST" = "POST",
): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (connection.csrfToken) headers["X-CSRF-Token"] = connection.csrfToken;
  if (connection.database) headers["X-Modora-Database"] = connection.database;
  const response = await fetch(url, {
    method,
    headers,
    credentials: "same-origin",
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
    const error = (data as { error?: { message?: string; type?: string } } | null)?.error;
    throw new RpcError(
      error?.message ?? response.statusText,
      error?.type ?? "ServerError",
      response.status,
    );
  }
  return data as T;
}

export interface CallOptions {
  ids?: (number | string)[];
  args?: unknown[];
  kwargs?: Record<string, unknown>;
  context?: Record<string, unknown>;
}

/** Call a public method of a model: `call("contact.contact", "search_read", {kwargs})`. */
export function call<T = unknown>(model: string, method: string, options: CallOptions = {}) {
  const body = {
    ids: options.ids ?? [],
    args: options.args ?? [],
    kwargs: options.kwargs ?? {},
    context: { ...connection.context, ...(options.context ?? {}) },
  };
  return jsonRequest<T>(`/rpc/${encodeURIComponent(model)}/${encodeURIComponent(method)}`, body);
}
