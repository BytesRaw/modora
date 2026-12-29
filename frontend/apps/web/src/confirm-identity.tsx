// SPDX-License-Identifier: Apache-2.0
/** Asks the user to prove who they are when the server wants it before a call: with the
 * password (and the two-factor code of who has one) or a passkey. The call then goes on. */

import { t } from "@modora/i18n";
import { confirmSession, onConfirmIdentity, passkeysSupported, useSession } from "@modora/core";
import { Button, Dialog, Field, TextInput } from "@modora/ui";
import { type FormEvent, useEffect, useState } from "react";

interface Asked {
  message: string;
  answer: (confirmed: boolean) => void;
}

export function ConfirmIdentity() {
  const session = useSession();
  // calls that ask while the dialog is open share its answer
  const [asked, setAsked] = useState<Asked[]>([]);
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    onConfirmIdentity((message) => new Promise((answer) => setAsked((others) => [...others, { message, answer }])));
    return () => onConfirmIdentity(null);
  }, []);
  if (!asked.length) return null;

  const close = (confirmed: boolean) => {
    for (const one of asked) one.answer(confirmed);
    setAsked([]);
    setPassword("");
    setCode("");
    setError(null);
  };
  const prove = async (proof: Parameters<typeof confirmSession>[0]) => {
    setBusy(true);
    setError(null);
    try {
      await confirmSession(proof);
      close(true);
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : String(problem));
    } finally {
      setBusy(false);
    }
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    void prove({ password, code });
  };
  return (
    <Dialog open onOpenChange={(open) => !open && close(false)} title={t("Sign in again")} size="sm">
      <form className="md-confirm-identity" onSubmit={submit}>
        <p>{asked[0].message}</p>
        <Field label={t("Password of {login}", { login: session.login })}>
          <TextInput type="password" autoComplete="current-password" value={password} autoFocus required onChange={(event) => setPassword(event.target.value)} />
        </Field>
        {session.totp_enabled ? (
          <Field label={t("Authentication code")}>
            <TextInput inputMode="numeric" autoComplete="one-time-code" value={code} required onChange={(event) => setCode(event.target.value)} />
          </Field>
        ) : null}
        {error ? (
          <p className="md-error" role="alert">
            {error}
          </p>
        ) : null}
        <Button type="submit" variant="primary" block loading={busy}>
          {t("Continue")}
        </Button>
        {passkeysSupported() ? (
          <Button block disabled={busy} onClick={() => void prove("passkey")}>
            {t("Use a passkey")}
          </Button>
        ) : null}
      </form>
    </Dialog>
  );
}
