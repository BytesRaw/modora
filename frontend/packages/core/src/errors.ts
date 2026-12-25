// SPDX-License-Identifier: Apache-2.0
/**
 * Errors of the browser sent to the server log (`POST /web/client/error`, logger
 * `modora.client`), so problems seen only in the client are found with the server's own.
 * Requests the server refused are logged there already and are not sent again. Each message
 * is sent once per page, and at most {@link MAX_REPORTS} in all. The server takes them from
 * signed-in users only, so what happens while a page starts waits until the session is there.
 */

import { connection, jsonRequest, RpcError } from "./rpc";

export const MAX_REPORTS = 20;
const sent = new Set<string>();
const waiting: Record<string, string>[] = [];

export type ClientErrorKind = "error" | "rejection" | "render";

function describe(error: unknown): { message: string; stack: string } {
  if (error instanceof Error) return { message: `${error.name}: ${error.message}`, stack: error.stack ?? "" };
  if (typeof error === "string") return { message: error, stack: "" };
  try {
    return { message: JSON.stringify(error) ?? String(error), stack: "" };
  } catch {
    return { message: String(error), stack: "" };
  }
}

/** Send `error` to the server log (once a user is signed in, see {@link sendWaitingErrors};
 * never throws). */
export function reportClientError(kind: ClientErrorKind, error: unknown, extra = ""): void {
  if (error instanceof RpcError) return; // the server logged it when it answered
  if (sent.size >= MAX_REPORTS) return;
  const { message, stack } = describe(error);
  // a note of the browser, not an error: sizes that changed while it told of others come next frame
  if (message.startsWith("ResizeObserver loop")) return;
  if (!message || sent.has(message)) return;
  sent.add(message);
  waiting.push({
    kind,
    message,
    url: window.location.pathname + window.location.search,
    stack: [stack, extra].filter(Boolean).join("\n"),
  });
  sendWaitingErrors();
}

/** Send what was reported before the session was known (which calls this). */
export function sendWaitingErrors(): void {
  if (!connection.csrfToken) return;
  for (const report of waiting.splice(0)) {
    jsonRequest("/web/client/error", report).catch(() => {
      /* the report is best effort: a failing server must not loop */
    });
  }
}

/** Report uncaught errors and unhandled promise rejections of the page. */
export function installErrorReporting(): void {
  window.addEventListener("error", (event) => {
    // resource load errors (an image, a script) carry no error object: not ours to report
    if (event.error !== undefined && event.error !== null) reportClientError("error", event.error);
    else if (event.message) reportClientError("error", event.message, `${event.filename}:${event.lineno}`);
  });
  window.addEventListener("unhandledrejection", (event) => reportClientError("rejection", event.reason));
}
