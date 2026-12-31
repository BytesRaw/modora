// SPDX-License-Identifier: Apache-2.0
/** PLAN P26: fields of every kind and with formulas, made in the browser and used at once. */
import { expect, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

test.setTimeout(150_000); // many screens, each on a loaded machine

async function login(page: Page) {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar, .md-phonebar").first()).toBeVisible();
}

/** The fields and changed screens of these tests, gone: those that read others first. */
async function clean(page: Page) {
  const screens = await rpc(page.request, "studio.customization", "search_read", [[["model", "=", "contact.contact"]], ["id"]]);
  if (screens.length) await rpc(page.request, "studio.customization", "action_original", [], screens.map((row: { id: number }) => row.id));
  const made = await rpc(page.request, "sys.custom_field", "search_read", [[["string", "=like", "My %"]], ["id"]]);
  if (made.length) await rpc(page.request, "sys.custom_field", "unlink", [], made.map((row: { id: number }) => row.id));
}

const formulaOf = (page: Page) => page.getByRole("combobox", { name: "Formula" });

/** Types into the formula, as people do. */
async function write(page: Page, text: string) {
  await formulaOf(page).pressSequentially(text, { delay: 15 });
}

test("a formula over lines, written with completion, follows the order while it is edited", async ({ page }) => {
  await login(page);
  try {
    // an amount on the lines, computed too
    await rpc(page.request, "sys.custom_field", "create", [{ model: "shop.order.line", string: "My fee", field_type: "monetary", formula: "subtotal / 10" }]);
    await page.goto("/web/custom-fields");
    await page.getByRole("button", { name: "New", exact: true }).click();
    await page.getByRole("combobox", { name: "Model" }).fill("shop.order");
    await page.getByRole("option", { name: "Shop order", exact: true }).click();
    await page.getByRole("textbox", { name: "Label" }).fill("My pieces");
    await page.getByLabel("Type").selectOption("number");
    await page.getByLabel("Computed by a formula").click();
    await write(page, "sum(line_i");
    await page.getByRole("option", { name: /line_ids/ }).waitFor();
    await page.keyboard.press("Enter");
    await write(page, ".qua");
    await page.getByRole("option", { name: /^Quantity/ }).waitFor();
    await page.keyboard.press("Tab");
    await expect(formulaOf(page)).toHaveValue("sum(line_ids.quantity");
    await write(page, ") * nope");
    const state = page.locator(".md-formula").last().getByRole("status");
    await expect(state).toContainText("nope");
    await page.keyboard.press("Escape");
    for (let i = 0; i < 4; i++) await page.keyboard.press("Backspace");
    await write(page, "2");
    await expect(state).toContainText(/\d+ for SO/); // the result on a real order
    if (process.env.MODORA_SHOTS) await page.screenshot({ path: `${process.env.MODORA_SHOTS}/formula.png` });
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.locator("#f-name")).toHaveText("custom_my_pieces");

    const [order] = await rpc(page.request, "shop.order", "search_read", [[["state", "=", "draft"]], ["id"], 0, 1]);
    const lines = await rpc(page.request, "shop.order.line", "search_read", [[["order_id", "=", order.id]], ["quantity", "price"]]);
    const total = (rows: { quantity: number }[]) => rows.reduce((sum, row) => sum + row.quantity, 0) * 2;
    await page.goto(`/web/shop-orders/${order.id}`);
    const pieces = page.locator("#f-custom_my_pieces");
    await expect(pieces).toHaveText(`${total(lines)}.00`);
    const row = page.locator(".md-record-table tbody tr").first();
    const before = Number(await row.getByLabel("Quantity").inputValue());
    await row.getByLabel("Quantity").fill(String(before + 5));
    await row.getByLabel("Quantity").press("Tab");
    await expect(pieces).toHaveText(`${total(lines) + 10}.00`); // before it is saved
    // the amounts of the lines add up under them
    await expect(page.locator(".md-record-table tfoot")).toBeVisible();
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByRole("button", { name: "Save" })).toBeHidden();
    const [saved] = await rpc(page.request, "shop.order", "read", [["custom_my_pieces", "amount_total"]], [order.id]);
    expect(saved.custom_my_pieces).toBe(total(lines) + 10);
    const fees = await rpc(page.request, "shop.order.line", "search_read", [[["order_id", "=", order.id]], ["custom_my_fee"]]);
    const fee = fees.reduce((sum: number, one: { custom_my_fee: number }) => sum + one.custom_my_fee, 0);
    await expect(page.locator(".md-record-table tfoot")).toContainText(fee.toFixed(2));
    await row.getByLabel("Quantity").fill(String(before));
    await row.getByLabel("Quantity").press("Tab");
    await expect(pieces).toHaveText(`${total(lines)}.00`);
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByRole("button", { name: "Save" })).toBeHidden();
  } finally {
    await clean(page);
  }
});

test("a field of every kind is made in the studio and filled in", async ({ page }) => {
  await login(page);
  const created = await rpc(page.request, "contact.contact", "create", [{ name: "Kinds Kim", email: "kim@example.com" }]);
  const person: number = Array.isArray(created) ? created[0] : created;
  const kinds: Record<string, (dialog: ReturnType<Page["getByRole"]>) => Promise<unknown>> = {
    char: async () => {},
    text: async () => {},
    html: async () => {},
    number: async () => {},
    integer: async (dialog) => {
      await dialog.getByText("Rules").click();
      await dialog.getByLabel("Value of new records").fill("3");
    },
    monetary: async () => {},
    date: async () => {},
    datetime: async () => {},
    boolean: async () => {},
    selection: (dialog) => dialog.getByLabel("Choices").fill("high: High\nlow: Low"),
    email: async () => {},
    phone: async () => {},
    url: async () => {},
    binary: async () => {},
    image: async () => {},
    many2one: (dialog) => dialog.getByRole("combobox", { name: "Links to" }).selectOption("contact.contact"),
    many2many: (dialog) => dialog.getByRole("combobox", { name: "Links to" }).selectOption("contact.tag"),
    one2many: async (dialog) => {
      await dialog.getByRole("combobox", { name: "Records", exact: true }).selectOption("contact.contact");
      await dialog.getByRole("combobox", { name: "Linked by" }).selectOption("custom_my_many2one"); // the one made above
    },
    related: (dialog) => dialog.getByRole("combobox", { name: "Field to show" }).fill("custom_my_many2one.email"),
  };
  try {
    await page.goto(`/web/contacts/${person}`);
    await page.getByRole("button", { name: "Customize this screen" }).click();
    const form = page.getByRole("region", { name: "The form" });
    const panel = page.getByRole("complementary", { name: "Parts and settings" });
    await form.getByRole("button", { name: "Phone, field" }).waitFor();
    for (const [kind, fill] of Object.entries(kinds)) {
      await panel.getByRole("button", { name: "New field…" }).click();
      const dialog = page.getByRole("dialog", { name: "New field" });
      await dialog.getByRole("textbox", { name: "Label", exact: true }).fill(`My ${kind}`);
      await dialog.getByLabel("Kind").selectOption(kind);
      await fill(dialog);
      if (process.env.MODORA_SHOTS && kind === "integer") await page.screenshot({ path: `${process.env.MODORA_SHOTS}/new-field.png` });
      await dialog.getByRole("button", { name: "Add the field" }).click();
      await expect(dialog).toBeHidden();
      await expect(form.getByRole("button", { name: `My ${kind}, field` })).toHaveCount(1);
      await panel.getByRole("button", { name: "Close the settings" }).click(); // the next one goes to the end
    }
    await page.getByRole("toolbar", { name: "Customize" }).getByRole("button", { name: "Save" }).click();
    await expect(form).toBeHidden();

    for (const [kind, value] of Object.entries({ char: "Tea", email: "a@example.com", phone: "+966 1", url: "https://example.com", number: "2.5", integer: "7", monetary: "12.5", text: "Two words" })) {
      await page.getByRole("textbox", { name: `My ${kind}`, exact: true }).fill(value);
    }
    await expect(page.getByRole("textbox", { name: "My email", exact: true })).toHaveAttribute("type", "email");
    await page.getByRole("combobox", { name: "My selection" }).selectOption("low");
    const friend = page.getByRole("combobox", { name: "My many2one" });
    await friend.fill("Kinds");
    await page.getByRole("option", { name: "Kinds Kim" }).click();
    if (process.env.MODORA_SHOTS) await page.screenshot({ path: `${process.env.MODORA_SHOTS}/kinds.png`, fullPage: true });
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByRole("button", { name: "Save", exact: true })).toBeHidden();
    const names = ["char", "email", "number", "integer", "monetary", "selection", "related", "one2many"].map((kind) => `custom_my_${kind}`);
    const [saved] = await rpc(page.request, "contact.contact", "read", [names], [person]);
    expect(saved).toMatchObject({
      custom_my_char: "Tea", custom_my_email: "a@example.com", custom_my_number: 2.5, custom_my_integer: 7,
      custom_my_monetary: 12.5, custom_my_selection: "low", custom_my_related: "kim@example.com", custom_my_one2many: [person],
    });

    // found in the list by one of them
    await page.goto("/web/contacts");
    const search = page.getByLabel("Search", { exact: true });
    await search.fill("Tea");
    await page.getByRole("option", { name: /Search My char for: Tea/ }).click();
    await expect(page.getByText("Kinds Kim").first()).toBeVisible();
  } finally {
    await rpc(page.request, "contact.contact", "unlink", [], [person]);
    await clean(page);
  }
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true, locale: "en-US" });

  test("a formula is written with taps", async ({ page }) => {
    await login(page);
    await page.goto("/web/custom-fields");
    await page.getByRole("button", { name: "New", exact: true }).click();
    await page.getByRole("combobox", { name: "Model" }).fill("contact.contact");
    await page.getByRole("option", { name: "Contact", exact: true }).tap();
    await page.getByLabel("Type").selectOption("integer");
    await page.getByLabel("Computed by a formula").tap();
    await write(page, "count(child_");
    const option = page.getByRole("option", { name: /child_ids/ });
    await option.waitFor();
    const box = await option.boundingBox();
    expect(box && box.x >= 0 && box.x + box.width <= 360 && box.height >= 40).toBeTruthy();
    if (process.env.MODORA_SHOTS) await page.screenshot({ path: `${process.env.MODORA_SHOTS}/formula-phone.png` });
    await option.tap();
    await expect(formulaOf(page)).toHaveValue("count(child_ids");
    await write(page, ")");
    await expect(page.locator(".md-formula").last().getByRole("status")).toContainText(/^\d+ for /);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  });
});
