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
  await expect(people.locator("article")).toHaveCount(1); // behind the dialog: no role there
  await dialog.getByLabel("Name", { exact: true }).fill("Bo Pier");
  await dialog.getByRole("button", { name: "Done", exact: true }).click();
  await expect(people.getByRole("article")).toHaveCount(2);
  // a click on the card opens it
  await people.getByRole("article", { name: "Line 2: Bo Pier" }).click();
  await dialog.getByLabel("Name", { exact: true }).fill("Bo Pierson");
  await dialog.getByRole("button", { name: "Done", exact: true }).click();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("region", { name: "Unsaved changes" })).toHaveCount(0);
  const [company] = await rpc(page.request, "contact.contact", "read_spec", [{ child_ids: { fields: { name: {} } } }], [id]);
  expect(company.child_ids.map((person: { name: string }) => person.name).sort()).toEqual(["Ada Quay", "Bo Pierson"]);
  await rpc(page.request, "contact.contact", "unlink", [], [...company.child_ids.map((person: { id: number }) => person.id), id]);
});

/** An order with the lines A, B and C, whose id is given. */
async function orderOf(page: Page, products = ["A", "B", "C"]) {
  const [customer] = await rpc(page.request, "contact.contact", "search", [[["name", "=", "Alice Martin"]]]);
  const line_ids = products.map((product, i) => ["create", 0, { product, quantity: 1, price: 10, sequence: i + 1 }]);
  const [id] = await rpc(page.request, "shop.order", "create", [[{ customer_id: customer, line_ids }]]);
  return id as number;
}

async function productsOf(page: Page, id: number) {
  const [order] = await rpc(page.request, "shop.order", "read_spec", [{ line_ids: { fields: { product: {}, quantity: {} } } }], [id]);
  return order.line_ids.map((line: { product: string; quantity: number }) => `${line.product} ${line.quantity}`);
}

/** What `Save` sends of the lines, without the ids of new ones. */
async function commandsOf(page: Page) {
  const [request] = await Promise.all([page.waitForRequest((one) => one.url().endsWith("/shop.order/save")), page.getByRole("button", { name: "Save" }).click()]);
  await expect(page.getByRole("region", { name: "Unsaved changes" })).toHaveCount(0);
  return request.postDataJSON().args[0].line_ids as [string, number, Record<string, unknown> | null][];
}

test("lines are added, changed, moved and removed on the board as in the list", async ({ page }) => {
  const sent: Record<string, unknown> = {};
  for (const view of ["Board", "List"]) {
    const id = await orderOf(page);
    await page.goto(`/web/shop.action_orders/${id}`);
    const lines = page.locator("[data-field='line_ids']");
    // the choice is the user's, for the lines of every order
    await lines.getByRole("radio", { name: view }).click();
    await page.reload();
    await expect(lines.getByRole("radio", { name: view })).toBeChecked();
    await expect(lines.getByRole("button", { name: /^Delete line/ })).toHaveCount(3);
    const [first, second] = await rpc(page.request, "shop.order.line", "search", [[["order_id", "=", id]], 0, null, "id"]);

    const dialog = page.getByRole("dialog");
    // changed
    if (view === "Board") await lines.getByRole("article", { name: "Line 1: A" }).click();
    else await lines.getByRole("button", { name: "Open line 1" }).click();
    await dialog.getByLabel("Quantity").fill("5");
    await dialog.getByRole("button", { name: "Done", exact: true }).click();
    // removed
    const second_line = lines.getByRole(view === "Board" ? "article" : "row").filter({ has: page.getByRole("button", { name: "Delete line 2" }) });
    await second_line.hover();
    await lines.getByRole("button", { name: "Delete line 2" }).click();
    // moved: the last line (C) to the front, by the keyboard
    await lines.getByRole("button", { name: "Move line 2" }).focus();
    await page.keyboard.press("Alt+ArrowUp");
    await expect(lines.getByRole("button", { name: "Move line 1" })).toBeFocused();
    // added
    await lines.getByRole("button", { name: "Add a line" }).click();
    if (view === "Board") {
      await dialog.getByLabel("Product").fill("D");
      await dialog.getByRole("button", { name: "Done", exact: true }).click();
    } else {
      await lines.locator("tbody tr").last().getByLabel("Product").fill("D");
      await lines.locator("tbody tr").last().getByLabel("Product").press("Tab");
    }
    const commands = await commandsOf(page);
    sent[view] = commands.map(([op, line, values]) => {
      const { product, quantity, sequence } = values ?? {};
      return [op, line === first ? "A" : line === second ? "B" : line ? "C" : 0, { product, quantity, sequence }];
    });
    expect(await productsOf(page, id)).toEqual(["C 1", "A 5", "D 1"]);
    await rpc(page.request, "shop.order", "unlink", [], [id]);
  }
  expect(sent.Board).toEqual(sent.List);
  expect(sent.List).toHaveLength(4);
});

test("a card is moved with the mouse, and opened with the keyboard", async ({ page }) => {
  const id = await orderOf(page);
  await page.goto(`/web/shop.action_orders/${id}`);
  const lines = page.locator("[data-field='line_ids']");
  await lines.getByRole("radio", { name: "Board" }).click();
  const handle = lines.getByRole("button", { name: "Move line 1" });
  const goal = await lines.getByRole("article", { name: "Line 3: C" }).boundingBox();
  await handle.hover();
  await page.mouse.down();
  await page.mouse.move((goal?.x ?? 0) + 60, (goal?.y ?? 0) + 20, { steps: 6 });
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/line-board.png` });
  await page.mouse.up();
  await expect(lines.getByRole("article", { name: "Line 3: A" })).toBeVisible();
  // the focus follows the card a frame later, and would leave the one focused before that
  await expect(lines.getByRole("button", { name: "Move line 3" })).toBeFocused();
  await lines.getByRole("article", { name: "Line 1: B" }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog").getByLabel("Product")).toHaveValue("B");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await commandsOf(page);
  expect(await productsOf(page, id)).toEqual(["B 1", "C 1", "A 1"]);
  await lines.getByRole("radio", { name: "List" }).click();
  await rpc(page.request, "shop.order", "unlink", [], [id]);
});

test("an order of 200 lines is read by page, and saves the one line that changed", async ({ page }) => {
  const id = await orderOf(page, Array.from({ length: 200 }, (_, i) => `P${i + 1}`));
  await page.goto(`/web/shop.action_orders/${id}`);
  const lines = page.locator("[data-field='line_ids']");
  await expect(lineRows(page)).toHaveCount(80);
  await expect(lines.locator("tfoot")).toContainText("2,000.00");
  const pager = lines.getByRole("group", { name: "Pager" });
  await expect(pager).toContainText("1-80/ 200");
  await pager.getByRole("button", { name: "Next page" }).click();
  await expect(lineRows(page).first().getByLabel("Product")).toHaveValue("P81");
  await pager.getByRole("button", { name: "Next page" }).click();
  await expect(lineRows(page)).toHaveCount(40);
  // looking is not a change
  await expect(page.getByRole("region", { name: "Unsaved changes" })).toHaveCount(0);

  const row = lineRows(page).nth(9);
  await expect(row.getByLabel("Product")).toHaveValue("P170");
  await row.getByLabel("Quantity").fill("11");
  await row.getByLabel("Quantity").press("Tab");
  // the totals count every line, with the change that is not saved
  await expect(lines.locator("tfoot")).toContainText("2,100.00");
  await expect(page.locator("#f-amount_total").first()).toContainText("2,100.00");
  if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/many-lines.png`, fullPage: true });
  const [line] = await rpc(page.request, "shop.order.line", "search", [[["order_id", "=", id], ["product", "=", "P170"]]]);
  expect(await commandsOf(page)).toEqual([["update", line, expect.objectContaining({ quantity: 11 })]]);

  // a new line goes after all of them, on the last page, from wherever it is added
  await pager.getByRole("button", { name: "Previous page" }).click();
  await expect(lineRows(page).first().getByLabel("Product")).toHaveValue("P81");
  await lines.getByRole("button", { name: "Add a line" }).click();
  await expect(pager).toContainText("161-201/ 201");
  await lineRows(page).last().getByLabel("Product").fill("Last");
  await lineRows(page).last().getByLabel("Product").press("Tab");
  // moving writes the two lines that change places
  await lines.getByRole("button", { name: "Move line 162" }).focus();
  await page.keyboard.press("Alt+ArrowUp");
  await expect(lineRows(page).first().getByLabel("Product")).toHaveValue("P162");
  const commands = await commandsOf(page);
  expect(commands.map(([op]) => op).sort()).toEqual(["create", "update", "update"]);
  const products = await productsOf(page, id);
  expect([products[160], products[161], products[169], products.at(-1)]).toEqual(["P162 1", "P161 1", "P170 11", "Last 1"]);
  expect(products).toHaveLength(201);
  await rpc(page.request, "shop.order", "unlink", [], [id]);
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 780 }, hasTouch: true, isMobile: true });

  test("lines are cards, worked by touch, and their form is a full page", async ({ page }) => {
    const id = await orderOf(page);
    await page.goto(`/web/shop.action_orders/${id}`);
    const lines = page.locator("[data-field='line_ids']");
    await expect(lines.getByRole("table")).toHaveCount(0);
    await lines.getByRole("article", { name: "Line 1: A" }).tap();
    const dialog = page.getByRole("dialog");
    await expect(dialog.getByLabel("Product")).toHaveValue("A");
    await expect.poll(async () => await dialog.boundingBox()).toEqual({ x: 0, y: 0, width: 390, height: 780 });
    if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/line-phone.png` });
    await dialog.getByLabel("Product").fill("Aa");
    await dialog.getByRole("button", { name: "Done", exact: true }).tap();
    await lines.getByRole("button", { name: "Delete line 3" }).tap();
    // a finger on the handle moves the card; anywhere else it scrolls the page
    const box = (await lines.getByRole("button", { name: "Move line 2" }).boundingBox()) as { x: number; y: number; width: number; height: number };
    const goal = (await lines.getByRole("article", { name: "Line 1: Aa" }).boundingBox()) as { x: number; y: number };
    const touch = await page.context().newCDPSession(page);
    const at = (type: string, x: number, y: number) => touch.send("Input.dispatchTouchEvent", { type: type as "touchStart", touchPoints: type === "touchEnd" ? [] : [{ x, y }] });
    await at("touchStart", box.x + box.width / 2, box.y + box.height / 2);
    await at("touchMove", box.x, goal.y + 30);
    await at("touchMove", box.x, goal.y + 10);
    await at("touchEnd", 0, 0);
    await expect(lines.getByRole("article", { name: "Line 1: B" })).toBeVisible();
    if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/lines-phone.png` });
    await commandsOf(page);
    expect(await productsOf(page, id)).toEqual(["B 1", "Aa 1"]);
    await rpc(page.request, "shop.order", "unlink", [], [id]);
  });

  test("a list without a board shows its columns on cards", async ({ page }) => {
    const [id] = await rpc(page.request, "contact.contact", "create", [[{ name: "Card Works", is_company: true, bank_ids: [["create", 0, { acc_number: "123456", bank_name: "Quay Bank" }]] }]]);
    await page.goto(`/web/contacts/${id}`);
    await page.getByRole("tab", { name: "Bank accounts" }).tap();
    const lines = page.locator("[data-field='bank_ids']");
    await expect(lines.getByRole("article")).toContainText("123456");
    await expect(lines.getByRole("article")).toContainText("Quay Bank");
    if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/cards-phone.png` });
    await rpc(page.request, "contact.contact", "unlink", [], [id]);
  });
});
