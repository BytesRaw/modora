// SPDX-License-Identifier: Apache-2.0
/** PLAN P11.10: an administrator adds a field to contacts in Settings, then filters and groups by it. */
import { expect, test } from "@playwright/test";
import { rpc } from "./rpc";

test("a custom field is added, filled, searched and grouped without a restart", async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();

  // Settings › Technical › Custom fields: a text field on contacts
  await page.locator(".md-app-tile", { hasText: "Settings" }).click();
  await page.getByRole("navigation", { name: "Menu" }).getByRole("link", { name: "Custom fields" }).click();
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Custom fields");
  await page.getByRole("button", { name: "New" }).click();
  // the model is found by the name people know or by its technical one, and can be opened
  const model = page.getByRole("combobox", { name: "Model" });
  await expect(page.locator("label.md-required", { hasText: "Model" })).toBeVisible();
  await model.fill("contact.con");
  const offered = page.getByRole("listbox", { name: "Model" }).getByRole("option");
  await expect(offered).toHaveText(["Contact"]); // not the wizards of contacts
  await offered.first().click();
  await expect(model).toHaveValue("Contact");
  await page.getByRole("textbox", { name: "Label" }).fill("Loyalty tier");
  // a formula shows once the field is to have one, and never for a field people fill in
  const formula = page.getByRole("combobox", { name: "Formula" });
  const computed = page.getByLabel("Computed by a formula");
  await expect(formula).toBeHidden();
  await computed.click();
  await expect(formula).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Default" })).toBeHidden();
  await computed.click();
  await expect(formula).toBeHidden();
  await page.getByRole("textbox", { name: "Technical name" }).fill("loyalty_tier");
  await page.getByRole("button", { name: "Save" }).click();
  // the prefix is put before it, and what cannot change is not offered for it
  await expect(page.locator("#f-name")).toHaveText("custom_loyalty_tier");
  await expect(computed).toBeHidden();
  await expect(page.getByLabel("Type")).toBeHidden();
  await page.getByRole("button", { name: "Contact", exact: true }).click();
  const about = page.getByRole("dialog", { name: "Contact" });
  await expect(about.getByText("contact.contact", { exact: true }).first()).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(about).toBeHidden();

  // the contact form and list show it at once
  await page.goto("/web");
  await page.locator(".md-app-tile", { hasText: "Contacts" }).click();
  await page.locator(".md-switcher").getByRole("radio", { name: "List" }).click();
  const rows = page.locator("tr.md-record");
  await expect(rows.first()).toBeVisible();
  await expect(page.locator("thead")).toContainText("Loyalty tier");
  for (const index of [0, 1]) {
    await rows.nth(index).click();
    await page.getByRole("textbox", { name: "Loyalty tier" }).fill("Gold");
    await page.getByRole("textbox", { name: "Loyalty tier" }).press("Tab");
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByRole("button", { name: "Save" })).toBeHidden();
    await page.goBack();
    await expect(rows.first()).toBeVisible();
  }

  // a search on the field
  const search = page.getByLabel("Search", { exact: true });
  await search.fill("Gold");
  await page.getByRole("option", { name: /Search Loyalty tier for: Gold/ }).click();
  await expect(rows).toHaveCount(2);
  await expect(rows.first()).toContainText("Gold");
  await page.getByRole("button", { name: "Remove facet" }).click();

  // grouped by the field
  await page.getByRole("button", { name: "Filters and grouping" }).click();
  await page.getByRole("checkbox", { name: "Loyalty tier" }).click();
  await page.keyboard.press("Escape");
  await expect(page.locator(".md-group-header", { hasText: "Gold" }).locator(".md-group-count")).toHaveText("2");

  // removed again: the column goes and later tests see the contacts as before
  await page.goto("/web/custom-fields");
  await page.locator("tr.md-record", { hasText: "Loyalty tier" }).click();
  await page.getByRole("button", { name: "Delete" }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
  await expect(page.locator("tr.md-record", { hasText: "Loyalty tier" })).toHaveCount(0);
  await page.goto("/web/contacts");
  await page.locator(".md-switcher").getByRole("radio", { name: "List" }).click();
  await expect(rows.first()).toBeVisible();
  await expect(page.locator("thead")).not.toContainText("Loyalty tier");
});

test("what may be written for a field is offered and explained", async ({ page }) => {
  const shot = async (name: string, part = "body") => {
    if (process.env.MODORA_SHOTS) await page.locator(part).screenshot({ path: `${process.env.MODORA_SHOTS}/${name}.png` });
  };
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
  await page.goto("/web/custom-fields");
  await page.getByRole("button", { name: "New", exact: true }).click();
  const help = page.getByRole("tab", { name: "Help" });
  await expect(page.getByRole("tab", { name: "Rules" })).toBeVisible();
  await expect(help).toBeHidden(); // of no model yet
  await page.getByRole("combobox", { name: "Model" }).fill("contact.con");
  await page.getByRole("option", { name: "Contact", exact: true }).click();
  await page.getByRole("textbox", { name: "Label" }).fill("Follow-up");
  await page.getByLabel("Type").selectOption("date");

  // the default value is completed, and says what it gives
  const initial = page.getByRole("combobox", { name: "Default" });
  await initial.click();
  await initial.pressSequentially("add");
  await expect(page.getByRole("listbox", { name: "What can follow" }).getByRole("option")).toHaveText([/add_months\(today, 1\)/]);
  await shot("default");
  await initial.press("Enter");
  await initial.pressSequentially("today, 1)");
  await expect(page.locator("#f-default_value").getByRole("status")).toHaveText(/^New records get .*\d/);

  // the help has what works there, and with a formula all of it and the fields
  await help.click();
  const dates = page.getByRole("region", { name: "Dates" });
  await expect(dates).toContainText("add_months(today, 1)");
  await expect(page.getByRole("region", { name: "Fields" })).toBeHidden();
  await shot("help-default", ".md-guide");
  await page.getByLabel("Computed by a formula").click();
  await expect(page.getByRole("region", { name: "Fields" })).toContainText("country_id");
  await expect(page.getByRole("region", { name: "Lists" })).toContainText("sum(line_ids.quantity)");
  await expect(page.getByRole("tab", { name: "Rules" })).toBeHidden();
  await shot("help-formula", ".md-guide");
  await page.getByLabel("Type").selectOption("image"); // neither a formula nor a default
  await expect(help).toBeHidden();
  await expect(page.getByRole("tab", { name: "Rules" })).toBeVisible(); // nothing is computed any more
});

test("a required field is asked for, also on records made before it, and a default may be a formula", async ({ page }) => {
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
  const made = await rpc(page.request, "contact.contact", "create", [{ name: "Before Bea" }]);
  const person: number = Array.isArray(made) ? made[0] : made;
  try {
    // a link, whose model is searched for, and a moment that starts as now
    await page.goto("/web/custom-fields");
    await page.getByRole("button", { name: "New", exact: true }).click();
    await page.getByRole("combobox", { name: "Model" }).fill("contact.con");
    await page.getByRole("option", { name: "Contact", exact: true }).click();
    await page.getByRole("textbox", { name: "Label" }).fill("Sure manager");
    await page.getByLabel("Type").selectOption("many2one");
    await page.getByRole("combobox", { name: "Linked model" }).fill("auth.us");
    await page.getByRole("option", { name: "User", exact: true }).click();
    await page.getByLabel("Required").click();
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.locator("#f-name")).toHaveText("custom_sure_manager");
    await expect(page.getByRole("button", { name: "User", exact: true })).toBeVisible();
    const field = { model: "contact.contact", required: true };
    await rpc(page.request, "sys.custom_field", "create", [{ ...field, string: "Sure tier", field_type: "selection", selection: "gold: Gold" }]);
    await rpc(page.request, "sys.custom_field", "create", [{ ...field, string: "Sure moment", field_type: "datetime", default_value: "now()" }]);

    await page.goto(`/web/contacts/${person}`);
    const alert = page.locator("form.md-form").getByRole("alert");
    const save = page.getByRole("button", { name: "Save" });
    await page.getByRole("textbox", { name: "Job position" }).fill("Baker");
    await page.keyboard.press("Tab");
    await save.click();
    await expect(alert).toHaveText("To fill in: Sure manager, Sure tier, Sure moment.");
    await page.getByLabel("Sure tier").selectOption("gold");
    await expect(alert).toHaveText("To fill in: Sure manager, Sure moment.");
    const [kept] = await rpc(page.request, "contact.contact", "read", [["function"]], [person]);
    expect(kept.function).toBeFalsy(); // it was not saved
    await page.getByRole("button", { name: "Discard" }).click();
    await expect(alert).toBeHidden();

    // a new record is asked for the same, but the moment is there
    await page.goto("/web/contacts/new");
    await page.getByRole("textbox", { name: "Name", exact: true }).fill("After Abe");
    await save.click();
    await expect(alert).toHaveText("To fill in: Sure manager, Sure tier.");
  } finally {
    const rows = await rpc(page.request, "sys.custom_field", "search_read", [[["string", "=like", "Sure %"]], ["id"]]);
    if (rows.length) await rpc(page.request, "sys.custom_field", "unlink", [], rows.map((row: { id: number }) => row.id));
    await rpc(page.request, "contact.contact", "unlink", [], [person]);
  }
});
