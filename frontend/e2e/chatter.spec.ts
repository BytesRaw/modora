// SPDX-License-Identifier: Apache-2.0
/**
 * The chatter on the component library (PLAN P16.8): posting, noting, scheduling, editing and
 * finishing an activity, by mouse, by keyboard alone, and by touch on a phone.
 */
import { type APIRequestContext, expect, type Locator, type Page, test } from "@playwright/test";

async function login(page: Page) {
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

async function rpc(request: APIRequestContext, model: string, method: string, args: unknown[] = [], ids: number[] = []) {
  const info = await (await request.get("/web/session/info")).json();
  const response = await request.post(`/rpc/${model}/${method}`, {
    headers: { "X-CSRF-Token": info.csrf_token },
    data: { ids, args, kwargs: {}, context: {} },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

/** A draft order of its own for the test (orders have a chatter), opened in its form;
 * removed afterwards. */
async function openContact(page: Page, name: string): Promise<() => Promise<void>> {
  const [customer] = await rpc(page.request, "contact.contact", "search", [[], 0, 1]);
  const created = await rpc(page.request, "shop.order", "create", [{ customer_id: customer, note: name }]);
  const id: number = Array.isArray(created) ? created[0] : created;
  await page.goto(`/web/shop-orders/${id}`);
  await expect(page.getByRole("toolbar", { name: "Write" })).toBeVisible();
  return async () => {
    await rpc(page.request, "shop.order", "unlink", [], [id]);
  };
}

const activityOf = (page: Page, text: string): Locator => page.locator(".md-activity", { hasText: text });

test("post, note, schedule, edit and finish an activity by mouse", async ({ page }) => {
  await login(page);
  const remove = await openContact(page, `Chatter mouse ${Date.now().toString(36)}`);
  try {
    const modes = page.getByRole("toolbar", { name: "Write" });
    await modes.getByRole("button", { name: "Send message" }).click();
    await expect(modes.getByRole("button", { name: "Send message" })).toHaveAttribute("aria-pressed", "true");
    await page.getByRole("textbox", { name: "Message" }).fill("Hello from the mouse");
    await page.getByRole("button", { name: "Send", exact: true }).click();
    await expect(page.locator(".md-message-comment", { hasText: "Hello from the mouse" })).toBeVisible();

    // a team note: violet, with a lock and "Team only"
    await modes.getByRole("button", { name: "Log note" }).click();
    await expect(page.getByRole("group", { name: "New note" })).toContainText("Team only");
    await page.getByRole("textbox", { name: "Note" }).fill("Only for us");
    await page.getByRole("button", { name: "Log", exact: true }).click();
    const note = page.locator(".md-message-note", { hasText: "Only for us" });
    await expect(note).toContainText("Team only");

    // an activity: its kind by icon button, the date picker, the user field
    await modes.getByRole("button", { name: "Activity" }).click();
    await page.getByRole("toolbar", { name: "Activity kind" }).getByRole("button", { name: "Meeting" }).click();
    await page.getByRole("textbox", { name: "Activity summary" }).fill("Plan the visit");
    await page.getByRole("textbox", { name: "Due date" }).fill("2030-01-15");
    await page.getByRole("textbox", { name: "Due date" }).press("Tab");
    const user = page.getByRole("combobox", { name: "Assigned to" });
    await user.fill("Admin");
    await page.getByRole("option", { name: /Administrator/ }).click();
    await page.getByRole("button", { name: "Schedule" }).click();
    const activity = activityOf(page, "Plan the visit");
    await expect(activity).toContainText("2030-01-15");
    await expect(activity.locator(".md-activity-kind")).toHaveText("Meeting");

    // edited: the composer opens with its values
    await activity.getByRole("button", { name: "Edit Plan the visit" }).click();
    await expect(page.getByRole("textbox", { name: "Activity summary" })).toHaveValue("Plan the visit");
    await page.getByRole("textbox", { name: "Activity summary" }).fill("Plan the visit again");
    await page.getByRole("button", { name: "Save the activity" }).click();
    const edited = activityOf(page, "Plan the visit again");
    await expect(edited).toContainText("2030-01-15");

    await edited.getByRole("button", { name: "Done", exact: true }).click();
    await expect(edited).toBeHidden();
    await expect(page.locator(".md-message-notification").first()).toContainText("Plan the visit again");
  } finally {
    await remove();
  }
});

test("files go with a message and with a note", async ({ page }) => {
  await login(page);
  const remove = await openContact(page, `Chatter files ${Date.now().toString(36)}`);
  try {
    const modes = page.getByRole("toolbar", { name: "Write" });
    const picture = { name: "roof.png", mimeType: "image/png", buffer: await page.screenshot() };
    await modes.getByRole("button", { name: "Send message" }).click();
    const composer = page.getByRole("group", { name: "New message" });
    const send = composer.getByRole("button", { name: "Send", exact: true });
    await expect(send).toBeDisabled();
    await composer.getByLabel("Files to send").setInputFiles([picture, { name: "wrong.txt", mimeType: "text/plain", buffer: Buffer.from("no") }]);
    await composer.getByRole("button", { name: "Leave out wrong.txt" }).click();
    await expect(composer.getByRole("listitem")).toHaveCount(1);
    await expect(composer).not.toContainText("Sending…");
    if (process.env.MODORA_SHOTS) await composer.screenshot({ path: `${process.env.MODORA_SHOTS}/chatter-composer.png` });
    await send.click(); // a file needs no words
    const message = page.locator(".md-message-comment").first();
    await message.getByRole("img", { name: "roof.png" }).click();
    await expect(page.getByRole("dialog").getByRole("img", { name: "roof.png" })).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(message).not.toContainText("wrong.txt");

    // dropped on a note
    await modes.getByRole("button", { name: "Log note" }).click();
    await page.getByRole("textbox", { name: "Note" }).fill("The seats");
    const note = page.getByRole("group", { name: "New note" });
    const dropped = await page.evaluateHandle(() => {
      const data = new DataTransfer();
      data.items.add(new File(["seat,name\n12,Ann"], "seats.csv", { type: "text/csv" }));
      return data;
    });
    await note.dispatchEvent("dragover", { dataTransfer: dropped });
    await note.dispatchEvent("drop", { dataTransfer: dropped });
    await expect(note.getByRole("list", { name: "Kept with the note" })).toContainText("seats.csv");
    await expect(note).not.toContainText("Sending…");
    await note.getByRole("button", { name: "Log", exact: true }).click();
    const kept = page.locator(".md-message-note", { hasText: "The seats" });
    await kept.getByRole("link", { name: /seats\.csv/ }).click();
    await expect(page.getByRole("dialog").getByRole("cell", { name: "Ann" })).toBeVisible();
    if (process.env.MODORA_SHOTS) await page.screenshot({ path: `${process.env.MODORA_SHOTS}/viewer-table.png` });
    await page.keyboard.press("Escape");
    await expect(note).toHaveCount(0);
    if (process.env.MODORA_SHOTS) await page.screenshot({ path: `${process.env.MODORA_SHOTS}/chatter-files.png` });
  } finally {
    await remove();
  }
});

test("files are added to the record without a message, and one's own files and notes deleted", async ({ page }) => {
  await login(page);
  const remove = await openContact(page, `Record files ${Date.now().toString(36)}`);
  try {
    const modes = page.getByRole("toolbar", { name: "Write" });
    await modes.getByRole("button", { name: "Files" }).click();
    const files = page.getByRole("group", { name: "Files" });
    await expect(files).toContainText("No files yet");
    await files.getByLabel("Files to add").setInputFiles([
      { name: "roof.png", mimeType: "image/png", buffer: await page.screenshot() },
      { name: "contract.txt", mimeType: "text/plain", buffer: Buffer.from("signed") },
    ]);
    const rows = files.getByRole("listitem");
    await expect(rows).toHaveCount(2);
    await expect(modes.getByRole("button", { name: "Files" })).toContainText("2");
    await expect(rows.filter({ hasText: "contract.txt" })).toContainText("Administrator");
    await expect(page.locator(".md-message")).toHaveCount(0); // nothing is posted
    if (process.env.MODORA_SHOTS) await page.getByRole("region", { name: "Discussion" }).screenshot({ path: `${process.env.MODORA_SHOTS}/files.png` });
    await rows.getByRole("link", { name: /contract\.txt/ }).click();
    await expect(page.getByRole("dialog").locator("pre")).toHaveText("signed");
    await page.keyboard.press("Escape");

    await rows.getByRole("button", { name: "Delete contract.txt" }).click();
    const question = page.getByRole("alertdialog");
    if (process.env.MODORA_SHOTS) await page.screenshot({ path: `${process.env.MODORA_SHOTS}/files-delete.png` });
    await question.getByRole("button", { name: "Cancel" }).click();
    await expect(rows).toHaveCount(2);
    await rows.getByRole("button", { name: "Delete contract.txt" }).click();
    await question.getByRole("button", { name: "Delete", exact: true }).click();
    await expect(rows).toHaveCount(1);

    // a note with a file: both are among the record's, and both go
    await modes.getByRole("button", { name: "Log note" }).click();
    await page.getByLabel("Files to keep").setInputFiles({ name: "wrong.txt", mimeType: "text/plain", buffer: Buffer.from("x") });
    await page.getByRole("textbox", { name: "Note" }).fill("Not for this order");
    await page.getByRole("button", { name: "Log", exact: true }).click();
    const note = page.locator(".md-message-note");
    await expect(note).toContainText("wrong.txt");
    await expect(modes.getByRole("button", { name: "Files" })).toContainText("2");
    await note.getByRole("button", { name: "Delete note" }).click();
    await question.getByRole("button", { name: "Delete", exact: true }).click();
    await expect(note).toContainText("Note deleted");
    await expect(note).not.toContainText("Not for this order");
    await expect(note.getByRole("button", { name: "Delete note" })).toHaveCount(0);
    await expect(modes.getByRole("button", { name: "Files" })).toContainText("1");
    // on a phone every button of the bar is in sight
    await modes.getByRole("button", { name: "Files" }).click();
    await page.setViewportSize({ width: 390, height: 844 });
    await modes.evaluate((bar) => bar.scrollIntoView({ block: "center" })); // the page, not the bar
    await expect(modes.getByRole("button", { name: "Files" })).toBeInViewport({ ratio: 1 });
    await expect.poll(() => modes.evaluate((bar) => bar.scrollWidth - bar.clientWidth)).toBe(0);
    if (process.env.MODORA_SHOTS) {
      await page.waitForTimeout(500);
      await page.getByRole("region", { name: "Discussion" }).screenshot({ path: `${process.env.MODORA_SHOTS}/files-phone.png` });
    }
  } finally {
    await remove();
  }
});

test("the chatter by keyboard alone", async ({ page }) => {
  await login(page);
  const remove = await openContact(page, `Chatter keys ${Date.now().toString(36)}`);
  try {
    const modes = page.getByRole("toolbar", { name: "Write" });
    // the bar is one tab stop; the arrow keys move inside it
    await modes.getByRole("button", { name: "Send message" }).focus();
    await page.keyboard.press("ArrowRight");
    await expect(modes.getByRole("button", { name: "Log note" })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("textbox", { name: "Note" })).toBeFocused();
    await page.keyboard.type("Typed note");
    await page.keyboard.press("Tab"); // Attach files
    await expect(page.getByRole("button", { name: "Attach files" })).toBeFocused();
    await page.keyboard.press("Tab"); // Cancel
    await page.keyboard.press("Tab"); // Log
    await page.keyboard.press("Enter");
    await expect(page.locator(".md-message-note", { hasText: "Typed note" })).toBeVisible();

    // the kinds answer late (as on a busy server): the composer still opens with them
    await page.route("**/rpc/mail.activity.kind/search_read", async (route) => {
      await new Promise((done) => setTimeout(done, 800));
      await route.continue();
    });
    await modes.getByRole("button", { name: "Log note" }).focus();
    await page.keyboard.press("ArrowRight");
    await expect(modes.getByRole("button", { name: "Activity" })).toBeFocused();
    await page.keyboard.press("Enter");
    const kinds = page.getByRole("toolbar", { name: "Activity kind" });
    const summary = page.getByRole("textbox", { name: "Activity summary" });
    await expect(summary).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(kinds.getByRole("button").first()).toBeFocused();
    await page.keyboard.press("End");
    await page.keyboard.press("Enter");
    await expect(kinds.getByRole("button", { pressed: true })).toHaveCount(1);
    await page.keyboard.press("Tab");
    await expect(summary).toBeFocused();
    await page.keyboard.type("Keyboard task");
    await page.keyboard.press("Enter");
    const activity = activityOf(page, "Keyboard task");
    await expect(activity).toBeVisible();

    await activity.getByRole("button", { name: "Edit Keyboard task" }).focus();
    await page.keyboard.press("Enter");
    await expect(summary).toBeFocused();
    await page.keyboard.press("End");
    await page.keyboard.type(" done well");
    await page.keyboard.press("Enter");
    const edited = activityOf(page, "Keyboard task done well");
    await expect(edited).toBeVisible();
    await edited.getByRole("button", { name: "Done", exact: true }).focus();
    await page.keyboard.press("Enter");
    await expect(edited).toBeHidden();
  } finally {
    await remove();
  }
});

test.describe("touch", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("the chatter by touch on a phone: words always show, at least 44 px high", async ({ page }) => {
    await login(page);
    const remove = await openContact(page, `Chatter touch ${Date.now().toString(36)}`);
    try {
      const modes = page.getByRole("toolbar", { name: "Write" });
      const send = modes.getByRole("button", { name: "Send message" });
      await send.scrollIntoViewIfNeeded();
      // below the sheet and without hover: the text shows, the height stays 44 px
      await expect(send).toContainText("Send message");
      expect(await send.locator(".md-icon-btn-label").evaluate((el) => el.getBoundingClientRect().width)).toBeGreaterThan(40);
      expect((await send.boundingBox())?.height).toBeGreaterThanOrEqual(44);

      await send.tap();
      await page.getByRole("textbox", { name: "Message" }).fill("Tapped message");
      await page.getByRole("button", { name: "Send", exact: true }).tap();
      await expect(page.locator(".md-message-comment", { hasText: "Tapped message" })).toBeVisible();

      await modes.getByRole("button", { name: "Activity" }).tap();
      await page.getByRole("toolbar", { name: "Activity kind" }).getByRole("button", { name: "Call" }).tap();
      await page.getByRole("textbox", { name: "Activity summary" }).fill("Tapped call");
      await page.getByRole("button", { name: "Schedule" }).tap();
      const activity = activityOf(page, "Tapped call");
      await activity.getByRole("button", { name: "Edit Tapped call" }).tap();
      await page.getByRole("textbox", { name: "Activity summary" }).fill("Tapped call back");
      await page.getByRole("button", { name: "Save the activity" }).tap();
      const edited = activityOf(page, "Tapped call back");
      await edited.getByRole("button", { name: "Done", exact: true }).tap();
      await expect(edited).toBeHidden();
    } finally {
      await remove();
    }
  });
});
