// SPDX-License-Identifier: Apache-2.0
/**
 * The kanban board (PLAN P16.10): a card moves to another column by mouse, by touch (press and
 * hold, then drag) and by keyboard (Space, arrow keys, Space); while it is dragged the card
 * follows the pointer and the target column is marked.
 */
import { type APIRequestContext, type Browser, expect, type Locator, type Page, test } from "@playwright/test";
import { callsOf } from "./rpc";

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

async function rpc(request: APIRequestContext, model: string, method: string, args: unknown[] = [], ids: number[] = []) {
  const info = await (await request.get("/web/session/info")).json();
  const response = await request.post(`/rpc/${model}/${method}`, {
    headers: { "X-CSRF-Token": info.csrf_token },
    data: { ids, args, kwargs: {}, context: {} },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

/** A draft order and a cancelled one, so both columns show; removed afterwards. */
async function orders(page: Page) {
  const [customer] = await rpc(page.request, "contact.contact", "search", [[], 0, 1]);
  const ids: number[] = [];
  for (const state of ["draft", "cancelled"]) {
    const created = await rpc(page.request, "shop.order", "create", [{ customer_id: customer }]);
    const id: number = Array.isArray(created) ? created[0] : created;
    if (state !== "draft") await rpc(page.request, "shop.order", "write", [{ state }], [id]);
    ids.push(id);
  }
  const [{ name }] = await rpc(page.request, "shop.order", "read", [["name"]], [ids[0]]);
  return {
    name: name as string,
    remove: async () => {
      await rpc(page.request, "shop.order", "write", [{ state: "draft" }], ids);
      await rpc(page.request, "shop.order", "unlink", [], ids);
    },
  };
}

const column = (page: Page, label: string) => page.getByRole("region", { name: label, exact: true });
const cardIn = (page: Page, label: string, name: string) => column(page, label).locator(".md-card", { hasText: name });

/** Holds the card at the right edge of the board until the column is in view: its middle. */
async function scrollTo(page: Page, target: Locator, move: (x: number, y: number) => Promise<void>) {
  const board = await page.locator(".md-kanban").boundingBox();
  if (!board) throw new Error("no board");
  const edge = board.x + board.width - 4;
  await expect
    .poll(async () => {
      await move(edge, board.y + 120);
      const box = await target.boundingBox();
      return Boolean(box && box.x + box.width / 2 < edge - 60);
    }, { timeout: 15_000 })
    .toBe(true);
  return centre(target);
}

async function centre(locator: Locator) {
  const box = await locator.boundingBox();
  if (!box) throw new Error("not visible");
  return { x: box.x + box.width / 2, y: box.y + Math.min(box.height / 2, 40) };
}

async function board(page: Page) {
  await page.goto("/web/shop-orders?view=kanban");
  await expect(column(page, "Draft")).toBeVisible();
  await expect(column(page, "Cancelled")).toBeVisible();
}

test("a card moves to another column by mouse, the target marked", async ({ page }) => {
  await login(page);
  const data = await orders(page);
  try {
    await board(page);
    const card = cardIn(page, "Draft", data.name);
    const from = await centre(card);
    await page.mouse.move(from.x, from.y);
    await page.mouse.down();
    await page.mouse.move(from.x + 20, from.y + 10, { steps: 3 });
    // held at the edge, the board brings the last column into view
    const to = await scrollTo(page, column(page, "Cancelled"), (x, y) => page.mouse.move(x, y));
    await page.mouse.move(to.x, to.y + 40, { steps: 8 });
    // while dragged: the card follows the pointer, its place is held, the target is marked
    await expect(page.locator(".md-card-floating")).toBeVisible();
    await expect(card).toHaveClass(/md-card-placeholder/);
    await expect(column(page, "Cancelled")).toHaveClass(/md-drop/);
    await page.mouse.up();
    await expect(cardIn(page, "Cancelled", data.name)).toBeVisible();
    await expect(cardIn(page, "Draft", data.name)).toHaveCount(0);
    await expect(page.locator(".md-card-floating")).toHaveCount(0);
    // a plain click still opens the record
    await cardIn(page, "Cancelled", data.name).click();
    await expect(page).toHaveURL(/\/web\/shop-orders\/\d+/);
  } finally {
    await data.remove();
  }
});

test("a card moves to another column by keyboard, and back with Escape", async ({ page }) => {
  await login(page);
  const data = await orders(page);
  try {
    await board(page);
    const labels = await page.locator(".md-column").evaluateAll((all) => all.map((el) => el.getAttribute("aria-label")));
    const steps = labels.indexOf("Cancelled") - labels.indexOf("Draft");
    const arrow = steps > 0 ? "ArrowRight" : "ArrowLeft";
    const card = cardIn(page, "Draft", data.name);
    await card.focus();
    await page.keyboard.press("Space");
    await expect(card).toHaveClass(/md-card-lifted/);
    await expect(page.locator("[aria-live=assertive]")).toContainText(`Lifted ${data.name}`);
    for (let i = 0; i < Math.abs(steps); i += 1) await page.keyboard.press(arrow);
    await expect(column(page, "Cancelled")).toHaveClass(/md-drop/);
    // Escape: it stays where it was
    await page.keyboard.press("Escape");
    await expect(column(page, "Cancelled")).not.toHaveClass(/md-drop/);
    await expect(card).toBeFocused();
    await page.keyboard.press("Space");
    for (let i = 0; i < Math.abs(steps); i += 1) await page.keyboard.press(arrow);
    await page.keyboard.press("Space");
    const moved = cardIn(page, "Cancelled", data.name);
    await expect(moved).toBeVisible();
    await expect(moved).toBeFocused();
    await expect(page.locator("[aria-live=assertive]")).toContainText(`Moved ${data.name} to Cancelled`);
    // Enter opens it
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(/\/web\/shop-orders\/\d+/);
  } finally {
    await data.remove();
  }
});

async function touchPage(browser: Browser) {
  const context = await browser.newContext({ hasTouch: true, viewport: { width: 1024, height: 768 } });
  return context.newPage();
}

test("a card moves to another column by touch: press and hold, then drag", async ({ browser }) => {
  const page = await touchPage(browser);
  await login(page);
  const data = await orders(page);
  try {
    await board(page);
    const cdp = await page.context().newCDPSession(page);
    const touch = (type: "touchStart" | "touchMove" | "touchEnd", x?: number, y?: number) =>
      cdp.send("Input.dispatchTouchEvent", { type, touchPoints: x === undefined ? [] : [{ x, y: y ?? 0 }] });
    const card = cardIn(page, "Draft", data.name);
    const from = await centre(card);

    // a quick swipe does not lift the card
    await touch("touchStart", from.x, from.y);
    await touch("touchMove", from.x + 30, from.y + 2);
    await page.waitForTimeout(500);
    await touch("touchEnd");
    await expect(page.locator(".md-card-floating")).toHaveCount(0);

    // press and hold lifts it; it follows the finger and drops on the marked column
    await touch("touchStart", from.x, from.y);
    await page.waitForTimeout(600);
    await expect(page.locator(".md-card-floating")).toBeVisible();
    const to = await scrollTo(page, column(page, "Cancelled"), async (x, y) => void (await touch("touchMove", x, y)));
    await touch("touchMove", to.x, to.y + 40);
    await expect(column(page, "Cancelled")).toHaveClass(/md-drop/);
    await touch("touchEnd");
    await expect(cardIn(page, "Cancelled", data.name)).toBeVisible();
    await expect(page).toHaveURL(/view=kanban/); // moved, not opened
  } finally {
    await data.remove();
    await page.context().close();
  }
});

test("a column pages, folds for good, and takes a new card by its name", async ({ page }) => {
  await login(page);
  const mark = `Board ${Date.now().toString(36)}`;
  const industries: number[] = await rpc(page.request, "contact.industry", "create", [[{ name: `${mark} A` }, { name: `${mark} B` }]]);
  await rpc(page.request, "contact.contact", "create", [Array.from({ length: 95 }, (_, i) => ({ name: `${mark} ${String(i).padStart(3, "0")}`, industry_id: industries[i < 90 ? 0 : 1] }))]);
  const asked: string[] = [];
  page.on("request", (request) => {
    for (const call of callsOf(request)) {
      const [, method] = call.split("contact.contact.");
      if (["read_board", "read_group_spec", "search_read_spec"].includes(method)) asked.push(method);
    }
  });
  try {
    await page.goto("/web/contacts?view=kanban");
    await page.getByRole("searchbox").fill(mark);
    await page.getByRole("listbox", { name: "Search in" }).getByRole("option").first().click();
    await expect(page.locator(".md-card")).toHaveCount(40);
    asked.length = 0;
    await page.getByRole("button", { name: "Filters and grouping" }).click();
    await page.getByRole("checkbox", { name: "Industry", exact: true }).click();
    await page.keyboard.press("Escape");
    const first = column(page, `${mark} A`);
    await expect(first.locator(".md-group-count")).toHaveText("90");
    await expect(first.locator(".md-card")).toHaveCount(40);
    // the columns and the first page of each in one request
    expect(asked).toEqual(["read_board"]);

    await first.getByRole("button", { name: "Show 40 more of 50" }).click();
    await expect(first.locator(".md-card")).toHaveCount(80);
    await first.getByRole("button", { name: "Show 10 more of 10" }).click();
    await expect(first.locator(".md-card")).toHaveCount(90);
    await expect(first.getByRole("button", { name: /more of/ })).toHaveCount(0);

    // a new card in the column, by its name alone
    const second = column(page, `${mark} B`);
    await second.getByRole("button", { name: `New in ${mark} B` }).click();
    await second.getByRole("textbox", { name: "Name" }).fill(`${mark} new`);
    await page.keyboard.press("Enter");
    await expect(second.locator(".md-card", { hasText: `${mark} new` })).toBeVisible();
    await expect(second.locator(".md-group-count")).toHaveText("6");

    // folded: no cards, also after a reload; a card still lands on it
    const kept = page.waitForResponse((response) => response.url().endsWith("/rpc/sys.user_setting/set_mine"));
    await second.getByRole("button", { name: `Fold ${mark} B` }).click();
    await kept;
    await expect(second.locator(".md-card")).toHaveCount(0);
    await page.reload();
    await expect(first.locator(".md-card").first()).toBeVisible();
    await expect(second.locator(".md-card")).toHaveCount(0);
    const card = first.locator(".md-card").first();
    const from = await centre(card);
    const to = await centre(second);
    await page.mouse.move(from.x, from.y);
    await page.mouse.down();
    await page.mouse.move(from.x + 20, from.y + 10, { steps: 3 });
    await page.mouse.move(to.x, to.y, { steps: 8 });
    await page.mouse.up();
    await expect(second.locator(".md-group-count")).toHaveText("7");
    await second.getByRole("button", { name: `${mark} B` }).click();
    await expect(second.locator(".md-card")).toHaveCount(7);
  } finally {
    await rpc(page.request, "contact.contact", "unlink", [], await rpc(page.request, "contact.contact", "search", [[["name", "=like", `${mark}%`]]]));
    await rpc(page.request, "contact.industry", "unlink", [], industries);
  }
});

test("columns show totals and how far their records are", async ({ page }) => {
  await login(page);
  const data = await orders(page);
  try {
    await board(page);
    await expect(column(page, "Draft").locator(".md-column-sum")).toHaveText(/^[\d,.]+$/);
    // every status has its column, in the order of the statuses
    expect(await page.locator(".md-column").evaluateAll((all) => all.map((el) => el.getAttribute("aria-label")))).toEqual(["Draft", "Confirmed", "Done", "Cancelled"]);
    await page.getByRole("button", { name: "Filters and grouping" }).click();
    await page.getByRole("checkbox", { name: "Customer", exact: true }).click();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("img", { name: /^Status: Draft \d+, Cancelled 1$/ })).toBeVisible();
  } finally {
    await data.remove();
  }
});
