// SPDX-License-Identifier: Apache-2.0
import { listDatabases, login, type SessionInfo } from "@modora/core";
import { useEffect, useState } from "react";
import { Logo } from "./icons";

export function Login({ onLogin }: { onLogin: (session: SessionInfo) => void }) {
  const [user, setUser] = useState("");
  const [password, setPassword] = useState("");
  const [databases, setDatabases] = useState<string[]>([]);
  const [database, setDatabase] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    listDatabases().then((names) => {
      setDatabases(names);
      if (names.length) setDatabase(names[0]);
    });
  }, []);
  return (
    <main className="md-login">
      <form
        className="md-login-form"
        aria-label="Log in"
        onSubmit={async (event) => {
          event.preventDefault();
          setBusy(true);
          setError(null);
          try {
            onLogin(await login(user, password, databases.length > 1 ? database : undefined));
          } catch (err) {
            setError(err instanceof Error ? err.message : String(err));
          } finally {
            setBusy(false);
          }
        }}
      >
        <div className="md-login-brand">
          <Logo size={40} />
          <div>
            <h1>Welcome back</h1>
            <p>Sign in to continue to Modora.</p>
          </div>
        </div>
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
          <input className="md-input" name="login" autoComplete="username" value={user} onChange={(e) => setUser(e.target.value)} required />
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
        {error ? (
          <p className="md-error" role="alert">
            {error}
          </p>
        ) : null}
        <button type="submit" className="md-button md-primary md-block" disabled={busy}>
          Log in
        </button>
      </form>
      <p className="md-login-foot">Modora · open-source business applications</p>
    </main>
  );
}
