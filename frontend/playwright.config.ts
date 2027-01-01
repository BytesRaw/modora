// SPDX-License-Identifier: Apache-2.0
/**
 * End-to-end tests of the web client against a real server (`pnpm e2e`; build the client
 * first with `pnpm build`).
 *
 * The server runs on a fresh database with the `contact` app and its demo data: SQLite in a
 * temporary folder by default, or, with `MODORA_E2E_PG_URL` set (for example the test
 * database `postgresql://modora:modora@localhost:5432/modora_test`), a schema of its own in
 * that PostgreSQL database, dropped afterwards.
 */
import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { defineConfig } from "@playwright/test";

const port = Number(process.env.MODORA_E2E_PORT ?? 8071);
const pgUrl = process.env.MODORA_E2E_PG_URL;
const schema = `e2e_${process.pid}`;

function pgSchema(statement: string) {
  const code = `import sqlalchemy as sa, sys\nfrom modora.db import Database\nwith Database(sys.argv[1]).cursor() as cr:\n    cr.execute(sa.text(sys.argv[2]))`;
  execFileSync("uv", ["run", "--project", "..", "python", "-c", code, pgUrl as string, statement], {
    stdio: "inherit",
  });
}

/** A temporary folder, removed when the process that made it ends. */
function temporary(prefix: string): string {
  const folder = mkdtempSync(join(tmpdir(), prefix));
  process.on("exit", () => rmSync(folder, { recursive: true, force: true }));
  return folder;
}

let db: string;
if (pgUrl) {
  if (!process.env.MODORA_E2E_SCHEMA_READY) {
    pgSchema(`CREATE SCHEMA ${schema}`);
    process.env.MODORA_E2E_SCHEMA_READY = schema;
    process.on("exit", () => pgSchema(`DROP SCHEMA IF EXISTS ${schema} CASCADE`));
  }
  const separator = pgUrl.includes("?") ? "&" : "?";
  db = `${pgUrl}${separator}options=-csearch_path%3D${process.env.MODORA_E2E_SCHEMA_READY}`;
} else {
  // one folder for the run: the workers read this file too
  db = `sqlite:///${join((process.env.MODORA_E2E_FOLDER ??= temporary("modora-e2e-")), "e2e.db")}`;
}
const modora = "uv run --project .. modora";
// emails go to files in a temporary data folder, which the tests may read, and answers to them
// are taken at /mail/inbound (e2e/mail.ts); people are reminded of meetings only when a test asks
// for it, or the meetings of one test would show banners and inbox items in others
const dataDir = (process.env.MODORA_E2E_DATA ??= temporary("modora-e2e-data-"));
const mailSetup =
  `config = env["sys.config"]; config.set_param("mail.transport", "file"); ` +
  `config.set_param("mail.inbound_domain", "in.e2e.example"); ` +
  `config.set_param("mail.inbound_secret", "e2e-secret"); ` +
  `env["sys.cron"].search([("method", "=", "_cron_remind")]).write({"nextcall": "2099-01-01 00:00:00"}); ` +
  `env.cr.commit()`;

export default defineConfig({
  testDir: "e2e",
  // long flows on a loaded machine without a graphics card, where the glass is drawn slowly
  timeout: 60_000,
  expect: { timeout: 10_000 },
  workers: 1,
  // on GitHub, failures are also annotations, readable without the job log
  reporter: process.env.GITHUB_ACTIONS ? [["list"], ["github"]] : [["list"]],
  // an action that waits longer is stuck: it fails by name, before the test's own time is over
  // and its cleanup hides where it was
  // the tests of the installed app allow service workers themselves
  use: { baseURL: `http://127.0.0.1:${port}`, trace: "retain-on-failure", actionTimeout: 30_000, serviceWorkers: "block" },
  // the phone layout also in the engine of iPhones
  projects: [
    { name: "chromium", use: { browserName: "chromium" } },
    { name: "webkit", testMatch: "phone*.spec.ts", use: { browserName: "webkit" } },
  ],
  webServer: {
    // only the test database: a PostgreSQL server may hold others
    env: { MODORA_DBFILTER: pgUrl ? `^${new URL(pgUrl).pathname.slice(1)}$` : ".*", MODORA_DATA_DIR: dataDir, MODORA_ALLOW_SCRIPTS: "true" },
    // --no-build: the client under test is the one `pnpm build` (or CI) produced
    command:
      `${modora} db init -d '${db}' -i contact -i widget_example -i shop -i ai -i agenda -i discuss -i studio -i crm -i crm_sales -i purchasing -i accounting -i catalog --with-demo --admin-password admin && ` +
      `echo '${mailSetup}' | ${modora} shell -d '${db}' && ` +
      `${modora} run -d '${db}' --no-build --job-workers 1 --host 127.0.0.1 --port ${port}`,
    url: `http://127.0.0.1:${port}/web/health`,
    timeout: 120_000,
    reuseExistingServer: false,
  },
});
