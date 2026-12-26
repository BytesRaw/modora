// SPDX-License-Identifier: Apache-2.0
/** Reads of one moment share requests (`call(..., { together: true })`). */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { call, MOST_TOGETHER, onConfirmIdentity, RpcError } from "../src/rpc";

interface Sent {
  url: string;
  body: any;
}

let sent: Sent[] = [];
let answer: (request: Sent) => [number, unknown];

beforeEach(() => {
  sent = [];
  // each call answers with its method's name; `bad` is refused
  const of = (method: string) => (method === "bad" ? { error: { type: "AccessError", message: "No", status: 403 } } : { result: method });
  answer = ({ url, body }) => (url === "/rpc" ? [200, body.calls.map((one: { method: string }) => of(one.method))] : [200, url.split("/").at(-1)]);
  vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
    const request = { url, body: JSON.parse(String(init.body)) };
    sent.push(request);
    const [status, data] = answer(request);
    return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });
  });
});
afterEach(() => {
  onConfirmIdentity(null);
  vi.unstubAllGlobals();
});

const read = (method: string, options = {}) => call<string>("x.order", method, { together: true, ...options });

describe("calls together", () => {
  it("share a request, and each gets its own answer", async () => {
    const [a, bad, b] = await Promise.allSettled([read("a", { ids: [1], context: { lang: "fr" } }), read("bad"), read("b")]);
    expect(sent).toHaveLength(1);
    expect(sent[0].body.calls[0]).toEqual({ model: "x.order", method: "a", ids: [1], args: [], kwargs: {}, context: { lang: "fr" } });
    expect([a, b].map((one) => one.status === "fulfilled" && one.value)).toEqual(["a", "b"]);
    expect(bad).toMatchObject({ status: "rejected", reason: { name: "RpcError", type: "AccessError", status: 403, message: "No" } });
  });

  it("goes alone when nothing else is asked, and leaves other calls alone", async () => {
    expect(await read("a")).toBe("a");
    await Promise.all([read("a"), call("x.order", "write")]);
    expect(sent.map(({ url }) => url)).toEqual(["/rpc/x.order/a", "/rpc/x.order/write", "/rpc/x.order/a"]);
  });

  it("is spread evenly over requests when there are many", async () => {
    const names = Array.from({ length: MOST_TOGETHER * 2 + 1 }, (_, n) => `m${n}`);
    expect(await Promise.all(names.map((name) => read(name)))).toEqual(names);
    expect(sent.map(({ body }) => body.calls.length)).toEqual([4, 4, 3]);
  });

  it("asks one by one when a call broke the request", async () => {
    answer = ({ url }) => (url === "/rpc" || url.endsWith("/worst") ? [500, { error: { type: "ServerError", message: "Broken" } }] : [200, "fine"]);
    const [fine, worst] = await Promise.allSettled([read("a"), read("worst")]);
    expect(fine).toEqual({ status: "fulfilled", value: "fine" });
    expect(worst).toMatchObject({ status: "rejected", reason: { status: 500 } });
  });

  it("tells every call when the session has ended", async () => {
    answer = () => [401, { error: { type: "Unauthorized", message: "Authentication required" } }];
    const found = await Promise.allSettled([read("a"), read("b")]);
    expect(found.map((one) => one.status === "rejected" && (one.reason as RpcError).status)).toEqual([401, 401]);
    expect(sent).toHaveLength(1);
  });

  it("asks who the user is for the call that needs it, and sends that one again", async () => {
    answer = ({ url, body }) =>
      url === "/rpc" ? [200, body.calls.map((one: { method: string }) => (one.method === "secret" ? { error: { type: "ConfirmIdentity", message: "Who?", status: 403 } } : { result: 1 }))] : [200, "shown"];
    const ask = vi.fn(async () => true);
    onConfirmIdentity(ask);
    expect(await Promise.all([read("a"), read("secret")])).toEqual([1, "shown"]);
    expect(ask).toHaveBeenCalledTimes(1);
  });
});
