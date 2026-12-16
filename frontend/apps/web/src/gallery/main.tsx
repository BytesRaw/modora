// SPDX-License-Identifier: Apache-2.0
/**
 * The component gallery (PLAN P16.2): every component of `@modora/ui` in its states, in light
 * and dark, served by `pnpm dev` at `/web/static/web/dist/gallery.html` (not built). The
 * address picks the look: `?theme=dark`, `&glass=tinted`, and `#<section>` scrolls to one
 * component. The screenshot tests (`e2e-gallery/`) photograph each section.
 */

import "@modora/fields";
import "@modora/ui/src/styles/index.css";
import { applyGlass, applyTheme, ConfirmProvider, type Glass, type Theme, ToastProvider, Wallpaper } from "@modora/ui";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./gallery.css";
import { Gallery } from "./sections";

const params = new URLSearchParams(window.location.search);
applyTheme((params.get("theme") as Theme) ?? "light");
applyGlass((params.get("glass") as Glass) ?? "clear");

const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <StrictMode>
      <ToastProvider>
        <ConfirmProvider>
          <Wallpaper />
          <Gallery />
        </ConfirmProvider>
      </ToastProvider>
    </StrictMode>,
  );
}
