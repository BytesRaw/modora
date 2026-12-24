// SPDX-License-Identifier: Apache-2.0
/** PLAN P13.10: a meeting planned from a contact, answered from a mail client; events moved and
 * resized in the week; the event of a meeting activity. */
import { expect, type Page, test } from "@playwright/test";
import { answer, calendarOf, sentTo } from "./mail";
import { rpc } from "./rpc";

test.use({ locale: "en-US", timezoneId: "UTC" });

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

async function guest(page: Page) {
  const key = Date.now().toString(36);
  const email = `guest-${key}@client.example`;
  const made = await rpc(page.request, "contact.contact", "create", [{ name: `Guest ${key}`, email }]);
  return { id: (Array.isArray(made) ? made[0] : made) as number, name: `Guest ${key}`, email };
}

const today = new Date().toISOString().slice(0, 10);

test("an invitation sent from a contact is accepted from a mail client", async ({ page }) => {
  await login(page);
  const contact = await guest(page);
  await page.goto(`/web/contacts/${contact.id}`);
  await page.getByRole("button", { name: /Meetings$/ }).click();
  await page.getByRole("button", { name: "New", exact: true }).first().click();
  // the contact takes part from the start
  const people = page.getByRole("tabpanel", { name: "Attendees" });
  const attendee = people.getByRole("combobox").first();
  await expect(attendee).toHaveValue(contact.name);
  const title = `Kick-off with ${contact.name}`;
  await page.getByRole("textbox", { name: "Title" }).fill(title);
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.locator(".md-form-title")).toHaveText(title);
  await expect(people).toContainText("No answer yet");
  await page.getByRole("button", { name: "Send invitations" }).click();
  await expect(page.getByRole("button", { name: "Send invitations" })).toHaveCount(0);

  await expect.poll(() => sentTo(contact.email).length, { timeout: 20_000 }).toBe(1);
  const [invitation] = sentTo(contact.email);
  expect(calendarOf(invitation)).toContain("METHOD:REQUEST");
  await answer(page.request, invitation, contact.email, "ACCEPTED");
  // the open page follows the event: the answer shows without a reload
  await expect(people.locator("tr", { hasText: contact.email })).toContainText("Accepted");
  await expect(page.locator(".md-chatter")).toContainText(contact.name);
  await rpc(page.request, "contact.contact", "unlink", [], [contact.id]);
});

test("events move and get longer in the week", async ({ page }) => {
  await login(page);
  const name = `Drag ${Date.now().toString(36)}`;
  const made = await rpc(page.request, "agenda.event", "create", [{ name, start: `${today}T10:00:00`, stop: `${today}T11:00:00`, tz: "UTC" }]);
  const id: number = Array.isArray(made) ? made[0] : made;
  await page.goto("/web/my-events");
  const event = page.locator(".md-cal-event", { hasText: name });
  await expect(event).toBeVisible();
  await event.scrollIntoViewIfNeeded();
  const read = async () => {
    const [row] = await rpc(page.request, "agenda.event", "read", [["start", "stop"]], [id]);
    return `${row.start.slice(11, 16)}-${row.stop.slice(11, 16)}`;
  };

  // an hour longer, by its lower edge
  let box = (await event.boundingBox())!;
  const hour = box.height + 2;
  const drag = async (from: number, to: number) => {
    const x = box.x + box.width / 2; // it is narrower once it shares its hours with another event
    await page.mouse.move(x, from);
    await page.mouse.down();
    await page.mouse.move(x, from + 8);
    await page.mouse.move(x, to, { steps: 5 });
    await page.mouse.up();
  };
  await drag(box.y + box.height - 3, box.y + box.height - 3 + hour);
  await expect.poll(read).toBe("10:00-12:00");
  await expect.poll(async () => Math.round((await event.boundingBox())!.height / hour)).toBe(2);

  // an hour later, by the middle
  box = (await event.boundingBox())!;
  await drag(box.y + box.height / 2, box.y + box.height / 2 + hour);
  await expect.poll(read).toBe("11:00-13:00");
  await rpc(page.request, "agenda.event", "unlink", [], [id]);
});

test("a meeting activity opens its event", async ({ page }) => {
  await login(page);
  const contact = await guest(page);
  await rpc(page.request, "contact.contact", "activity_schedule", ["Present the offer", today, null, null, "mail.kind_meeting"], [contact.id]);
  await page.goto(`/web/contacts/${contact.id}`);
  await page.getByRole("link", { name: "Open Present the offer" }).click();
  await expect(page.locator(".md-form-title")).toHaveText("Present the offer");
  await page.getByRole("button", { name: /About$/ }).click();
  await expect(page.locator(".md-form-title")).toHaveText(contact.name);
  await rpc(page.request, "contact.contact", "unlink", [], [contact.id]);
});

test("another calendar program reads the feed at its secret address", async ({ page }) => {
  await login(page);
  await page.goto("/web/my-events");
  await page.getByRole("link", { name: "Calendar feed" }).click();
  await page.getByRole("button", { name: "Create a new address" }).click();
  await page.getByRole("alertdialog").getByRole("button").last().click();
  const address = page.getByText(/\/agenda\/feed\/[\w-]+\.ics$/);
  await expect(address).toBeVisible();
  const path = new URL((await address.textContent()) as string).pathname;
  const file = await (await page.context().browser()!.newContext()).request.get(new URL(path, page.url()).href);
  expect(file.headers()["content-type"]).toContain("text/calendar");
  expect(await file.text()).toContain("BEGIN:VCALENDAR");
});
