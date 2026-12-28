// SPDX-License-Identifier: Apache-2.0
/** PLAN P11.5: invite → set password → turn on two-factor sign-in → sign in with a code; and a
 * passkey added in the profile signs in (Chromium's virtual authenticator). */
import { createHmac } from "node:crypto";
import { type APIRequestContext, type BrowserContext, expect, type Page, test } from "@playwright/test";

function totp(secret: string, at = Date.now()): string {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const char of secret.replace(/\s/g, "").toUpperCase()) bits += alphabet.indexOf(char).toString(2).padStart(5, "0");
  const key = Buffer.from(bits.match(/.{8}/g)?.map((byte) => Number.parseInt(byte, 2)) ?? []);
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(at / 1000 / 30)));
  const digest = createHmac("sha1", key).update(counter).digest();
  const offset = digest[digest.length - 1] & 0x0f;
  return String((digest.readUInt32BE(offset) & 0x7fffffff) % 1_000_000).padStart(6, "0");
}

async function login(page: Page, user: string, password: string) {
  await page.goto("/web");
  await page.getByLabel("Login").fill(user);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Log in" }).click();
}

async function rpc(request: APIRequestContext, model: string, method: string, body: Record<string, unknown>) {
  const info = await (await request.get("/web/session/info")).json();
  const response = await request.post(`/rpc/${model}/${method}`, {
    headers: { "X-CSRF-Token": info.csrf_token },
    data: { ids: [], args: [], kwargs: {}, context: {}, ...body },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

async function invite(context: BrowserContext, login_: string, name: string): Promise<string> {
  const admin = await context.newPage();
  await login(admin, "admin", "admin");
  await expect(admin.locator(".md-navbar")).toBeVisible();
  const [group] = await rpc(admin.request, "auth.group", "name_search", { args: ["Internal user"] });
  const id = await rpc(admin.request, "auth.user", "create", {
    args: [{ name, login: login_, email: `${login_}@example.com`, group_ids: [["link", group[0]]] }],
  });
  const link = await rpc(admin.request, "auth.user", "invite_link", { ids: [Array.isArray(id) ? id[0] : id] });
  await admin.close();
  return link;
}

async function openProfile(page: Page) {
  await page.getByRole("button", { name: "User menu" }).click();
  await page.getByRole("button", { name: "My profile" }).click();
  return page.getByRole("dialog", { name: "My profile" });
}

async function logOut(page: Page) {
  await page.getByRole("button", { name: "User menu" }).click();
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page.getByRole("form", { name: "Log in" })).toBeVisible();
}

test("invite → set password → two-factor → sign in", async ({ browser }) => {
  const adminContext = await browser.newContext();
  const link = await invite(adminContext, "nadia", "Nadia Invited");
  expect(link).toContain("/web/login?token=");

  const page = await (await browser.newContext()).newPage();
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto(link);
  await expect(page.getByRole("heading", { name: "Welcome" })).toBeVisible();
  await expect(page.getByText("Nadia Invited, choose the password of nadia.")).toBeVisible();
  await page.getByLabel("New password", { exact: true }).fill("nadia-pass-1");
  await page.getByLabel("Confirm password").fill("nadia-pass-1");
  await page.getByRole("button", { name: "Set password and sign in" }).click();
  await expect(page.locator(".md-user-name")).toHaveText("Nadia Invited");
  await expect(page).toHaveURL(/\/web$/);

  // the link works once
  const reused = await (await browser.newContext()).newPage();
  await reused.goto(link);
  await expect(reused.getByRole("alert")).toHaveText("This link has expired or was already used.");

  // turn on two-factor sign-in with a code from the "app"
  const dialog = await openProfile(page);
  const security = dialog.getByRole("region", { name: "Sign-in security" });
  await security.getByRole("button", { name: "Turn on" }).click();
  const secret = (await security.getByTestId("totp-secret").textContent()) ?? "";
  await security.getByLabel("Code from the app").fill(totp(secret));
  await security.getByRole("button", { name: "Verify and turn on" }).click();
  await expect(security.getByRole("status")).toHaveText("Two-factor sign-in is on.");
  await dialog.getByRole("button", { name: "Close" }).click();
  await logOut(page);

  // signing in now asks for a code
  await page.getByLabel("Login").fill("nadia");
  await page.getByLabel("Password").fill("nadia-pass-1");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.getByRole("heading", { name: "Two-factor sign-in" })).toBeVisible();
  await page.getByLabel("Authentication code").fill("000000");
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByRole("alert")).toHaveText("That code is not right.");
  await page.getByLabel("Authentication code").fill(totp(secret));
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.locator(".md-user-name")).toHaveText("Nadia Invited");
});

test("a passkey signs in", async ({ browser, baseURL }) => {
  const link = await invite(await browser.newContext(), "pia", "Pia Passkey");
  // passkeys need a host name (not an IP address): use localhost
  const local = (baseURL ?? "").replace("127.0.0.1", "localhost");
  const context = await browser.newContext({ baseURL: local });
  const page = await context.newPage();
  const cdp = await context.newCDPSession(page);
  await cdp.send("WebAuthn.enable");
  await cdp.send("WebAuthn.addVirtualAuthenticator", {
    options: { protocol: "ctap2", transport: "internal", hasResidentKey: true, hasUserVerification: true, isUserVerified: true },
  });
  await page.goto(link.replace(/^https?:\/\/[^/]+/, ""));
  await expect(page.getByRole("heading", { name: "Welcome" })).toBeVisible();
  await page.getByLabel("New password", { exact: true }).fill("pia-pass-1");
  await page.getByLabel("Confirm password").fill("pia-pass-1");
  await page.getByRole("button", { name: "Set password and sign in" }).click();
  await expect(page.locator(".md-user-name")).toHaveText("Pia Passkey");

  const dialog = await openProfile(page);
  const security = dialog.getByRole("region", { name: "Sign-in security" });
  await security.getByRole("button", { name: "Add a passkey" }).click();
  await expect(security.getByRole("status")).toHaveText("Passkey added.");
  await expect(security.getByRole("list", { name: "Passkeys" }).locator("li")).toHaveCount(1);
  await dialog.getByRole("button", { name: "Close" }).click();
  await logOut(page);

  await page.getByRole("button", { name: "Sign in with a passkey" }).click();
  await expect(page.locator(".md-user-name")).toHaveText("Pia Passkey");
});

test("the time zone is that of the browser signed in with first", async ({ browser }) => {
  const link = await invite(await browser.newContext(), "tara", "Tara Zone");
  const zoneOf = async (page: Page) => (await (await page.request.get("/web/session/info")).json()).tz;

  const page = await (await browser.newContext({ timezoneId: "Asia/Dubai" })).newPage();
  await page.goto(link);
  await page.getByLabel("New password", { exact: true }).fill("tara-pass-1");
  await page.getByLabel("Confirm password").fill("tara-pass-1");
  await page.getByRole("button", { name: "Set password and sign in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
  expect(await zoneOf(page)).toBe("Asia/Dubai");

  // away from home: the zone stays the user's own
  const away = await (await browser.newContext({ timezoneId: "America/New_York" })).newPage();
  await login(away, "tara", "tara-pass-1");
  await expect(away.locator(".md-navbar")).toBeVisible();
  expect(await zoneOf(away)).toBe("Asia/Dubai");
});
