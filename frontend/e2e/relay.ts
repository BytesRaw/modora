// SPDX-License-Identifier: Apache-2.0
/** A relay (coturn) for the tests of calls: started here when the program is there (`turnserver` on the
 * path, or `MODORA_TURNSERVER`). CI installs it and sets `MODORA_E2E_RELAY=required`. */
import { type ChildProcess, spawn, spawnSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { createConnection } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";

const program = process.env.MODORA_TURNSERVER ?? "turnserver";
export const RELAY_SECRET = "e2e-relay-secret";
export const RELAY_PORT = 34_780;
export const RELAY = `turn:127.0.0.1:${RELAY_PORT}?transport=udp`;

export function hasRelay(): boolean {
  const there = spawnSync(program, ["--version"]).error === undefined;
  if (!there && process.env.MODORA_E2E_RELAY === "required") throw new Error(`no relay to test with: ${program} is missing`);
  return there;
}

export interface Relay {
  /** Cut everybody off, as when a network goes away, and let them back. */
  pause: () => void;
  resume: () => void;
  stop: () => Promise<void>;
}

export async function startRelay(): Promise<Relay> {
  const folder = mkdtempSync(join(tmpdir(), "modora-relay-"));
  const child: ChildProcess = spawn(program, [
    "-n", "--listening-ip=127.0.0.1", "--relay-ip=127.0.0.1", `--listening-port=${RELAY_PORT}`, "--min-port=42000", "--max-port=42200", "--use-auth-secret",
    `--static-auth-secret=${RELAY_SECRET}`, "--realm=e2e.example", "--no-tls", "--no-dtls", "--no-cli", "--allow-loopback-peers", "--fingerprint", "--log-file=stdout",
    `--pidfile=${join(folder, "pid")}`, `--userdb=${join(folder, "db")}`,
  ], { stdio: "ignore" });
  const ended = new Promise<void>((done) => child.once("exit", () => done()));
  const answers = () =>
    new Promise<boolean>((done) => {
      const socket = createConnection({ host: "127.0.0.1", port: RELAY_PORT });
      socket.once("connect", () => (socket.destroy(), done(true)));
      socket.once("error", () => done(false));
    });
  for (let i = 0; i < 100 && !(await answers()); i += 1) await new Promise((done) => setTimeout(done, 100));
  return {
    pause: () => void child.kill("SIGSTOP"),
    resume: () => void child.kill("SIGCONT"),
    stop: async () => {
      child.kill("SIGKILL");
      await ended;
      rmSync(folder, { recursive: true, force: true });
    },
  };
}
