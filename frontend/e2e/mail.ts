// SPDX-License-Identifier: Apache-2.0
/** The other end of the mail: reads what the server sent, answers as a mail client does. */
import { createHmac } from "node:crypto";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { type APIRequestContext, expect } from "@playwright/test";

/** The emails the server sent to an address, oldest first. */
export function sentTo(address: string): string[] {
  const folder = join(process.env.MODORA_E2E_DATA as string, "mail");
  if (!existsSync(folder)) return [];
  return readdirSync(folder, { recursive: true, encoding: "utf8" })
    .filter((name) => name.endsWith(".eml"))
    .sort()
    .map((name) => readFileSync(join(folder, name), "utf8").replaceAll("\r\n", "\n"))
    .filter((mail) => new RegExp(`^To:.*${address}`, "im").test(mail));
}

/** The lines of the calendar an invitation carries. */
export function calendarOf(mail: string): string[] {
  const part = mail.slice(mail.search(/^Content-Type: text\/calendar/m));
  const gap = part.indexOf("\n\n");
  const encoding = /^Content-Transfer-Encoding: (\S+)/im.exec(part.slice(0, gap))?.[1]?.toLowerCase();
  let body = part.slice(gap + 2).split("\n--")[0];
  if (encoding === "base64") body = Buffer.from(body, "base64").toString("utf8");
  if (encoding === "quoted-printable") {
    const bytes = body.replaceAll("=\n", "").replace(/=([0-9A-F]{2})/g, (_, hex) => String.fromCharCode(Number.parseInt(hex, 16)));
    body = Buffer.from(bytes, "latin1").toString("utf8");
  }
  return body.replaceAll("\r\n", "\n").replace(/\n[ \t]/g, "").split("\n").filter(Boolean);
}

/** Answer an invitation, the way calendar programs do. */
export async function answer(request: APIRequestContext, invitation: string, from: string, status: "ACCEPTED" | "DECLINED") {
  const lines = calendarOf(invitation);
  const value = (name: string) => lines.find((line) => line.startsWith(`${name}:`) || line.startsWith(`${name};`))?.replace(/^.*?:/, "") ?? "";
  const organizer = lines.find((line) => line.startsWith("ORGANIZER"))?.split("mailto:")[1] ?? "";
  const mail = [
    `From: Guest <${from}>`,
    `To: ${organizer}`,
    `Subject: ${status}`,
    `Message-ID: <${status}-${value("UID")}@client.example>`,
    "MIME-Version: 1.0",
    'Content-Type: text/calendar; method=REPLY; charset="utf-8"',
    "",
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//A mail client//EN",
    "METHOD:REPLY",
    "BEGIN:VEVENT",
    `UID:${value("UID")}`,
    `SEQUENCE:${value("SEQUENCE")}`,
    `ATTENDEE;PARTSTAT=${status}:mailto:${from}`,
    "END:VEVENT",
    "END:VCALENDAR",
    "",
  ].join("\r\n");
  const signature = createHmac("sha256", "e2e-secret").update(mail).digest("hex");
  const response = await request.post("/mail/inbound", {
    headers: { "X-Modora-Signature": `sha256=${signature}`, "Content-Type": "message/rfc822" },
    data: Buffer.from(mail),
  });
  expect(await response.json()).toMatchObject({ action: "reply", model: "agenda.event" });
}
