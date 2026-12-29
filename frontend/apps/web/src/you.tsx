// SPDX-License-Identifier: Apache-2.0
/**
 * What the wide top bar shows as buttons, behind the user's face on a phone (ARCHITECTURE §10.2):
 * the inbox, the chat, Ora, the companies, the profile, the theme and signing out, each at most
 * two taps away. The face counts what waits for the user in all of them.
 */

import { t } from "@modora/i18n";
import { logout, useSession } from "@modora/core";
import { BellIcon, ChatIcon, CountBadge, Dialog, DownloadIcon, LogoutIcon, Orb, SegmentedControl, UserIcon } from "@modora/ui";
import { lazy, type ReactNode, Suspense, useState } from "react";
import { Avatar } from "./avatar";
import { CompanySwitcher } from "./companies";
import { openChat, useChatCount } from "./discuss";
import { useInbox } from "./inbox";
import { setState as setOra, useOra } from "./ora";
import { useInstall } from "./pwa";
import { GLASSES, THEMES, usePreferences } from "./preferences";

const ProfileDialog = lazy(() => import("./profile").then((profile) => ({ default: profile.ProfileDialog })));

/** `inChat`: the page is the chat itself. */
export function You({ inChat }: { inChat: boolean }) {
  const session = useSession();
  const { setTheme, setGlass } = usePreferences();
  const inbox = useInbox(session.modules.includes("mail"));
  const chat = useChatCount();
  const ora = useOra();
  const [open, setOpen] = useState(false);
  const [profile, setProfile] = useState(false);
  const install = useInstall();
  const [how, setHow] = useState<"ios" | "mac" | null>(null);
  const waiting = (inbox?.count ?? 0) + (chat ?? 0);
  const row = (icon: ReactNode, label: string, go: () => void, count = 0) => (
    <button
      type="button"
      className="md-user-link"
      onClick={() => {
        setOpen(false);
        go();
      }}
    >
      {icon}
      <span className="md-user-link-text">{label}</span>
      <CountBadge count={count} />
      {count ? <span className="md-visually-hidden"> {t("new")}</span> : null}
    </button>
  );
  return (
    <>
      <Dialog
        variant="bottom"
        className="md-you"
        open={open}
        onOpenChange={setOpen}
        title={session.name}
        trigger={
          <button type="button" className="md-user">
            <Avatar name={session.name} />
            {/* the name holds what is seen: "User menu: Ana, 3 new" (WCAG 2.5.3) */}
            <span className="md-visually-hidden">{`User menu: ${session.name}${waiting ? ", " : ""}`}</span>
            <CountBadge count={waiting} className="md-inbox-badge" />
            {waiting ? <span className="md-visually-hidden"> {t("new")}</span> : null}
          </button>
        }
      >
        <div className="md-user-links">
          {inbox ? row(<BellIcon />, t("Inbox"), () => inbox.setOpen(true), inbox.count) : null}
          {chat === null || inChat ? null : row(<ChatIcon />, t("Chat"), openChat, chat)}
          {ora ? row(<Orb size={20} />, t("Ask {ora}", { ora }), () => setOra({ open: true })) : null}
          <CompanySwitcher />
          {row(<UserIcon />, t("My profile"), () => setProfile(true))}
          {install ? row(<DownloadIcon />, t("Install the app"), () => (typeof install === "string" ? setHow(install) : install())) : null}
        </div>
        <div className="md-user-choice">
          <span aria-hidden="true">{t("Theme")}</span>
          <SegmentedControl label={t("Theme")} value={session.theme ?? "system"} options={THEMES} onChange={setTheme} />
        </div>
        <div className="md-user-choice">
          <span aria-hidden="true">{t("Glass")}</span>
          <SegmentedControl label={t("Glass")} value={session.glass ?? "clear"} options={GLASSES} onChange={setGlass} />
        </div>
        <div className="md-user-links">
          {row(<LogoutIcon />, t("Log out"), async () => {
            await logout();
            window.location.assign("/web");
          })}
        </div>
      </Dialog>
      {inbox ? (
        <Dialog variant="bottom" className="md-notify-sheet" open={inbox.open} onOpenChange={inbox.setOpen} title={t("Notifications")}>
          {inbox.content}
        </Dialog>
      ) : null}
      {how ? <HowToInstall on={how} onClose={() => setHow(null)} /> : null}
      {profile ? (
        <Suspense fallback={null}>
          <ProfileDialog onClose={() => setProfile(false)} />
        </Suspense>
      ) : null}
    </>
  );
}

const STEPS = {
  ios: [t("Open the menu of your browser with its share button."), t("Choose \"Add to Home Screen\"."), t("Open Modora from your home screen. There it can also send you notifications.")],
  mac: [t("In the menu bar, open \"File\"."), t("Choose \"Add to Dock\"."), t("Open Modora from the Dock. It has a window of its own there.")],
};

/** Safari installs apps from its own menus only. */
export function HowToInstall({ on, onClose }: { on: "ios" | "mac"; onClose: () => void }) {
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()} variant="bottom" title={t("Install the app")}>
      <ol className="md-install-steps">
        {STEPS[on].map((step) => (
          <li key={step}>{step}</li>
        ))}
      </ol>
    </Dialog>
  );
}
