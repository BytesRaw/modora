// SPDX-License-Identifier: Apache-2.0
/** The sign-in page: password (then a code when two-factor sign-in is on), passkeys, sign-in
 * providers, a forgotten-password request, and choosing a password from an invitation or reset
 * link (`/web/login?token=…`). */
import { rich, t } from "@modora/i18n";
import {
  listDatabases,
  login,
  loginProviders,
  loginWithCode,
  passkeyLogin,
  passkeysSupported,
  requestReset,
  type SessionInfo,
  setPasswordWithToken,
  tokenInfo,
} from "@modora/core";
import { type FormEvent, type ReactNode, useEffect, useState } from "react";
import { Button, Field, GlassPanel, Logo, Select, TextInput } from "@modora/ui";

type Mode = "login" | "code" | "forgot" | "sent" | "token";

const message = (error: unknown) => (error instanceof Error ? error.message : String(error));

export function Login({ onLogin }: { onLogin: (session: SessionInfo) => void }) {
  const params = new URLSearchParams(window.location.search);
  const token = params.get("token");
  const [mode, setMode] = useState<Mode>(token ? "token" : "login");
  const [user, setUser] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [code, setCode] = useState("");
  const [ticket, setTicket] = useState("");
  const [link, setLink] = useState<{ purpose: string; login: string; name: string } | null>(null);
  const [databases, setDatabases] = useState<string[]>([]);
  const [database, setDatabase] = useState("");
  const [providers, setProviders] = useState<{ id: number; name: string }[]>([]);
  const [error, setError] = useState<string | null>(params.get("error"));
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    listDatabases().then((names) => {
      setDatabases(names);
      if (names.length) setDatabase(names[0]);
    });
    loginProviders().then(setProviders, () => setProviders([]));
  }, []);
  useEffect(() => {
    if (!token) return;
    tokenInfo(token).then(
      (info) => {
        setLink(info);
        setUser(info.login);
      },
      (err) => setError(message(err)),
    );
  }, [token]);

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  };
  const signIn = async (loginName: string, secret: string) => {
    const result = await login(loginName, secret, databases.length > 1 ? database : undefined);
    if ("uid" in result) {
      onLogin(result);
    } else {
      setTicket(result.ticket);
      setCode("");
      setMode("code");
    }
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (mode === "login") run(() => signIn(user, password));
    else if (mode === "code") run(async () => onLogin(await loginWithCode(ticket, code)));
    else if (mode === "forgot")
      run(async () => {
        await requestReset(user);
        setMode("sent");
      });
    else if (mode === "token" && token)
      run(async () => {
        if (password !== confirm) throw new Error(t("The passwords do not match."));
        const { login: loginName } = await setPasswordWithToken(token, password);
        window.history.replaceState(null, "", "/web");
        await signIn(loginName, password);
      });
  };

  const heading: Record<Mode, [string, string]> = {
    login: [t("Welcome back"), t("Sign in to continue to Modora.")],
    code: [t("Two-factor sign-in"), t("Enter the code your authenticator app shows.")],
    forgot: [t("Forgot your password?"), t("We will email you a link to choose a new one.")],
    sent: [t("Check your email"), t("If the account exists, a link to reset its password is on its way.")],
    token: [
      link?.purpose === "invite" ? t("Welcome") : t("Choose a new password"),
      link ? t("{link}, choose the password of {login}.", { link: link.name, login: link.login }) : t("Checking the link…"),
    ],
  };
  const [title, subtitle] = heading[mode];

  let fields: ReactNode = null;
  if (mode === "login") {
    fields = (
      <>
        {databases.length > 1 ? (
          <Field label={t("Database")}>
            <Select value={database} options={databases.map((name) => ({ value: name, label: name }))} onChange={(next) => setDatabase(next ?? "")} />
          </Field>
        ) : null}
        <Field label={t("Login")}>
          <TextInput name="login" autoComplete="username webauthn" value={user} onChange={(e) => setUser(e.target.value)} required />
        </Field>
        <Field label={t("Password")}>
          <TextInput name="password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
        </Field>
      </>
    );
  } else if (mode === "code") {
    fields = (
      <Field label={t("Authentication code")}>
        <TextInput
          name="code"
          inputMode="numeric"
          autoComplete="one-time-code"
          pattern="[0-9 ]{6,7}"
          value={code}
          autoFocus
          onChange={(e) => setCode(e.target.value)}
          required
        />
      </Field>
    );
  } else if (mode === "forgot") {
    fields = (
      <Field label={t("Login or email")}>
        <TextInput name="login" autoComplete="username" value={user} onChange={(e) => setUser(e.target.value)} required />
      </Field>
    );
  } else if (mode === "token" && link) {
    fields = (
      <>
        <Field label={t("New password")}>
          <TextInput type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
        </Field>
        <Field label={t("Confirm password")}>
          <TextInput type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} required />
        </Field>
      </>
    );
  }

  const submitLabel: Record<Mode, string | null> = {
    login: t("Log in"),
    code: t("Verify"),
    forgot: t("Send the link"),
    sent: null,
    token: link ? t("Set password and sign in") : null,
  };
  const label = submitLabel[mode];

  return (
    <main className="md-login">
      <GlassPanel as="form" className="md-login-form" aria-label={mode === "login" ? t("Log in") : title} onSubmit={submit}>
        <div className="md-login-brand">
          <Logo size={44} />
          <div>
            <h1>{title}</h1>
            <p>{subtitle}</p>
          </div>
        </div>
        {fields}
        {error ? (
          <p className="md-error" role="alert">
            {error}
          </p>
        ) : null}
        {label ? (
          <Button type="submit" variant="primary" block loading={busy}>
            {label}
          </Button>
        ) : null}
        {mode === "login" ? (
          <div className="md-login-alt">
            {passkeysSupported() ? (
              <Button block disabled={busy} onClick={() => run(async () => onLogin(await passkeyLogin()))}>
                {t("Sign in with a passkey")}
              </Button>
            ) : null}
            {providers.map((provider) => (
              <a key={provider.id} className="md-btn md-btn-plain md-btn-block" href={`/auth/oidc/${provider.id}/start`}>
                {rich("Sign in with {provider}", { provider: provider.name })}
              </a>
            ))}
            <Button variant="link" onClick={() => setMode("forgot")}>
              {t("Forgot your password?")}
            </Button>
          </div>
        ) : (
          <Button
            variant="link"
            onClick={() => {
              window.history.replaceState(null, "", "/web");
              setError(null);
              setMode("login");
            }}
          >
            {t("Back to sign in")}
          </Button>
        )}
      </GlassPanel>
      <p className="md-login-foot">{t("Modora · open-source business applications")}</p>
    </main>
  );
}
