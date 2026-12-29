// SPDX-License-Identifier: Apache-2.0
/** What the app says about itself: that the device is offline, that another release is ready
 * (`./pwa`), and once installed, that it can notify its user (`./push`). */

import { t } from "@modora/i18n";
import { signedOut, unsaved, useSession } from "@modora/core";
import { AlertIcon, BellIcon, Button, RefreshIcon, UserIcon } from "@modora/ui";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, useSyncExternalStore } from "react";
import { DEVICES, loadDevices, notNow, offersPush, turnOn } from "./push";
import { moveToRelease, useOnline, useReleaseReady } from "./pwa";

/** The installed app asks once whether it may notify: who installs it expects that it does, and
 * browsers let it ask only after a tap. */
function OfferNotifications() {
  const session = useSession();
  const client = useQueryClient();
  const [state, setState] = useState<"" | "asked" | "busy" | "on">("");
  const [error, setError] = useState("");
  const [key, setKey] = useState("");
  useEffect(() => {
    let gone = false;
    offersPush(session)
      // the key now: a browser may want the question right after the tap
      .then(async (offers) => offers && (await loadDevices()).key)
      .then((found) => {
        if (gone || !found) return;
        setKey(found);
        setState("asked");
      })
      .catch(() => undefined); // asked at the next start
    return () => {
      gone = true;
    };
  }, [session]);
  useEffect(() => {
    if (state !== "on") return;
    const timer = setTimeout(() => setState(""), 6000);
    return () => clearTimeout(timer);
  }, [state]);
  if (!state) return null;
  const accept = async () => {
    setState("busy");
    setError("");
    try {
      await turnOn(session, key);
      setState("on");
      void client.invalidateQueries({ queryKey: DEVICES });
    } catch (failed) {
      setError(failed instanceof Error ? failed.message : String(failed));
      setState("asked");
    }
  };
  return (
    <p className="md-notice-bar md-glass md-glass-float">
      <BellIcon size={18} />
      <span>{state === "on" ? t("Notifications are on. The first one is on its way.") : error || t("Hear of messages and mentions while Modora is closed?")}</span>
      {state === "on" ? null : (
        <>
          <Button variant="primary" disabled={state === "busy"} onClick={accept}>
            {error ? t("Try again") : t("Turn on")}
          </Button>
          <Button
            variant="quiet"
            disabled={state === "busy"}
            onClick={() => {
              notNow();
              setState("");
            }}
          >
            {t("Not now")}
          </Button>
        </>
      )}
    </p>
  );
}

export function AppNotices() {
  const online = useOnline();
  const ready = useReleaseReady();
  const writing = useSyncExternalStore(unsaved.subscribe, unsaved.count) > 0;
  const ended = useSyncExternalStore(signedOut.subscribe, signedOut.get);
  const [later, setLater] = useState(false);
  return (
    <div className="md-notices" aria-live="polite">
      {online ? null : (
        <p className="md-notice-bar md-glass md-glass-float">
          <AlertIcon size={18} />
          <span>{t("You are offline. What you write stays here; save it once you are connected again.")}</span>
        </p>
      )}
      {online && ended ? (
        <p className="md-notice-bar md-glass md-glass-float">
          <UserIcon size={18} />
          <span>
            {t("You are signed out here: nothing new arrives on this page.")}{writing ? ` ${t("Copy what you are writing before you sign in again.")}` : ""}
          </span>
          {/* the login page at this address, or this page again if another tab signed in */}
          <Button variant="primary" onClick={() => window.location.reload()}>
            {t("Sign in")}
          </Button>
        </p>
      ) : null}
      {online && ready && !later ? (
        <p className="md-notice-bar md-glass md-glass-float">
          <RefreshIcon size={18} />
          <span>{writing ? t("A new version is ready. Save what you are writing, then update.") : t("A new version is ready.")}</span>
          <Button variant="primary" disabled={writing} onClick={moveToRelease}>
            {t("Update")}
          </Button>
          <Button variant="quiet" onClick={() => setLater(true)}>
            {t("Later")}
          </Button>
        </p>
      ) : null}
      {online && !ended ? <OfferNotifications /> : null}
    </div>
  );
}

/** Instead of the first page when the server cannot be reached. */
export function Unreachable({ onRetry }: { onRetry: () => void }) {
  const online = useOnline();
  return (
    <main className="md-unreachable">
      <div className="md-glass md-glass-float">
        <h1>{online ? t("Modora does not answer") : t("You are offline")}</h1>
        <p>{online ? t("The server cannot be reached. It may be starting again.") : t("Your records are on the server: they show once you are connected.")}</p>
        <Button variant="primary" icon={RefreshIcon} onClick={onRetry}>
          {t("Try again")}
        </Button>
      </div>
    </main>
  );
}
