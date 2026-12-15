// SPDX-License-Identifier: Apache-2.0
/**
 * Screenshot tests of the component gallery (`pnpm gallery-test`; PLAN P16.2): the Vite dev
 * server serves the gallery, and each component's section is compared with its picture in
 * light and dark (`e2e-gallery/*-snapshots`). After a deliberate change of the look, renew
 * the pictures with `pnpm gallery-test --update-snapshots` and review them in the diff.
 */
import { defineConfig } from "@playwright/test";

const port = Number(process.env.MODORA_GALLERY_PORT ?? 5175);

export default defineConfig({
  testDir: "e2e-gallery",
  timeout: 30_000,
  workers: 2,
  reporter: process.env.GITHUB_ACTIONS ? [["list"], ["github"]] : [["list"]],
  expect: { toHaveScreenshot: { maxDiffPixelRatio: 0.01, animations: "disabled", caret: "hide" } },
  use: {
    baseURL: `http://127.0.0.1:${port}/web/static/web/dist/`,
    viewport: { width: 1280, height: 900 },
    deviceScaleFactor: 1,
    trace: "retain-on-failure",
  },
  webServer: {
    command: `pnpm --filter @modora/app exec vite --port ${port} --strictPort --host 127.0.0.1`,
    url: `http://127.0.0.1:${port}/web/static/web/dist/gallery.html`,
    timeout: 60_000,
    reuseExistingServer: false,
  },
});
