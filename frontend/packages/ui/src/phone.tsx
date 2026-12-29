// SPDX-License-Identifier: Apache-2.0
/**
 * The pieces a page is made of on a phone (ARCHITECTURE §10.2): `PhoneTrail`, the title with a
 * way back, for the top bar; `ActionSheet`, the actions that have no place of their own; and
 * `useAboveKeyboard`, which keeps the bar at the bottom over the keyboard.
 */

import { t } from "@modora/i18n";
import { type ReactNode, useEffect, useState } from "react";
import { Button } from "./button";
import { cx } from "./cx";
import { ChevronLeftIcon } from "./icons";
import { Dialog, type MenuEntry } from "./overlay";

export interface PhoneTrailProps {
  title: ReactNode;
  /** The step before this one: its name, and how to go there. */
  back?: { label: string; onClick: () => void };
  /** After the title (who else has the record open). */
  children?: ReactNode;
}

export function PhoneTrail({ title, back, children }: PhoneTrailProps) {
  return (
    <nav className="md-breadcrumbs md-phone-trail" aria-label={t("Breadcrumbs")}>
      {back ? (
        <button type="button" className="md-icon-button md-back" aria-label={t("Back to {label}", { label: back.label })} onClick={back.onClick}>
          <ChevronLeftIcon />
        </button>
      ) : null}
      <h1 className="md-crumb-here">{title}</h1>
      {children}
    </nav>
  );
}

export interface ActionSheetProps {
  title?: string;
  trigger: ReactNode;
  entries?: MenuEntry[];
  /** Buttons of others, drawn like the entries; before them. */
  children?: ReactNode;
}

/** Buttons in a sheet from the bottom, one a line. Pressing any of them closes it. */
export function ActionSheet({ title = t("More actions"), trigger, entries = [], children }: ActionSheetProps) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog variant="bottom" className="md-action-sheet" title={title} trigger={trigger} open={open} onOpenChange={setOpen}>
      {/* the buttons themselves are pressed; this only sees it */}
      <div className="md-action-list" onClick={(event) => (event.target as Element).closest("button, a") && setOpen(false)}>
        {children}
        {entries.map((entry, i) => {
          if (entry.type === "separator") return <hr key={i} />;
          if (entry.type === "label") return <h3 key={i}>{entry.label}</h3>;
          if (entry.type === "radio" || entry.type === "check") return null; // choices belong in a `Menu`
          return (
            <Button key={i} variant="quiet" icon={entry.icon} disabled={entry.disabled} className={cx(entry.danger && "md-action-danger")} onClick={entry.onSelect}>
              {entry.label}
            </Button>
          );
        })}
      </div>
    </Dialog>
  );
}

/** Sets `--md-keyboard` on the page to the height the keyboard takes of it, for browsers that
 * draw the keyboard over the page (iOS); others make the page smaller themselves. */
export function useAboveKeyboard(enabled: boolean): void {
  useEffect(() => {
    const seen = window.visualViewport;
    if (!enabled || !seen) return;
    const root = document.documentElement;
    const follow = () => {
      // zoomed in, the visible part is small without a keyboard
      const hidden = seen.scale > 1.01 ? 0 : Math.max(0, window.innerHeight - seen.height - seen.offsetTop);
      root.style.setProperty("--md-keyboard", `${hidden > 60 ? Math.round(hidden) : 0}px`);
    };
    follow();
    seen.addEventListener("resize", follow);
    seen.addEventListener("scroll", follow);
    return () => {
      seen.removeEventListener("resize", follow);
      seen.removeEventListener("scroll", follow);
      root.style.removeProperty("--md-keyboard");
    };
  }, [enabled]);
}
