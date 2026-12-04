// SPDX-License-Identifier: Apache-2.0
/** The sign-in page: password (then a code when two-factor sign-in is on), passkeys, sign-in
 * providers, a forgotten-password request, and choosing a password from an invitation or reset
 * link (`/web/login?token=…`). */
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
import { Logo } from "./icons";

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
        if (password !== confirm) throw new Error("The passwords do not match.");
        const { login: loginName } = await setPasswordWithToken(token, password);
        window.history.replaceState(null, "", "/web");
        await signIn(loginName, password);
      });
  };

  const heading: Record<Mode, [string, string]> = {
    login: ["Welcome back", "Sign in to continue to Modora."],
    code: ["Two-factor sign-in", "Enter the code your authenticator app shows."],
    forgot: ["Forgot your password?", "We will email you a link to choose a new one."],
    sent: ["Check your email", "If the account exists, a link to reset its password is on its way."],
    token: [
      link?.purpose === "invite" ? "Welcome" : "Choose a new password",
      link ? `${link.name}, choose the password of ${link.login}.` : "Checking the link…",
    ],
  };
  const [title, subtitle] = heading[mode];

  let fields: ReactNode = null;
  if (mode === "login") {
    fields = (
      <>
        {databases.length > 1 ? (
          <label>
            Database
            <select className="md-input" value={database} onChange={(e) => setDatabase(e.target.value)}>
              {databases.map((name) => (
                <option key={name}>{name}</option>
              ))}
            </select>
          </label>
        ) : null}
        <label>
          Login
          <input className="md-input" name="login" autoComplete="username webauthn" value={user} onChange={(e) => setUser(e.target.value)} required />
        </label>
        <label>
          Password
          <input
            className="md-input"
            name="password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
        </label>
      </>
    );
  } else if (mode === "code") {
    fields = (
      <label>
        Authentication code
        <input
          className="md-input"
          name="code"
          inputMode="numeric"
          autoComplete="one-time-code"
          pattern="[0-9 ]{6,7}"
          value={code}
          autoFocus
          onChange={(e) => setCode(e.target.value)}
          required
        />
      </label>
    );
  } else if (mode === "forgot") {
    fields = (
      <label>
        Login or email
        <input className="md-input" name="login" autoComplete="username" value={user} onChange={(e) => setUser(e.target.value)} required />
      </label>
    );
  } else if (mode === "token" && link) {
    fields = (
      <>
        <label>
          New password
          <input className="md-input" type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
        </label>
        <label>
          Confirm password
          <input className="md-input" type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} required />
        </label>
      </>
    );
  }
  const submitLabel: Record<Mode, string | null> = {
    login: "Log in",
    code: "Verify",
    forgot: "Send the link",
    sent: null,
    token: link ? "Set password and sign in" : null,
  };
  const label = submitLabel[mode];

  return (
    <main className="md-login">
      <form className="md-login-form" aria-label={mode === "login" ? "Log in" : title} onSubmit={submit}>
        <div className="md-login-brand">
          <Logo size={40} />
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
          <button type="submit" className="md-button md-primary md-block" disabled={busy}>
            {label}
          </button>
        ) : null}
        {mode === "login" ? (
          <div className="md-login-alt">
            {passkeysSupported() ? (
              <button type="button" className="md-button md-block" disabled={busy} onClick={() => run(async () => onLogin(await passkeyLogin()))}>
                Sign in with a passkey
              </button>
            ) : null}
            {providers.map((provider) => (
              <a key={provider.id} className="md-button md-block" href={`/auth/oidc/${provider.id}/start`}>
                Sign in with {provider.name}
              </a>
            ))}
            <button type="button" className="md-link" onClick={() => setMode("forgot")}>
              Forgot your password?
            </button>
          </div>
        ) : (
          <button
            type="button"
            className="md-link"
            onClick={() => {
              window.history.replaceState(null, "", "/web");
              setError(null);
              setMode("login");
            }}
          >
            Back to sign in
          </button>
        )}
      </form>
      <p className="md-login-foot">Modora · open-source business applications</p>
    </main>
  );
}
