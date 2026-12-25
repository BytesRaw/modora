// SPDX-License-Identifier: Apache-2.0
/** PLAN P19: the lines of a record, in their form, on boards and by page. */
import { expect, type Page, type Request, test } from "@playwright/test";
import { rpc } from "./rpc";

async function login(page: Page) {
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

test.beforeEach(async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await login(page);
});

const lineRows = (page: Page) => page.locator("[data-field='line_ids'] tbody tr");

async function newOrder(page: Page) {
  await page.goto("/web/shop.action_orders/new");
  await expect(page.getByRole("combobox", { name: "Customer" })).toBeVisible();
}

test("a new order gets a line with deliveries through forms, saved in one call", async ({ page }) => {
  const before = await rpc(page.request, "shop.order", "search_count", [[]]);
  await newOrder(page);

  // the line in place, then its form: the deliveries wait for the customer of the order
  await page.getByRole("button", { name: "Add a line" }).click();
  const row = lineRows(page).last();
  await row.getByLabel("Product").fill("Chair");
  await row.getByLabel("Quantity").fill("10");
  await row.getByLabel("Unit price").fill("20");
  await row.getByLabel("Unit price").press("Tab");
  // the server computes the line and the order while nothing is saved
  await expect(row).toContainText("200.00");
  await expect(page.locator("#f-amount_total").first()).toContainText("200.00");
  await row.getByRole("button", { name: "Open line 1" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("tab", { name: "Notes" })).toBeVisible();
  await expect(dialog.getByRole("tab", { name: "Deliveries" })).toHaveCount(0);
  await expect(dialog.getByLabel("Product")).toHaveValue("Chair");
  await dialog.getByRole("button", { name: "Cancel" }).click();

  const customer = page.getByRole("combobox", { name: "Customer" });
  await customer.fill("Alice");
  await page.getByRole("option", { name: "Bluefin Logistics, Alice Martin" }).click();
  await row.getByRole("button", { name: "Open line 1" }).click();
  await dialog.getByRole("tab", { name: "Deliveries" }).click();
  await expect(dialog.locator("#f-quantity_unplanned")).toContainText("10");
  for (const [index, quantity] of ["4", "5"].entries()) {
    await dialog.getByRole("button", { name: "Add a line" }).click();
    const delivery = dialog.locator("[data-field='delivery_ids'] tbody tr").nth(index);
    await delivery.getByLabel("Quantity").fill(quantity);
    await delivery.getByLabel("Quantity").press("Tab");
  }
  await expect(dialog.locator("#f-quantity_unplanned")).toContainText("1");
  await dialog.getByRole("tab", { name: "Notes" }).click();
  await dialog.locator("textarea").fill("Fragile");
  await dialog.getByRole("button", { name: "Done", exact: true }).click();
  await expect(dialog).toHaveCount(0);

  // nothing is written until the order is saved, by one call
  expect(await rpc(page.request, "shop.order", "search_count", [[]])).toBe(before);
  const writes: string[] = [];
  const watch = (request: Request) => {
    const method = request.url().split("/").at(-1) ?? "";
    if (["save", "create", "write", "unlink"].includes(method)) writes.push(request.url());
  };
  page.on("request", watch);
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".md-form-title")).toHaveText(/^SO\d{5}$/);
  page.off("request", watch);
  expect(writes).toHaveLength(1);
  const [id] = await rpc(page.request, "shop.order", "search", [[], 0, 1, "id desc"]);
  const spec = { amount_total: {}, line_ids: { fields: { product: {}, note: {}, quantity: {}, delivery_ids: { fields: { quantity: {} } } } } };
  const [saved] = await rpc(page.request, "shop.order", "read_spec", [spec], [id]);
  expect(saved.amount_total).toBe(200);
  expect(saved.line_ids).toMatchObject([{ product: "Chair", note: "Fragile", quantity: 10, delivery_ids: [{ quantity: 4 }, { quantity: 5 }] }]);

  // the saved line again: one delivery is changed, one removed, and the note stays as it is
  await lineRows(page).getByRole("button", { name: "Open line 1" }).click();
  const deliveries = dialog.locator("[data-field='delivery_ids'] tbody tr");
  await expect(deliveries).toHaveCount(2);
  await deliveries.first().getByLabel("Quantity").fill("6");
  await deliveries.first().getByLabel("Quantity").press("Tab");
  await deliveries.nth(1).hover();
  await deliveries.nth(1).getByRole("button", { name: "Delete line 2" }).click();
  await expect(dialog.locator("#f-quantity_unplanned")).toContainText("4");
  await dialog.getByRole("button", { name: "Done", exact: true }).click();
  const [sent] = await Promise.all([page.waitForRequest((request) => request.url().endsWith("/shop.order/save")), page.getByRole("button", { name: "Save" }).click()]);
  const [, line, values] = sent.postDataJSON().args[0].line_ids[0];
  expect(line).toBe(saved.line_ids[0].id);
  expect(Object.keys(values)).toEqual(["delivery_ids"]);
  await expect(page.getByRole("region", { name: "Unsaved changes" })).toHaveCount(0);
  const [again] = await rpc(page.request, "shop.order", "read_spec", [spec], [id]);
  expect(again.line_ids[0]).toMatchObject({ note: "Fragile", delivery_ids: [{ quantity: 6 }] });

  await rpc(page.request, "shop.order", "unlink", [], [id]);
});

test("a discarded order leaves no line behind", async ({ page }) => {
  const count = async () => [
    await rpc(page.request, "shop.order", "search_count", [[]]),
    await rpc(page.request, "shop.order.line", "search_count", [[]]),
    await rpc(page.request, "shop.delivery", "search_count", [[]]),
  ];
  const before = await count();
  await newOrder(page);
  const customer = page.getByRole("combobox", { name: "Customer" });
  await customer.fill("Alice");
  await page.getByRole("option", { name: "Bluefin Logistics, Alice Martin" }).click();
  await page.getByRole("button", { name: "Add a line" }).click();
  await lineRows(page).last().getByRole("button", { name: "Open line 1" }).click();
  const dialog = page.getByRole("dialog");
  // what is required is asked for before the line goes back to the order
  await dialog.getByRole("button", { name: "Done", exact: true }).click();
  await expect(dialog.getByRole("alert")).toHaveText("To fill in: Product.");
  await dialog.getByLabel("Product").fill("Table");
  await dialog.getByRole("tab", { name: "Deliveries" }).click();
  await dialog.getByRole("button", { name: "Add a line" }).click();
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/line-form.png` });
  await dialog.getByRole("button", { name: "Done", exact: true }).click();
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/line-list.png` });
  await expect(lineRows(page).last().getByLabel("Product")).toHaveValue("Table");
  await page.getByRole("button", { name: "Discard" }).click();
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Orders");
  expect(await count()).toEqual(before);
});

test("people of a company are added and changed in the form of a contact", async ({ page }) => {
  const [id] = await rpc(page.request, "contact.contact", "create", [[{ name: "Harbour Works", is_company: true }]]);
  await page.goto(`/web/contacts/${id}`);
  const people = page.locator("[data-field='child_ids']");
  await people.getByRole("button", { name: "Add a line" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name", { exact: true }).fill("Ada Quay");
  await dialog.getByRole("button", { name: "Done, add another" }).click();
  await expect(people.locator("tbody tr")).toHaveCount(1);
  await dialog.getByLabel("Name", { exact: true }).fill("Bo Pier");
  await dialog.getByRole("button", { name: "Done", exact: true }).click();
  await expect(people.locator("tbody tr")).toHaveCount(2);
  // a click on the row opens it: this list is not edited in place
  await people.getByRole("cell", { name: "Bo Pier" }).click();
  await dialog.getByLabel("Name", { exact: true }).fill("Bo Pierson");
  await dialog.getByRole("button", { name: "Done", exact: true }).click();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("region", { name: "Unsaved changes" })).toHaveCount(0);
  const [company] = await rpc(page.request, "contact.contact", "read_spec", [{ child_ids: { fields: { name: {} } } }], [id]);
  expect(company.child_ids.map((person: { name: string }) => person.name).sort()).toEqual(["Ada Quay", "Bo Pierson"]);
  await rpc(page.request, "contact.contact", "unlink", [], [...company.child_ids.map((person: { id: number }) => person.id), id]);
});

test("on a phone the form of a line is a full page", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 780 });
  await newOrder(page);
  await page.getByRole("button", { name: "Add a line" }).click();
  await page.getByRole("button", { name: "Open line 1" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("Product")).toBeVisible();
  await expect.poll(async () => await dialog.boundingBox()).toEqual({ x: 0, y: 0, width: 390, height: 780 });
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/line-phone.png` });
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toHaveCount(0);
});
