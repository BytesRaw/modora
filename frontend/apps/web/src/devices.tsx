// SPDX-License-Identifier: Apache-2.0
/** The profile's *Notifications on your devices*: this device on or off, what is sent and how
 * much of it is said, and the list of devices. Each choice counts at once. */

import { t } from "@modora/i18n";
import { call, updatePreferences, useSession } from "@modora/core";
import { Button, Checkbox, Field, Select } from "@modora/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { DEVICES, type Devices, loadDevices, pushSupport, turnOff, turnOn, whereHeldBack, whyDenied } from "./push";

const WHY_NOT = {
  install: t("On iPhone and iPad, notifications need the installed app: open your browser's share menu, choose \"Add to Home Screen\", then open Modora from there."),
  none: t("This browser cannot be told of news while Modora is closed."),
};

export function DevicesSection() {
  const session = useSession();
  const client = useQueryClient();
  const devices = useQuery({ queryKey: DEVICES, queryFn: loadDevices });
  const [status, setStatus] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async (action: () => Promise<unknown>, done = "") => {
    setBusy(true);
    setStatus(null);
    try {
      await action();
      await client.invalidateQueries({ queryKey: DEVICES });
      if (done) setStatus({ ok: true, text: done });
    } catch (error) {
      setStatus({ ok: false, text: error instanceof Error ? error.message : String(error) });
    } finally {
      setBusy(false);
    }
  };
  const found = devices.data;
  if (!found) return null;
  const support = pushSupport();
  const here = found.devices.find((device) => device.here);
  const prefer = (changes: Partial<Devices>, values: Record<string, unknown>) => {
    client.setQueryData(DEVICES, { ...found, ...changes });
    void run(() => updatePreferences(values as never));
  };
  return (
    <section className="md-prefs md-prefs-group" aria-label={t("Notifications on your devices")}>
      <h3>{t("Notifications on your devices")}</h3>
      <div className="md-security-row">
        <div>
          <strong>{t("This device")}</strong>
          <p className="md-muted">{here ? t("On: it tells you also while Modora is closed.") : support === "ready" ? t("Off: turn it on to hear of news while Modora is closed.") : support === "denied" ? whyDenied() : WHY_NOT[support]}</p>
          {here && whereHeldBack() ? <p className="md-muted">{whereHeldBack()}</p> : null}
        </div>
        {here ? (
          <Button disabled={busy} onClick={() => run(turnOff)}>
            {t("Turn off")}
          </Button>
        ) : support === "ready" ? (
          <Button disabled={busy} onClick={() => run(() => turnOn(session, found.key), t("On. The first notification is on its way."))}>
            {t("Turn on")}
          </Button>
        ) : null}
      </div>
      {found.devices.length ? (
        <>
          <fieldset className="md-device-kinds">
            <legend className="md-field-label">{t("Tell me of")}</legend>
            {found.kinds.map((kind) => (
              <Checkbox
                key={kind.name}
                label={kind.label}
                checked={kind.on}
                onChange={(on) => {
                  const kinds = found.kinds.map((one) => (one.name === kind.name ? { ...one, on } : one));
                  prefer({ kinds }, { push_off: kinds.filter((one) => !one.on).map((one) => one.name) });
                }}
              />
            ))}
          </fieldset>
          <Field label={t("A notification says")}>
            <Select value={found.text} options={found.texts} onChange={(text) => text && prefer({ text }, { push_text: text })} />
          </Field>
          <p className="md-muted">{t("None are sent in your quiet hours.")}</p>
          <ul className="md-passkeys" aria-label={t("Devices")}>
            {found.devices.map((device) => (
              <li key={device.id}>
                <span>
                  {device.name}
                  {device.here ? <span className="md-muted"> {t("· this device")}</span> : null}
                </span>
                <Button variant="link" disabled={busy} onClick={() => run(() => call("mail.device", "test", { ids: [device.id] }), t("Sent to {device}.", { device: device.name }))}>
                  {t("Test")}
                </Button>
                <Button variant="link" disabled={busy} onClick={() => run(device.here ? turnOff : () => call("mail.device", "unlink", { ids: [device.id] }), t("Device removed."))}>
                  {t("Remove")}
                </Button>
              </li>
            ))}
          </ul>
        </>
      ) : null}
      {status ? (
        <p className={status.ok ? "md-notice" : "md-error"} role={status.ok ? "status" : "alert"}>
          {status.text}
        </p>
      ) : null}
    </section>
  );
}
