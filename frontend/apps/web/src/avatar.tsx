// SPDX-License-Identifier: Apache-2.0
/** App icons and user avatars, each with a stable colour derived from its name. */

import { Avatar as UiAvatar } from "@modora/ui";
import type { Menu } from "@modora/core";
import type { CSSProperties } from "react";

/** A stable hue per name, so each app keeps its colour. */
function hue(name: string): number {
  let hash = 0;
  for (const char of name) hash = (hash * 31 + (char.codePointAt(0) ?? 0)) % 360;
  return hash;
}

/** An SVG file of an addon's static folder (`contact/icons/app.svg`); other icons are text. */
const ICON_FILE = /^[a-z0-9_]+\/[A-Za-z0-9_./-]+\.svg$/;

/** The URL of a menu's icon file, or `null` when the icon is text (or unsafe as a URL). */
export function iconUrl(icon: string | null): string | null {
  return icon && ICON_FILE.test(icon) && !icon.includes("..") ? `/web/static/${icon}` : null;
}

/** An app's tile icon: its SVG drawn in white (a mask) on a colour of the app's own. */
export function AppIcon({ menu, size = "md" }: { menu: Menu; size?: "sm" | "md" }) {
  const url = iconUrl(menu.icon);
  return (
    <span
      className={`md-app-icon md-app-icon-${size}`}
      style={{ "--md-app-hue": hue(menu.name) } as CSSProperties}
      aria-hidden="true"
    >
      {url ? (
        <span className="md-app-glyph" style={{ "--md-glyph": `url("${url}")` } as CSSProperties} />
      ) : (
        menu.icon || menu.name.slice(0, 1).toUpperCase()
      )}
    </span>
  );
}

/** The user's face: initials on a colour of their name (the library's `Avatar`). */
export function Avatar({ name, size = "md" }: { name: string; size?: "md" | "lg" }) {
  return <UiAvatar name={name} size={size === "lg" ? 44 : 32} />;
}
