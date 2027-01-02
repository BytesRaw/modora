// SPDX-License-Identifier: Apache-2.0
/** PLAN P13.4: activities by kind, the counter of the top bar, and finishing one from the view. */
import { expect, type Page, test } from "@playwright/test";

async function login(page: Page) {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

async function rpc(page: Page, model: string, method: string, args: unknown[] = [], kwargs = {}, ids: number[] = []) {
  const info = await (await page.request.get("/web/session/info")).json();
  const response = await page.request.post(`/rpc/${model}/${method}`, {
    headers: { "X-CSRF-Token": info.csrf_token },
    data: { ids, args, kwargs, context: {} },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

/** Today where the user is, as the server counts it (the page tells it the time zone). */
const today = () => new Date().toLocaleDateString("sv");

test("an activity due today counts in the bell and is done from the activity view", async ({ page }) => {
  await login(page);
  const name = `Activity ${Date.now().toString(36)}`;
  const [contact] = await rpc(page, "contact.contact", "create", [[{ name }]]);
  try {
    const bell = page.getByRole("button", { name: /^Inbox/ });
    const badge = page.getByTestId("inbox-unread");
    // as the server counts: the counter itself comes a moment after the page
    const inbox = await rpc(page, "mail.inbox", "load");
    const due = (await rpc(page, "mail.activity", "load_mine")).filter((activity: { state: string }) => activity.state !== "planned");
    const before = inbox.unread - inbox.unread_due + due.length;
    if (before) await expect(badge).toHaveText(String(before));
    // planned elsewhere: the counter follows without a reload
    const [kind] = await rpc(page, "mail.activity.kind", "search", [[["name", "=", "Call"]]]);
    await rpc(page, "contact.contact", "activity_schedule", [], { summary: "Call them", kind, date_deadline: today() }, [contact]);
    await expect(badge).toHaveText(String(before + 1));
    await expect(bell).toHaveAccessibleName(/due/);

    // from the bell to the model's activity view, the user's own
    await bell.click();
    await page.getByRole("tab", { name: /Activities/ }).click();
    await page.locator(".md-notify-model", { hasText: "Contact" }).click();
    await expect(page).toHaveURL(/\/web\/contacts\?view=activity/);
    await expect(page.getByRole("radio", { name: "Mine" })).toBeChecked();

    // the cell opens the activity; done, with a word on how it went
    const cell = page.getByRole("button", { name: `Call, ${name}: 1, next one: Today` });
    await cell.click();
    const panel = page.getByRole("dialog", { name: `Call: ${name}` });
    await panel.getByRole("button", { name: "Done: Call them" }).click();
    await panel.getByRole("textbox", { name: "How it went" }).fill("They will come");
    await panel.getByRole("button", { name: "Mark done" }).click();
    await expect(cell).toHaveCount(0);
    if (before) await expect(badge).toHaveText(String(before));
    else await expect(badge).toHaveCount(0);

    // its message is on the record
    await page.goto(`/web/contacts/${contact}`);
    const logged = page.locator(".md-message-notification").first();
    await expect(logged).toContainText("Done: Call them");
    await expect(logged).toContainText("They will come");

    // another one is planned from an empty cell, and moved on
    await rpc(page, "contact.contact", "activity_schedule", [], { summary: "Write", date_deadline: "2030-01-15" }, [contact]);
    await page.goto("/web/contacts?view=activity");
    const row = page.getByRole("row", { name: new RegExp(name) });
    await expect(row.locator(".md-act-planned")).toContainText("2030");
    await page.getByRole("button", { name: `Plan Meeting: ${name}` }).focus();
    await page.keyboard.press("Enter");
    const composer = page.getByRole("group", { name: "New activity" });
    await expect(composer.getByRole("button", { name: "Meeting" })).toHaveAttribute("aria-pressed", "true");
    await composer.getByRole("textbox", { name: "Activity summary" }).fill("Meet up");
    await composer.getByRole("button", { name: "Schedule" }).click();
    await expect(row.getByRole("button", { name: new RegExp(`^Meeting, ${name}: 1`) })).toBeVisible();

    // the record opens from its row
    await row.getByRole("button", { name, exact: true }).click();
    await expect(page.locator(".md-form-title")).toHaveText(name);
  } finally {
    await rpc(page, "contact.contact", "unlink", [], {}, [contact]);
  }
});
