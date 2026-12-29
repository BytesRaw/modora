// SPDX-License-Identifier: Apache-2.0
/** The user's profile: name, email, language, timezone, theme and password. */

import { t } from "@modora/i18n";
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
import { Button, Dialog, Field, MonitorIcon, MoonIcon, SegmentedControl, Select, SunIcon, Switch, TextInput } from "@modora/ui";
import { useDeveloper } from "@modora/views";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, type ReactNode, useMemo, useState } from "react";
import { Avatar } from "./avatar";
import { DevicesSection } from "./devices";
import { applyGlass, applyTheme } from "./theme";

const THEMES: { value: Theme; label: string; icon: typeof SunIcon }[] = [
  { value: "system", label: t("System"), icon: MonitorIcon },
  { value: "light", label: t("Light"), icon: SunIcon },
  { value: "dark", label: t("Dark"), icon: MoonIcon },
];

const GLASSES: { value: Glass; label: string }[] = [
  { value: "clear", label: t("Clear") },
  { value: "tinted", label: t("Tinted") },
];

function timezones(current: string): string[] {
  const intl = Intl as { supportedValuesOf?: (key: string) => string[] };
  const zones = new Set(["UTC", ...(intl.supportedValuesOf?.("timeZone") ?? [])]);
  zones.add(current);
  return [...zones];
}

/** 20.5 as `20:30`, and back. */
const hourText = (hour: number) => `${String(Math.floor(hour) % 24).padStart(2, "0")}:${String(Math.round((hour % 1) * 60)).padStart(2, "0")}`;
const hourOf = (text: string) => Math.round((Number(text.slice(0, 2)) + Number(text.slice(3, 5)) / 60) * 100) / 100;

type NotifyBy = "inbox" | "email" | "digest";
const NOTIFY_CHOICES: [NotifyBy, string][] = [
  ["inbox", t("In the app")],
  ["email", t("By email")],
  ["digest", t("Daily digest")],
];

const message = (error: unknown) => (error instanceof Error ? error.message : String(error));

export function ProfileDialog({ onClose }: { onClose: () => void }) {
  const session = useSession();
  const refresh = useRefreshSession();
  const client = useQueryClient();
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
  const [developer, setDeveloper] = useDeveloper();
  const [details, setDetails] = useState(developer);
  const [quiet, setQuiet] = useState<[number, number]>(session.quiet ?? [0, 0]);
  const [notifyBy, setNotifyBy] = useState<NotifyBy | null>(null);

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
    const [from, to] = quiet;
    if (hasMail && (from !== (session.quiet?.[0] ?? 0) || to !== (session.quiet?.[1] ?? 0))) Object.assign(changes, { quiet_from: from, quiet_to: to });
    if (details !== developer) setDeveloper(details);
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
    <Dialog open onOpenChange={(open) => !open && close()} title={t("My profile")} size="lg" className="md-profile">
      <div className="md-profile-who">
        <Avatar name={values.name || session.name} size="lg" />
        <span className="md-muted">{session.login}</span>
      </div>
      <form className="md-prefs" onSubmit={save} aria-label={t("Preferences")}>
        <section className="md-prefs-group">
          <h3>{t("Account")}</h3>
          <Field label={t("Name")}>
            <TextInput value={values.name} required onChange={(e) => set("name", e.target.value)} />
          </Field>
          <Field label={t("Email")}>
            <TextInput type="email" autoComplete="email" value={values.email} onChange={(e) => set("email", e.target.value)} />
          </Field>
        </section>
        <section className="md-prefs-group">
          <h3>{t("Preferences")}</h3>
          <div className="md-field-row">
            <Field label={t("Language")}>
              <Select
                value={values.lang}
                options={(langs.data ?? [{ code: values.lang, name: values.lang }]).map((lang) => ({ value: lang.code, label: lang.name }))}
                onChange={(next) => next && set("lang", next)}
              />
            </Field>
            <Field label={t("Timezone")}>
              <Select value={values.tz} options={zones.map((zone) => ({ value: zone, label: zone }))} onChange={(next) => next && set("tz", next)} />
            </Field>
          </div>
          {hasMail ? (
            <Field label={t("Notifications")}>
              <Select
                value={notifyBy ?? notify.data ?? "inbox"}
                options={NOTIFY_CHOICES.map(([value, label]) => ({ value, label }))}
                onChange={(next) => next && setNotifyBy(next as NotifyBy)}
              />
            </Field>
          ) : null}
          {hasMail ? (
            <div className="md-field">
              <Switch label={t("Quiet hours")} checked={quiet[0] !== quiet[1]} onChange={(on) => setQuiet(on ? [20, 7] : [0, 0])} />
              {quiet[0] !== quiet[1] ? (
                <div className="md-field-row">
                  <Field label={t("From")}>
                    <TextInput type="time" required value={hourText(quiet[0])} onChange={(e) => e.target.value && setQuiet([hourOf(e.target.value), quiet[1]])} />
                  </Field>
                  <Field label={t("Until")}>
                    <TextInput type="time" required value={hourText(quiet[1])} onChange={(e) => e.target.value && setQuiet([quiet[0], hourOf(e.target.value)])} />
                  </Field>
                </div>
              ) : null}
              <p className="md-muted">{t("No banners then; the inbox fills as usual.")}</p>
            </div>
          ) : null}
          <Choice label={t("Theme")}>
            <SegmentedControl
              label={t("Theme")}
              value={values.theme}
              options={THEMES}
              onChange={(value) => {
                set("theme", value);
                applyTheme(value); // preview
              }}
            />
          </Choice>
          <Choice label={t("Glass")}>
            <SegmentedControl
              label={t("Glass")}
              value={values.glass}
              options={GLASSES}
              onChange={(value) => {
                set("glass", value);
                applyGlass(value); // preview
              }}
            />
          </Choice>
          {session.is_admin ? (
            <div className="md-field">
              <Switch label={t("Developer details")} checked={details} onChange={setDetails} />
              <p className="md-muted">{t("Point at a field or a screen to see its technical name, its type and the module it comes from.")}</p>
            </div>
          ) : null}
        </section>
        {error ? (
          <p className="md-error" role="alert">
            {error}
          </p>
        ) : null}
        <div className="md-prefs-actions">
          <Button onClick={close}>{t("Cancel")}</Button>
          <Button type="submit" variant="primary" loading={busy}>
            {t("Save")}
          </Button>
        </div>
      </form>
      {hasMail ? <DevicesSection /> : null}
      <PasswordForm />
      <SecuritySection />
    </Dialog>
  );
}

/** A labelled group of choices (the label is not a <label>: the control is a radio group). */
function Choice({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="md-field">
      <span className="md-field-label" aria-hidden="true">
        {label}
      </span>
      {children}
    </div>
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
      setStatus({ ok: false, text: t("The new passwords do not match.") });
      return;
    }
    setBusy(true);
    setStatus(null);
    try {
      await changePassword(current, next);
      setCurrent("");
      setNext("");
      setConfirm("");
      setStatus({ ok: true, text: t("Password changed. Your other sessions were logged out.") });
    } catch (err) {
      setStatus({ ok: false, text: message(err) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="md-prefs md-prefs-group" onSubmit={submit} aria-label={t("Change password")}>
      <h3>{t("Password")}</h3>
      <Field label={t("Current password")}>
        <TextInput type="password" autoComplete="current-password" value={current} required onChange={(e) => setCurrent(e.target.value)} />
      </Field>
      <div className="md-field-row">
        <Field label={t("New password")}>
          <TextInput type="password" autoComplete="new-password" value={next} required onChange={(e) => setNext(e.target.value)} />
        </Field>
        <Field label={t("Confirm new password")}>
          <TextInput type="password" autoComplete="new-password" value={confirm} required onChange={(e) => setConfirm(e.target.value)} />
        </Field>
      </div>
      {status ? (
        <p className={status.ok ? "md-notice" : "md-error"} role={status.ok ? "status" : "alert"}>
          {status.text}
        </p>
      ) : null}
      <div className="md-prefs-actions">
        <Button type="submit" loading={busy}>
          {t("Change password")}
        </Button>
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
    <section className="md-prefs md-prefs-group" aria-label={t("Sign-in security")}>
      <h3>{t("Sign-in security")}</h3>
      <div className="md-security-row">
        <div>
          <strong>{t("Two-factor sign-in")}</strong>
          <p className="md-muted">{enabled ? t("On: signing in asks for a code from your authenticator app.") : t("Off: add a code from an authenticator app to your password.")}</p>
        </div>
        {!enabled && !setup ? (
          <Button
            disabled={busy}
            onClick={() => run(async () => {
              setSetup(await call<{ secret: string; uri: string }>("auth.user", "totp_begin"));
              return t("Add this key to your authenticator app, then enter the code it shows.");
            })}
          >
            {t("Turn on")}
          </Button>
        ) : null}
        {enabled && !disabling ? (
          <Button onClick={() => setDisabling(true)}>{t("Turn off")}</Button>
        ) : null}
      </div>
      {setup ? (
        <form
          className="md-totp-setup"
          aria-label={t("Two-factor setup")}
          onSubmit={(event) => {
            event.preventDefault();
            run(async () => {
              await call("auth.user", "totp_enable", { args: [code] });
              setSetup(null);
              setCode("");
              await refresh();
              return t("Two-factor sign-in is on.");
            });
          }}
        >
          <div className="md-field">
            <span className="md-field-label">{t("Setup key")}</span>
            <code className="md-totp-secret" data-testid="totp-secret">
              {setup.secret.replace(/(.{4})/g, "$1 ").trim()}
            </code>
          </div>
          <a className="md-link" href={setup.uri}>
            {t("Open in an authenticator app")}
          </a>
          <Field label={t("Code from the app")}>
            <TextInput inputMode="numeric" autoComplete="one-time-code" value={code} required onChange={(e) => setCode(e.target.value)} />
          </Field>
          <Button type="submit" variant="primary" loading={busy}>
            {t("Verify and turn on")}
          </Button>
        </form>
      ) : null}
      {disabling ? (
        <form
          className="md-totp-setup"
          aria-label={t("Turn off two-factor sign-in")}
          onSubmit={(event) => {
            event.preventDefault();
            run(async () => {
              await call("auth.user", "totp_disable", { args: [password] });
              setDisabling(false);
              setPassword("");
              await refresh();
              return t("Two-factor sign-in is off.");
            });
          }}
        >
          <Field label={t("Password")}>
            <TextInput type="password" autoComplete="current-password" value={password} required onChange={(e) => setPassword(e.target.value)} />
          </Field>
          <Button type="submit" loading={busy}>
            {t("Turn off")}
          </Button>
        </form>
      ) : null}
      <div className="md-security-row">
        <div>
          <strong>{t("Passkeys")}</strong>
          <p className="md-muted">{t("Sign in with your fingerprint, face or device PIN instead of a password.")}</p>
        </div>
        {passkeysSupported() ? (
          <Button
            disabled={busy}
            onClick={() => run(async () => {
              await registerPasskey(navigator.platform ? t("Passkey ({platform})", { platform: navigator.platform }) : t("Passkey"));
              await client.invalidateQueries({ queryKey: ["profile-passkeys"] });
              return t("Passkey added.");
            })}
          >
            {t("Add a passkey")}
          </Button>
        ) : null}
      </div>
      {passkeys.data?.length ? (
        <ul className="md-passkeys" aria-label={t("Passkeys")}>
          {passkeys.data.map((key) => (
            <li key={key.id}>
              <span>{key.name}</span>
              <span className="md-muted">{key.last_used ? t("Last used {last_used}", { last_used: key.last_used }) : t("Not used yet")}</span>
              <Button
                variant="link"
                onClick={() => run(async () => {
                  await call("auth.passkey", "unlink", { ids: [key.id] });
                  await client.invalidateQueries({ queryKey: ["profile-passkeys"] });
                  return t("Passkey removed.");
                })}
              >
                {t("Remove")}
              </Button>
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
