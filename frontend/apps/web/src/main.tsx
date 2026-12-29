// SPDX-License-Identifier: Apache-2.0
/** The first script of a page: the look and the language, then the client. The language comes
 * first because modules make texts while they are loaded. */
import "@modora/ui/src/styles/index.css";
import { loadLanguage } from "@modora/i18n";
import { applyGlass, applyTheme, storedGlass, storedTheme } from "@modora/ui/src/theme";

// before the first paint, so a dark theme does not flash light
applyTheme(storedTheme());
applyGlass(storedGlass());

void loadLanguage().then(() => import("./start"));
