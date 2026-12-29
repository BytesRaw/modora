// SPDX-License-Identifier: Apache-2.0
/** *Will calls connect?* in Settings: this browser calls itself through the relay, and through
 * nothing else, so what works here works from any network that reaches the relay. */
import { t } from "@modora/i18n";
import { call as rpc } from "@modora/core";
import type { FieldProps } from "@modora/fields";
import { AlertIcon, Button, CheckCircleIcon } from "@modora/ui";
import { useState } from "react";
import { errorText } from "../store";
import type { Network } from "./types";

export interface Verdict {
  good: boolean;
  text: string;
}

const list = (urls: string | string[]) => (Array.isArray(urls) ? urls : [urls]);

/** What is wrong with one address of a relay; null: nothing. */
async function relayTrouble(server: RTCIceServer, url: string, seconds: number): Promise<string | null> {
  const config: RTCConfiguration = { iceServers: [{ ...server, urls: [url] }], iceTransportPolicy: "relay" };
  const [one, two] = [new RTCPeerConnection(config), new RTCPeerConnection(config)];
  let refused: string | null = null;
  let found = false;
  try {
    const through = new Promise<true>((done) => {
      const channel = one.createDataChannel("check", { negotiated: true, id: 0 });
      const other = two.createDataChannel("check", { negotiated: true, id: 0 });
      channel.onopen = () => channel.send("there");
      other.onmessage = () => done(true);
    });
    let ready = false;
    const early: [RTCPeerConnection, RTCIceCandidate][] = [];
    const add = (to: RTCPeerConnection, candidate: RTCIceCandidate) => void to.addIceCandidate(candidate).catch(() => undefined);
    for (const [from, to] of [[one, two], [two, one]]) {
      from.onicecandidate = ({ candidate }) => {
        if (!candidate?.candidate) return;
        found = true;
        if (ready) add(to, candidate);
        else early.push([to, candidate]);
      };
      from.onicecandidateerror = (event) => {
        if ([401, 403, 441].includes(event.errorCode)) refused = t("refuses the name or password");
      };
    }
    await one.setLocalDescription(await one.createOffer());
    await two.setRemoteDescription(one.localDescription as RTCSessionDescription);
    await two.setLocalDescription(await two.createAnswer());
    await one.setRemoteDescription(two.localDescription as RTCSessionDescription);
    ready = true;
    for (const [to, candidate] of early) add(to, candidate);
    let timer: ReturnType<typeof setTimeout> | undefined;
    const late = new Promise<false>((done) => (timer = setTimeout(() => done(false), 1_000 * seconds)));
    const works = await Promise.race([through, late]).finally(() => clearTimeout(timer));
    if (works) return null;
    return refused ?? (found ? t("answers, but lets nothing through (are its relay ports open?)") : "cannot be reached");
  } finally {
    one.close();
    two.close();
  }
}

/** Whether calls will connect with the saved settings, as seen from this browser. */
export async function checkCalls(seconds = 8): Promise<Verdict[]> {
  if (typeof RTCPeerConnection === "undefined") return [{ good: false, text: t("This browser cannot make calls.") }];
  const network = await rpc<Network>("discuss.call", "network");
  const relays = network.servers.flatMap((server) => list(server.urls).filter((url) => /^turn/i.test(url)).map((url) => ({ server, url })));
  if (!relays.length) return [{ good: false, text: t("No relay is set. Calls connect between devices in one network; between others often not.") }];
  return Promise.all(
    relays.map(async ({ server, url }) => {
      const trouble = await relayTrouble(server, url, seconds).catch((error: unknown) => `cannot be used: ${errorText(error)}`);
      return trouble ? { good: false, text: `${url} ${trouble}.` } : { good: true, text: t("{url} works.", { url }) };
    }),
  );
}

export function CallCheck(_: FieldProps) {
  const [busy, setBusy] = useState(false);
  const [verdicts, setVerdicts] = useState<Verdict[] | null>(null);
  const check = async () => {
    setBusy(true);
    setVerdicts(null);
    setVerdicts(await checkCalls().catch((error: unknown) => [{ good: false, text: errorText(error) }]));
    setBusy(false);
  };
  return (
    <div className="md-call-check">
      <Button size="sm" loading={busy} onClick={() => void check()}>
        {t("Check the saved settings")}
      </Button>
      <ul role="status" aria-label={t("Will calls connect?")}>
        {verdicts?.map((verdict) => (
          <li key={verdict.text} data-good={verdict.good || undefined}>
            {verdict.good ? <CheckCircleIcon size={16} /> : <AlertIcon size={16} />} {verdict.text}
          </li>
        ))}
      </ul>
    </div>
  );
}
