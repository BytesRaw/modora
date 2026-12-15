// SPDX-License-Identifier: Apache-2.0
/**
 * Every screen of the client, on a fresh server of its own (`pnpm screens`; PLAN P16.12):
 * in Chromium, light and dark pictures compared with `e2e-screens/*-snapshots` and an axe
 * check (no serious or critical issue); in Firefox and WebKit, the same screens open without
 * errors and without sideways scrolling. After a deliberate change of the look, renew the
 * pictures with `pnpm screens --update-snapshots --project chromium` and review them in the diff.
 */
import { defineConfig, devices } from "@playwright/test";
import base from "./playwright.config";

export default defineConfig({
  ...base,
  testDir: "e2e-screens",
  timeout: 60_000,
  // a loaded CI runner or a slow engine may need longer than the default 5 s to show a screen
  expect: { timeout: 15_000, toHaveScreenshot: { maxDiffPixelRatio: 0.01, animations: "disabled", caret: "hide" } },
  use: { ...base.use, deviceScaleFactor: 1 },
  projects: [
    { name: "chromium", use: { ...devices["Desktop Chrome"], deviceScaleFactor: 1 } },
    { name: "firefox", use: { ...devices["Desktop Firefox"], deviceScaleFactor: 1 } },
    { name: "webkit", use: { ...devices["Desktop Safari"], deviceScaleFactor: 1 } },
  ],
});
