// SPDX-License-Identifier: Apache-2.0
/** PLAN P13.3: the calendar of the shop's orders: moved by mouse and keyboard, made from a day. */
import { expect, type Locator, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

const label = (day: Date) => new Intl.DateTimeFormat("en-US", { weekday: "long", month: "long", day: "numeric" }).format(day);
const short = (day: Date) => new Intl.DateTimeFormat("en-US", { weekday: "short", month: "short", day: "numeric" }).format(day);
const plus = (day: Date, days: number) => new Date(day.getFullYear(), day.getMonth(), day.getDate() + days);

test.use({ locale: "en-US" });

async function openCalendar(page: Page) {
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
  // the demo orders are of the moment they were made: late in the evening they would end tomorrow
  const noon = new Date(new Date().setHours(12, 0, 0, 0)).toISOString().slice(0, 19);
  await rpc(page.request, "shop.order", "write", [{ date: noon }], await rpc(page.request, "shop.order", "search", [[]]));
  await page.locator(".md-app-tile", { hasText: "Shop" }).click();
  await expect(page.locator("tr.md-record").first()).toBeVisible();
  await page.locator(".md-switcher").getByRole("radio", { name: "Calendar" }).click();
  await expect(page.locator(".md-cal-event").first()).toBeVisible();
}

async function centre(target: Locator) {
  const box = await target.boundingBox();
  if (!box) throw new Error("not on the page");
  return { x: box.x + box.width / 2, y: box.y + box.height / 2 };
}

test("orders move to other days and are made from a day", async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await openCalendar(page);
  const today = new Date();
  // a day of the same week, so both are on the page whatever the date is
  const other = plus(today, today.getDay() === 6 ? -1 : 1);
  const name = ((await page.locator(".md-cal-event .md-cal-title").first().textContent()) ?? "").trim();
  const order = page.locator(".md-cal-event", { hasText: name });
  await expect(order).toHaveAttribute("aria-label", new RegExp(short(today)));

  // by mouse
  await page.locator(".md-cal-week", { has: page.getByRole("group", { name: label(today), exact: true }) }).scrollIntoViewIfNeeded();
  const from = await centre(order);
  const cell = page.getByRole("group", { name: label(other), exact: true });
  const to = await centre(cell);
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(from.x + 12, from.y + 4);
  await page.mouse.move(to.x, to.y, { steps: 6 });
  const written = page.waitForResponse((response) => response.url().includes("/rpc/shop.order/write"));
  await page.mouse.up();
  expect((await written).status()).toBe(200);
  await expect(order).toHaveAttribute("aria-label", new RegExp(short(other)));
  await expect(page.getByRole("dialog")).toHaveCount(0); // the drop opened nothing

  // back by keyboard, on the hours of the week, a quarter of an hour later
  await page.getByRole("radio", { name: "Week" }).click();
  const before = await order.getAttribute("aria-label");
  await order.focus();
  await page.keyboard.press("Space");
  await page.keyboard.press(other > today ? "ArrowLeft" : "ArrowRight");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Space");
  await expect(order).toHaveAttribute("aria-label", new RegExp(short(today)));
  expect(await order.getAttribute("aria-label")).not.toBe(before);

  // a status can be hidden
  await page.getByRole("radio", { name: "Month" }).click();
  await page.getByRole("group", { name: "Status" }).getByRole("button", { name: "Draft" }).click();
  await expect(page.locator(".md-cal-event")).toHaveCount(0);
  await page.getByRole("group", { name: "Status" }).getByRole("button", { name: "Draft" }).click();
  await expect(order).toBeVisible();

  // its card, then a new order on a day
  await order.click();
  await expect(page.getByRole("dialog", { name })).toContainText("Customer");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: `New on ${label(other)}`, exact: true }).click();
  const customer = page.getByRole("combobox", { name: "Customer" });
  await customer.fill("Alice");
  await page.getByRole("option", { name: "Bluefin Logistics, Alice Martin" }).click();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".md-form-title")).toHaveText(/^SO\d{5}$/);
  const made = (await page.locator(".md-form-title").textContent()) ?? "";
  await page.locator(".md-breadcrumbs").getByText("Orders").click();
  await expect(page.locator(".md-cal-event", { hasText: made })).toHaveAttribute("aria-label", new RegExp(short(other)));

  // the other tests count the demo orders: this one goes again
  await rpc(page.request, "shop.order", "unlink", [], await rpc(page.request, "shop.order", "search", [[["name", "=", made]]]));
});
