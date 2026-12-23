// SPDX-License-Identifier: Apache-2.0
/** PLAN P18.6: an administrator adapts the contact form in the browser, by pointer and by
 * keyboard, without typing a technical name; another user sees it at once. */
import { expect, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

async function login(page: Page, name = "admin") {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill(name);
  await page.getByLabel("Password").fill(name);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

const LABEL = `Shoe size ${Date.now() % 100000}`;

test.setTimeout(120_000); // many screens, each on a loaded machine

/** Everything as the modules have it, and the fields of these tests gone. */
async function clean(page: Page) {
  const rows = await rpc(page.request, "studio.customization", "search_read", [[["model", "=", "contact.contact"]], ["id"]]);
  if (rows.length) await rpc(page.request, "studio.customization", "action_original", [], rows.map((row: { id: number }) => row.id));
  const fields = await rpc(page.request, "sys.custom_field", "search_read", [[["string", "=like", "Shoe size%"]], ["id"]]);
  if (fields.length) await rpc(page.request, "sys.custom_field", "unlink", [], fields.map((row: { id: number }) => row.id));
}

test("a new field on a new tab, seen by another user at once", async ({ page, browser }) => {
  await login(page);
  const created = await rpc(page.request, "contact.contact", "create", [{ name: "Studio Stan" }]);
  const person: number = Array.isArray(created) ? created[0] : created;
  const other = await browser.newContext();
  const theirs = await other.newPage();
  try {
    await login(theirs, "demo");
    await theirs.goto(`/web/contacts/${person}`);
    await expect(theirs.getByRole("textbox", { name: "Name", exact: true })).toHaveValue("Studio Stan");
    await expect(theirs.getByRole("button", { name: "Customize this screen" })).toHaveCount(0);

    await page.goto(`/web/contacts/${person}`);
    await page.getByRole("button", { name: "Customize this screen" }).click();
    const form = page.getByRole("region", { name: "The form" });
    const panel = page.getByRole("complementary", { name: "Parts and settings" });
    await expect(form.getByRole("button", { name: "Phone, field" })).toBeVisible();
    if (process.env.MODORA_SHOTS) await page.screenshot({ path: `${process.env.MODORA_SHOTS}/studio-0.png` });

    // a tab, and its title
    await panel.getByRole("button", { name: "Tab", exact: true }).click();
    const settings = panel.getByRole("region", { name: "New tab settings" });
    await settings.getByLabel("Title").fill("Clothing");
    await settings.getByLabel("Title").press("Enter");
    await expect(form.getByRole("tab", { name: "Clothing" })).toHaveAttribute("aria-selected", "true");

    // a new field, into it
    await form.getByRole("button", { name: "Group, group" }).last().click();
    await panel.getByRole("button", { name: "Add into it" }).click();
    await panel.getByRole("button", { name: "New field…" }).click();
    const dialog = page.getByRole("dialog", { name: "New field" });
    await dialog.getByRole("textbox", { name: "Label", exact: true }).fill(LABEL);
    await dialog.getByLabel("Kind").selectOption({ label: "Number" });
    await dialog.getByRole("button", { name: "Add the field" }).click();
    await expect(dialog).toBeHidden();
    const handle = form.getByRole("button", { name: `${LABEL}, field` });
    await expect(handle).toHaveAttribute("aria-pressed", "true");
    await expect(form.getByText("Drop fields here")).toHaveCount(0); // it went into the group

    // an existing field, by pointer: beside it
    await page.setViewportSize({ width: 1280, height: 2400 }); // nothing scrolls while dragging
    await form.getByRole("button", { name: "Tax ID, field" }).dragTo(handle, { targetPosition: { x: 20, y: 2 } });
    const page_ = form.locator(".md-studio-page [data-part^='field:']");
    await expect(page_).toHaveCount(2);
    await expect(page_.first()).toHaveAccessibleName("Tax ID, field");
    await page.setViewportSize({ width: 1280, height: 720 });
    await handle.click();

    // only for people
    const mine = panel.getByRole("region", { name: `${LABEL} settings` });
    await mine.getByRole("group", { name: "Hidden", exact: true }).getByRole("radio", { name: "When…" }).click();
    const rules = page.getByRole("dialog", { name: "Hide it when" });
    await rules.getByRole("combobox", { name: "Field" }).selectOption({ label: "Is a company" });
    await rules.getByRole("button", { name: "Apply" }).click();
    await expect(mine.getByText("Is a company is yes")).toBeVisible();

    if (process.env.MODORA_SHOTS) await page.screenshot({ path: `${process.env.MODORA_SHOTS}/studio-1.png` });
    await page.getByRole("toolbar", { name: "Customize" }).getByRole("button", { name: "Save" }).click();
    await expect(page.getByRole("region", { name: "The form" })).toBeHidden();
    await page.getByRole("tab", { name: "Clothing" }).click();
    await page.getByRole("textbox", { name: LABEL }).fill("43");
    await page.keyboard.press("Tab");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByRole("button", { name: "Save", exact: true })).toBeHidden();

    // the other user's page, open all the time
    await theirs.getByRole("tab", { name: "Clothing" }).click();
    await expect(theirs.getByRole("textbox", { name: LABEL })).toHaveValue("43.00");
    await theirs.getByRole("switch", { name: "Is a company" }).click();
    await expect(theirs.getByRole("textbox", { name: LABEL })).toHaveCount(0);

    // without any customization
    await theirs.goto(`/web/contacts/${person}?studio=off`);
    await expect(theirs.getByText("Screens are shown without the changes")).toBeVisible();
    await expect(theirs.getByRole("tab", { name: "Clothing" })).toHaveCount(0);
    await theirs.getByRole("button", { name: "Show them" }).click();
    await expect(theirs.getByRole("tab", { name: "Clothing" })).toBeVisible();
  } finally {
    await other.close();
    await clean(page);
    await rpc(page.request, "contact.contact", "unlink", [], [person]);
  }
});

test("by keyboard: move, remove, bring back, undo, and the original again", async ({ page }) => {
  await login(page);
  const [person] = await rpc(page.request, "contact.contact", "search", [[], 0, 1]);
  try {
    await page.goto(`/web/contacts/${person}`);
    await page.getByRole("button", { name: "Customize this screen" }).press("Enter");
    const form = page.getByRole("region", { name: "The form" });
    const tools = page.getByRole("toolbar", { name: "Customize" });
    const order = async () => (await form.locator("[data-part^='field:']").evaluateAll((all) => all.map((one) => (one as HTMLElement).dataset.part))).filter((one) => /:(email|phone|mobile)$/.test(one ?? ""));
    const mobile = form.getByRole("button", { name: "Mobile, field" });
    await mobile.press("Alt+ArrowUp");
    await expect.poll(order).toEqual(["field:email", "field:mobile", "field:phone"]);
    await expect(mobile).toBeFocused();
    await mobile.press("Alt+ArrowUp");
    await expect.poll(order).toEqual(["field:mobile", "field:email", "field:phone"]);
    await form.getByRole("button", { name: "Email, field" }).press("Delete");
    await expect.poll(order).toEqual(["field:mobile", "field:phone"]);
    await expect(tools.getByRole("status")).toHaveText("3 unsaved changes");
    await tools.getByRole("button", { name: "Undo" }).press("Enter");
    await expect.poll(order).toEqual(["field:mobile", "field:email", "field:phone"]);
    await form.getByRole("button", { name: "Email, field" }).press("Delete");
    await expect.poll(order).toEqual(["field:mobile", "field:phone"]);
    await tools.getByRole("button", { name: "Save" }).press("Enter");
    await expect(form).toBeHidden();
    await expect(page.getByRole("textbox", { name: "Email" })).toHaveCount(0);

    // bring the field back, then everything
    await page.getByRole("button", { name: "Customize this screen" }).press("Enter");
    await page.getByRole("list", { name: "Removed" }).getByRole("button", { name: "Bring back" }).press("Enter");
    await expect.poll(order).toEqual(["field:mobile", "field:email", "field:phone"]);
    await tools.getByRole("button", { name: "Undo" }).press("Enter");
    await tools.getByRole("button", { name: "Back to the original" }).press("Enter");
    await page.getByRole("alertdialog").or(page.getByRole("dialog")).getByRole("button", { name: "Back to the original" }).press("Enter");
    await expect.poll(order).toEqual(["field:email", "field:phone", "field:mobile"]);
    await tools.getByRole("button", { name: "Close" }).press("Enter");
    await expect(page.getByRole("textbox", { name: "Email" })).toBeVisible();
  } finally {
    await clean(page);
  }
});
