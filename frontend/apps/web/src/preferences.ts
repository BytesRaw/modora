// SPDX-License-Identifier: Apache-2.0
/** The user's theme and glass, changed from the top bar and kept with the user. */

import { t } from "@modora/i18n";
import { type Glass, type Theme, updatePreferences, useRefreshSession, useSession } from "@modora/core";
import { useSyncExternalStore } from "react";
import { applyGlass, applyTheme, switchTheme } from "./theme";

export const THEMES: { value: Theme; label: string }[] = [
  { value: "system", label: t("System") },
  { value: "light", label: t("Light") },
  { value: "dark", label: t("Dark") },
];

export const GLASSES: { value: Glass; label: string }[] = [
  { value: "clear", label: t("Clear") },
  { value: "tinted", label: t("Tinted") },
];

/** Change and save the theme and the glass; the change shows at once and is undone when
 * saving fails. */
export function usePreferences() {
  const session = useSession();
  const refresh = useRefreshSession();
  const setTheme = async (theme: Theme) => {
    const previous = session.theme ?? "system";
    const shown = switchTheme(theme);
    try {
      await updatePreferences({ theme });
      await shown;
      await refresh();
    } catch (error) {
      applyTheme(previous);
      console.error("could not save the theme", error);
    }
  };
  const setGlass = async (glass: Glass) => {
    const previous = session.glass ?? "clear";
    applyGlass(glass);
    try {
      await updatePreferences({ glass });
      await refresh();
    } catch (error) {
      applyGlass(previous);
      console.error("could not save the glass", error);
    }
  };
  return { setTheme, setGlass };
}

/** Whether the dark theme shows now (`data-night` on <html>, whichever way it was chosen). */
export function useNight(): boolean {
  return useSyncExternalStore(
    (notify) => {
      const observer = new MutationObserver(notify);
      observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-night"] });
      return () => observer.disconnect();
    },
    () => document.documentElement.hasAttribute("data-night"),
  );
}
