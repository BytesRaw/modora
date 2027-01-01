// SPDX-License-Identifier: Apache-2.0
/**
 * The pictures of the guides (`pnpm guides`): takes them anew from the demo data of the built-in
 * apps, on a fresh server of its own, and writes them to `docs/_static/screens/`. Run it before a
 * release and look at them in the diff. Nothing is compared: dates follow the day.
 */
import { defineConfig } from "@playwright/test";
import base from "./playwright.config";

const server = base.webServer as { command: string };

export default defineConfig({
  ...base,
  testDir: "e2e-guides",
  fullyParallel: true, // each picture stands alone
  workers: 3,
  projects: [{ name: "chromium", use: { browserName: "chromium", deviceScaleFactor: 1 } }],
  // what people install: without the addons of the tests
  webServer: { ...server, command: server.command.replace(" -i widget_example -i shop", "") } as typeof base.webServer,
});
