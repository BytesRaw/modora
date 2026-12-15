// SPDX-License-Identifier: Apache-2.0
/** The user's profile: name, email, language, timezone, theme and password. */

import {
  call,
  changePassword,
  type Glass,
  type Preferences,
  type Theme,
  passkeysSupported,
  registerPasskey,
  updatePreferences,
  useRefreshSession,
  useSession,
} from "@modora/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { Avatar } from "./avatar";
import { CloseIcon, MonitorIcon, MoonIcon, SunIcon } from "./icons";
import { applyGlass, applyTheme } from "./theme";

const THEMES: { value: Theme; label: string; Icon: () => ReturnType<typeof SunIcon> }[] = [
  { value: "system", label: "System", Icon: MonitorIcon },
  { value: "light", label: "Light", Icon: SunIcon },
  { value: "dark", label: "Dark", Icon: MoonIcon },
];

const GLASSES: { value: Glass; label: string }[] = [
  { value: "clear", label: "Clear" },
  { value: "tinted", label: "Tinted" },
];

function timezones(current: string): string[] {
  const intl = Intl as { supportedValuesOf?: (key: string) => string[] };
  const zones = new Set(["UTC", ...(intl.supportedValuesOf?.("timeZone") ?? [])]);
  zones.add(current);
  return [...zones];
}

type NotifyBy = "inbox" | "email" | "digest";
const NOTIFY_CHOICES: [NotifyBy, string][] = [
  ["inbox", "In the app"],
  ["email", "By email"],
  ["digest", "Daily digest"],
];

const message = (error: unknown) => (error instanceof Error ? error.message : String(error));

export function ProfileDialog({ onClose }: { onClose: () => void }) {
  const session = useSession();
  const refresh = useRefreshSession();
  const client = useQueryClient();
  const dialog = useRef<HTMLDialogElement>(null);
  const initialTheme = session.theme ?? "system";
  const initialGlass: Glass = session.glass ?? "clear";
  const [values, setValues] = useState({
    name: session.name,
    email: session.email ?? "",
    lang: session.lang ?? "en_US",
    tz: session.tz ?? "UTC",
    theme: initialTheme,
    glass: initialGlass,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const langs = useQuery({
    queryKey: ["profile-langs"],
    queryFn: () =>
      call<{ code: string; name: string }[]>("sys.lang", "search_read", {
        kwargs: { domain: [["active", "=", true]], fields: ["code", "name"] },
      }),
    staleTime: Number.POSITIVE_INFINITY,
  });
  const zones = useMemo(() => timezones(values.tz), [values.tz]);
  const hasMail = session.modules.includes("mail");
  const notify = useQuery({
    queryKey: ["profile-notify", session.uid],
    queryFn: async () => {
      const [row] = await call<{ notify_by: string | false }[]>("auth.user", "read", {
        ids: [session.uid],
        kwargs: { fields: ["notify_by"] },
      });
      return (row?.notify_by || "inbox") as NotifyBy;
    },
    enabled: hasMail,
  });
  const [notifyBy, setNotifyBy] = useState<NotifyBy | null>(null);

  useEffect(() => {
    const element = dialog.current;
    if (!element || element.open) return;
    if (typeof element.showModal === "function") element.showModal();
    else element.setAttribute("open", "");
  }, []);

  const close = () => {
    applyTheme(initialTheme); // drop a theme and glass previewed but not saved
    applyGlass(initialGlass);
    onClose();
  };
  const set = <K extends keyof typeof values>(key: K, value: (typeof values)[K]) =>
    setValues((prev) => ({ ...prev, [key]: value }));

  const save = async (event: FormEvent) => {
    event.preventDefault();
    const changes: Preferences = {};
    if (values.name.trim() !== session.name) changes.name = values.name.trim();
    if (values.email.trim() !== (session.email ?? "")) changes.email = values.email.trim() || false;
    if (values.lang !== (session.lang ?? "en_US")) changes.lang = values.lang;
    if (values.tz !== (session.tz ?? "UTC")) changes.tz = values.tz;
    if (values.theme !== initialTheme) changes.theme = values.theme;
    if (values.glass !== initialGlass) changes.glass = values.glass;
    if (notifyBy && notifyBy !== notify.data) changes.notify_by = notifyBy;
    setBusy(true);
    setError(null);
    try {
      if (Object.keys(changes).length) {
        await updatePreferences(changes);
        await refresh();
        if (changes.lang || changes.tz) await client.invalidateQueries();
        else if (changes.notify_by) await client.invalidateQueries({ queryKey: ["profile-notify"] });
      }
      onClose();
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <dialog
      ref={dialog}
      className="md-dialog"
      aria-labelledby="md-profile-title"
      onCancel={(event) => {
        event.preventDefault();
        close();
      }}
    >
      <div className="md-dialog-head">
        <Avatar name={values.name || session.name} size="lg" />
        <div>
          <h2 id="md-profile-title">My profile</h2>
          <span className="md-muted">{session.login}</span>
        </div>
        <button type="button" className="md-icon-button" aria-label="Close" onClick={close}>
          <CloseIcon />
        </button>
      </div>
      <form className="md-dialog-body" onSubmit={save} aria-label="Preferences">
        <section className="md-settings">
          <h3>Account</h3>
          <label className="md-field">
            <span>Name</span>
            <input className="md-input" value={values.name} required onChange={(e) => set("name", e.target.value)} />
          </label>
          <label className="md-field">
            <span>Email</span>
            <input
              className="md-input"
              type="email"
              autoComplete="email"
              value={values.email}
              onChange={(e) => set("email", e.target.value)}
            />
          </label>
        </section>
        <section className="md-settings">
          <h3>Preferences</h3>
          <div className="md-field-row">
            <label className="md-field">
              <span>Language</span>
              <select className="md-input" value={values.lang} onChange={(e) => set("lang", e.target.value)}>
                {(langs.data ?? [{ code: values.lang, name: values.lang }]).map((lang) => (
                  <option key={lang.code} value={lang.code}>
                    {lang.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="md-field">
              <span>Timezone</span>
              <select className="md-input" value={values.tz} onChange={(e) => set("tz", e.target.value)}>
                {zones.map((zone) => (
                  <option key={zone}>{zone}</option>
                ))}
              </select>
            </label>
          </div>
          {hasMail ? (
            <label className="md-field">
              <span>Notifications</span>
              <select
                className="md-input"
                value={notifyBy ?? notify.data ?? "inbox"}
                onChange={(e) => setNotifyBy(e.target.value as NotifyBy)}
              >
                {NOTIFY_CHOICES.map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          <fieldset className="md-theme-picker">
            <legend>Theme</legend>
            {THEMES.map(({ value, label, Icon }) => (
              <label key={value} className="md-theme-option" data-theme-option={value}>
                <input
                  type="radio"
                  name="theme"
                  value={value}
                  checked={values.theme === value}
                  onChange={() => {
                    set("theme", value);
                    applyTheme(value); // preview
                  }}
                />
                <span className="md-theme-swatch" aria-hidden="true" />
                <span className="md-theme-label">
                  <Icon /> {label}
                </span>
              </label>
            ))}
          </fieldset>
          <fieldset className="md-theme-picker">
            <legend>Glass</legend>
            {GLASSES.map(({ value, label }) => (
              <label key={value} className="md-theme-option" data-glass-option={value}>
                <input
                  type="radio"
                  name="glass"
                  value={value}
                  checked={values.glass === value}
                  onChange={() => {
                    set("glass", value);
                    applyGlass(value); // preview
                  }}
                />
                <span className="md-theme-label">{label}</span>
              </label>
            ))}
          </fieldset>
        </section>
        {error ? (
          <p className="md-error" role="alert">
            {error}
          </p>
        ) : null}
        <div className="md-dialog-actions">
          <button type="button" className="md-button" onClick={close}>
            Cancel
          </button>
          <button type="submit" className="md-button md-primary" disabled={busy}>
            Save
          </button>
        </div>
      </form>
      <PasswordForm />
      <SecuritySection />
    </dialog>
  );
}

function PasswordForm() {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [status, setStatus] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (next !== confirm) {
      setStatus({ ok: false, text: "The new passwords do not match." });
      return;
    }
    setBusy(true);
    setStatus(null);
    try {
      await changePassword(current, next);
      setCurrent("");
      setNext("");
      setConfirm("");
      setStatus({ ok: true, text: "Password changed. Your other sessions were logged out." });
    } catch (err) {
      setStatus({ ok: false, text: message(err) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="md-dialog-body md-settings" onSubmit={submit} aria-label="Change password">
      <h3>Password</h3>
      <label className="md-field">
        <span>Current password</span>
        <input
          className="md-input"
          type="password"
          autoComplete="current-password"
          value={current}
          required
          onChange={(e) => setCurrent(e.target.value)}
        />
      </label>
      <div className="md-field-row">
        <label className="md-field">
          <span>New password</span>
          <input
            className="md-input"
            type="password"
            autoComplete="new-password"
            value={next}
            required
            onChange={(e) => setNext(e.target.value)}
          />
        </label>
        <label className="md-field">
          <span>Confirm new password</span>
          <input
            className="md-input"
            type="password"
            autoComplete="new-password"
            value={confirm}
            required
            onChange={(e) => setConfirm(e.target.value)}
          />
        </label>
      </div>
      {status ? (
        <p className={status.ok ? "md-notice" : "md-error"} role={status.ok ? "status" : "alert"}>
          {status.text}
        </p>
      ) : null}
      <div className="md-dialog-actions">
        <button type="submit" className="md-button" disabled={busy}>
          Change password
        </button>
      </div>
    </form>
  );
}

function SecuritySection() {
  const session = useSession();
  const refresh = useRefreshSession();
  const client = useQueryClient();
  const [setup, setSetup] = useState<{ secret: string; uri: string } | null>(null);
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [disabling, setDisabling] = useState(false);
  const [status, setStatus] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const passkeys = useQuery({
    queryKey: ["profile-passkeys", session.uid],
    queryFn: () =>
      call<{ id: number; name: string; last_used: string | false }[]>("auth.passkey", "search_read", {
        kwargs: { domain: [["user_id", "=", session.uid]], fields: ["name", "last_used"] },
      }),
  });
  const run = async (action: () => Promise<string>) => {
    setBusy(true);
    setStatus(null);
    try {
      setStatus({ ok: true, text: await action() });
    } catch (err) {
      setStatus({ ok: false, text: message(err) });
    } finally {
      setBusy(false);
    }
  };
  const enabled = Boolean(session.totp_enabled);
  return (
    <section className="md-dialog-body md-settings" aria-label="Sign-in security">
      <h3>Sign-in security</h3>
      <div className="md-security-row">
        <div>
          <strong>Two-factor sign-in</strong>
          <p className="md-muted">{enabled ? "On: signing in asks for a code from your authenticator app." : "Off: add a code from an authenticator app to your password."}</p>
        </div>
        {!enabled && !setup ? (
          <button
            type="button"
            className="md-button"
            disabled={busy}
            onClick={() => run(async () => {
              setSetup(await call<{ secret: string; uri: string }>("auth.user", "totp_begin"));
              return "Add this key to your authenticator app, then enter the code it shows.";
            })}
          >
            Turn on
          </button>
        ) : null}
        {enabled && !disabling ? (
          <button type="button" className="md-button" onClick={() => setDisabling(true)}>
            Turn off
          </button>
        ) : null}
      </div>
      {setup ? (
        <form
          className="md-totp-setup"
          aria-label="Two-factor setup"
          onSubmit={(event) => {
            event.preventDefault();
            run(async () => {
              await call("auth.user", "totp_enable", { args: [code] });
              setSetup(null);
              setCode("");
              await refresh();
              return "Two-factor sign-in is on.";
            });
          }}
        >
          <label className="md-field">
            <span>Setup key</span>
            <code className="md-totp-secret" data-testid="totp-secret">
              {setup.secret.replace(/(.{4})/g, "$1 ").trim()}
            </code>
          </label>
          <a className="md-link" href={setup.uri}>
            Open in an authenticator app
          </a>
          <label className="md-field">
            <span>Code from the app</span>
            <input className="md-input" inputMode="numeric" autoComplete="one-time-code" value={code} required onChange={(e) => setCode(e.target.value)} />
          </label>
          <button type="submit" className="md-button md-primary" disabled={busy}>
            Verify and turn on
          </button>
        </form>
      ) : null}
      {disabling ? (
        <form
          className="md-totp-setup"
          aria-label="Turn off two-factor sign-in"
          onSubmit={(event) => {
            event.preventDefault();
            run(async () => {
              await call("auth.user", "totp_disable", { args: [password] });
              setDisabling(false);
              setPassword("");
              await refresh();
              return "Two-factor sign-in is off.";
            });
          }}
        >
          <label className="md-field">
            <span>Password</span>
            <input className="md-input" type="password" autoComplete="current-password" value={password} required onChange={(e) => setPassword(e.target.value)} />
          </label>
          <button type="submit" className="md-button" disabled={busy}>
            Turn off
          </button>
        </form>
      ) : null}
      <div className="md-security-row">
        <div>
          <strong>Passkeys</strong>
          <p className="md-muted">Sign in with your fingerprint, face or device PIN instead of a password.</p>
        </div>
        {passkeysSupported() ? (
          <button
            type="button"
            className="md-button"
            disabled={busy}
            onClick={() => run(async () => {
              await registerPasskey(navigator.platform ? `Passkey (${navigator.platform})` : "Passkey");
              await client.invalidateQueries({ queryKey: ["profile-passkeys"] });
              return "Passkey added.";
            })}
          >
            Add a passkey
          </button>
        ) : null}
      </div>
      {passkeys.data?.length ? (
        <ul className="md-passkeys" aria-label="Passkeys">
          {passkeys.data.map((key) => (
            <li key={key.id}>
              <span>{key.name}</span>
              <span className="md-muted">{key.last_used ? `Last used ${key.last_used}` : "Not used yet"}</span>
              <button
                type="button"
                className="md-link"
                onClick={() => run(async () => {
                  await call("auth.passkey", "unlink", { ids: [key.id] });
                  await client.invalidateQueries({ queryKey: ["profile-passkeys"] });
                  return "Passkey removed.";
                })}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {status ? (
        <p className={status.ok ? "md-notice" : "md-error"} role={status.ok ? "status" : "alert"}>
          {status.text}
        </p>
      ) : null}
    </section>
  );
}
