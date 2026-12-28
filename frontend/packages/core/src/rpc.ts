// SPDX-License-Identifier: Apache-2.0
/** JSON calls to the server: `/rpc/<model>/<method>`, `/rpc` for several reads at once, and the
 * session routes (ARCHITECTURE §8). */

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

/** Whether the server said that this page's session has ended: in the answer to a call, or by
 * refusing the bus (for `useSyncExternalStore`). */
export const signedOut = {
  value: false,
  listeners: new Set<() => void>(),
  subscribe: (listener: () => void): (() => void) => {
    signedOut.listeners.add(listener);
    return () => void signedOut.listeners.delete(listener);
  },
  get: (): boolean => signedOut.value,
  set(value: boolean): void {
    if (value === signedOut.value) return;
    signedOut.value = value;
    for (const listener of [...signedOut.listeners]) listener();
  },
};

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
  const send = () => sendRequest<T>(url, body, method, keepalive);
  return confirmed(send(), send);
}

/** The answer of a request, sent again (`again`) once the user has proved who they are when the
 * server wants that first. */
async function confirmed<T>(answer: Promise<T>, again: () => Promise<T>): Promise<T> {
  try {
    return await answer;
  } catch (error) {
    if (!(error instanceof RpcError) || error.type !== "ConfirmIdentity" || !confirmIdentity) throw error;
    if (!(await confirmIdentity(error.message))) throw error;
    return again();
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
    if (response.status === 401 && url.startsWith("/rpc")) signedOut.set(true);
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
  /** One of several reads a page makes at the same time: those of one moment share requests,
   * which costs the server far less. Only for methods that read (`@api.readonly`). */
  together?: boolean;
}

interface CallBody {
  ids: (number | string)[];
  args: unknown[];
  kwargs: Record<string, unknown>;
  context: Record<string, unknown>;
}

interface Waiting {
  model: string;
  method: string;
  body: CallBody;
  resolve: (value: any) => void;
  reject: (error: unknown) => void;
}

type Answer = { result: unknown } | { error: { message: string; type: string; status: number; data?: unknown } };

/** The most calls in one request: the server runs them one after the other, so more of them
 * would keep the first waiting for the last. */
export const MOST_TOGETHER = 5;

let queue: Waiting[] = [];

const addressOf = (model: string, method: string) => `/rpc/${encodeURIComponent(model)}/${encodeURIComponent(method)}`;

function join<T>(model: string, method: string, body: CallBody): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    if (!queue.length) setTimeout(flush, 0);
    queue.push({ model, method, body, resolve, reject });
  });
}

/** Send the calls that wait, in as few requests as they need, spread evenly. */
function flush(): void {
  const calls = queue;
  queue = [];
  const requests = Math.ceil(calls.length / MOST_TOGETHER);
  for (let n = 0; n < requests; n++) void sendTogether(calls.filter((_, at) => at % requests === n));
}

async function sendTogether(calls: Waiting[]): Promise<void> {
  const alone = ({ model, method, body, resolve, reject }: Waiting) =>
    sendRequest(addressOf(model, method), body, "POST", false).then(resolve, reject);
  if (calls.length === 1) return alone(calls[0]);
  let answers: Answer[];
  try {
    answers = await sendRequest<Answer[]>("/rpc", { calls: calls.map(({ model, method, body }) => ({ model, method, ...body })) }, "POST", false);
  } catch (error) {
    // one of them broke the request: the others are not to blame, and reads can be sent again
    if (error instanceof RpcError && error.status === 500) await Promise.all(calls.map(alone));
    else for (const { reject } of calls) reject(error);
    return;
  }
  calls.forEach(({ resolve, reject }, at) => {
    const answer = answers[at];
    if ("error" in answer) reject(new RpcError(answer.error.message, answer.error.type, answer.error.status, answer.error.data));
    else resolve(answer.result);
  });
}

/** Call a public method of a model: `call("contact.contact", "search_read", {kwargs})`. */
export function call<T = unknown>(model: string, method: string, options: CallOptions = {}) {
  const body = {
    ids: options.ids ?? [],
    args: options.args ?? [],
    kwargs: options.kwargs ?? {},
    context: { ...connection.context, ...(options.context ?? {}) },
  };
  const url = addressOf(model, method);
  if (options.together) return confirmed(join<T>(model, method, body), () => sendRequest<T>(url, body, "POST", false));
  return jsonRequest<T>(url, body, "POST", options.keepalive);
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
