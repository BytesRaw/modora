// SPDX-License-Identifier: Apache-2.0
/** The client on a phone (ARCHITECTURE §10.2), 360 pixels wide, in Chromium and WebKit: every
 * kind of view, the way around, and a contact and a deal made and moved forward by thumb. */
import { expect, type Locator, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

test.use({ viewport: { width: 360, height: 740 }, hasTouch: true, isMobile: true, locale: "en-US" });

test.beforeEach(async ({ page }) => {
  page.on("pageerror", (error) => {
    // how WebKit calls a request that ended because the page was left
    if (!error.message.includes("due to access control checks")) throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).tap();
  await expect(page.locator(".md-navbar")).toBeVisible();
});

const bar = (page: Page) => page.locator(".md-phonebar");
const user = (page: Page) => page.getByRole("button", { name: /^User menu/ });

/** Nothing of the page scrolls sideways or lies beside the screen. */
async function fits(page: Page) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBe(0);
  const main = await page.locator(".md-main").evaluate((element) => element.scrollWidth - element.clientWidth);
  expect(main).toBeLessThanOrEqual(1);
}

/** The words of an element are all there, not cut with dots. */
async function whole(locator: Locator) {
  await expect(locator).toBeVisible();
  const cut = await locator.evaluate((element) => {
    const parts = [element, ...element.querySelectorAll("*")] as HTMLElement[];
    return parts.some((part) => {
      const { textOverflow, overflowX, overflowY } = getComputedStyle(part);
      return (textOverflow === "ellipsis" || overflowX !== "visible" || overflowY !== "visible") && (part.scrollWidth > part.clientWidth + 1 || part.scrollHeight > part.clientHeight + 4) && part.clientWidth > 0;
    });
  });
  expect(cut, `${await locator.textContent()} is cut`).toBe(false);
}

/** A finger can hit it, and a thumb reaches it: in the lower half of the screen. */
async function byThumb(locator: Locator) {
  await expect(locator).toBeVisible();
  // a sheet may still be on its way up
  await expect.poll(async () => (await locator.boundingBox())!.y).toBeGreaterThan(370);
  const box = (await locator.boundingBox())!;
  expect(box.height).toBeGreaterThanOrEqual(44);
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(360);
}

test("every menu of every app can be read, and the page says where it is", async ({ page }) => {
  test.setTimeout(120_000);
  await expect(page.locator(".md-app-tile").first()).toBeVisible(); // the tiles come in one answer
  await fits(page);
  const apps = await page.locator(".md-app-tile").evaluateAll((all) => all.map((one) => one.getAttribute("href") as string));
  expect(apps.length).toBeGreaterThan(5);
  const seen: { name: string; href: string }[] = [];
  for (const app of apps) {
    await page.goto(app);
    await expect(page.locator(".md-topline .md-crumb-here")).toBeVisible();
    const menu = bar(page).getByRole("button", { name: "Menu", exact: true });
    await menu.tap();
    const sheet = page.getByRole("dialog");
    await expect(sheet.locator(".md-sidenav-link, .md-sidenav-heading").first()).toBeVisible();
    for (const heading of await sheet.locator(".md-sidenav-heading[aria-expanded=false]").all()) await heading.tap();
    for (const link of await sheet.locator(".md-sidenav-link").all()) {
      await whole(link);
      seen.push({ name: ((await link.textContent()) ?? "").trim(), href: (await link.getAttribute("href")) ?? "" });
    }
    await sheet.getByRole("button", { name: "Close" }).tap();
    await expect(sheet).toHaveCount(0);
  }
  // the title of the screen with the longest name is readable too
  const longest = seen.filter((one) => one.href.startsWith("/web")).sort((a, b) => b.name.length - a.name.length)[0];
  expect(longest.name.length).toBeGreaterThan(18);
  await page.goto(longest.href);
  await whole(page.locator(".md-topline .md-crumb-here"));
});

test("every place of the top bar is two taps away, and back closes a sheet", async ({ page }) => {
  await page.goto("/web/contacts?view=list");
  await expect(page.locator("tr.md-record").first()).toBeVisible();
  await expect(page.locator(".md-topline").getByRole("link", { name: /apps|home/i })).toBeVisible();
  await expect(page.locator(".md-topline").getByRole("button", { name: "Search everything" })).toBeVisible();

  await user(page).tap();
  const you = page.getByRole("dialog");
  for (const name of [/^Inbox/, /^Chat/, /^Log ?out/i]) await expect(you.getByRole("button", { name })).toBeVisible();
  await expect(you.getByText("Profile")).toBeVisible();
  await expect(you.getByText("Dark", { exact: true })).toBeVisible();
  await page.goBack();
  await expect(you).toHaveCount(0);
  await expect(page).toHaveURL(/contacts/); // still the same page

  await user(page).tap();
  await you.getByRole("button", { name: /^Inbox/ }).tap();
  await expect(page.getByRole("dialog", { name: /Inbox|Notifications/ })).toBeVisible();
  await page.keyboard.press("Escape");

  await user(page).tap();
  await you.getByRole("button", { name: /^Chat/ }).tap();
  const chat = page.getByRole("complementary", { name: "Chat" });
  await expect(chat).toBeVisible();
  expect(await chat.boundingBox()).toEqual({ x: 0, y: 0, width: 360, height: 740 });
  await page.goBack();
  await expect(chat).toHaveCount(0);
  await expect(page).toHaveURL(/contacts/);
});

test("a contact and a deal are made and moved forward with one hand", async ({ page }) => {
  const name = `Thumb ${Date.now().toString(36)}`;
  await page.goto("/web/contacts?view=list");
  await page.getByRole("button", { name: "New", exact: true }).tap();
  await page.getByLabel("Name", { exact: true }).fill(name);
  const phone = page.getByLabel("Phone", { exact: true });
  await expect(phone).toHaveAttribute("inputmode", "tel");
  await phone.fill("+33 1 23 45 67 89");
  const email = page.getByLabel("Email", { exact: true });
  await expect(email).toHaveAttribute("inputmode", "email");
  await email.fill("thumb@example.com");
  await fits(page);
  const save = bar(page).getByRole("button", { name: "Save" });
  await byThumb(save);
  await save.tap();
  await expect(save).toHaveCount(0);
  await whole(page.locator(".md-topline .md-crumb-here"));
  await expect(page.locator(".md-topline .md-crumb-here")).toHaveText(name);
  await fits(page);

  await page.goto("/web/deals?view=kanban");
  await page.getByRole("button", { name: "New", exact: true }).tap();
  await page.getByLabel("Deal", { exact: true }).fill(`${name} deal`);
  const value = page.getByLabel("One-off value", { exact: true });
  await expect(value).toHaveAttribute("inputmode", "decimal");
  await value.fill("1200");
  await byThumb(save);
  await save.tap();
  await expect(save).toHaveCount(0);
  await fits(page);

  // on to the next stage, from the status line
  await page.getByRole("button", { name: /^Stage/ }).tap();
  const next = page.getByRole("menuitemradio", { name: "Qualified" });
  await byThumb(next);
  await next.tap();
  await expect(page.locator(".md-step-now")).toContainText("Qualified");
  await save.tap();
  await expect(save).toHaveCount(0);
  // and won, with the main action
  const won = bar(page).getByRole("button", { name: "Won" });
  await byThumb(won);
  await won.tap();
  const close = page.getByRole("dialog", { name: "Close deals" });
  const closing = close.getByRole("button", { name: "Close the deals" });
  await byThumb(closing);
  await closing.tap();
  await expect(close).toHaveCount(0);
  await expect(page.locator(".md-form-line")).toContainText("Won");
  await fits(page);

  // the other actions are in a sheet
  await bar(page).getByRole("button", { name: "More actions" }).tap();
  const remove = page.getByRole("dialog").getByRole("button", { name: "Delete" });
  await byThumb(remove);
  await remove.tap();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete" }).tap();
  await expect(page).toHaveURL(/deals/);
  await expect(page.locator(".md-card").first()).toBeVisible();
  const [contact] = (await rpc(page.request, "contact.contact", "name_search", [name])) as [number, string][];
  await rpc(page.request, "contact.contact", "unlink", [], [contact[0]]);
});

test("a list: cards, choosing by holding, sorting and filters in a sheet", async ({ page }) => {
  await page.goto("/web/deals?view=list");
  const cards = page.locator("tr.md-record");
  await expect(cards.first()).toBeVisible();
  await fits(page);
  await expect(cards.first().getByRole("checkbox")).toBeHidden();

  // hold one, tap another
  const at = (await cards.first().boundingBox())!;
  const touch = { pointerType: "touch", bubbles: true, button: 0, clientX: at.x + 80, clientY: at.y + 20 };
  await cards.first().dispatchEvent("pointerdown", touch);
  await expect(page.getByText("1 selected")).toBeVisible();
  await cards.first().dispatchEvent("pointerup", touch);
  await cards.first().dispatchEvent("click", touch); // the finger let go is not a tap
  await expect(page.getByText("1 selected")).toBeVisible();
  await cards.nth(1).tap();
  await expect(page.getByText("2 selected")).toBeVisible();
  await byThumb(bar(page).getByRole("button", { name: "More actions" }));
  await page.getByRole("button", { name: "Clear the selection" }).tap();
  await expect(cards.first().getByRole("checkbox")).toBeHidden();

  await page.getByRole("button", { name: "More", exact: true }).tap();
  await page.getByRole("menuitem", { name: "Sort" }).tap();
  const sort = page.getByRole("dialog", { name: "Sort" });
  await sort.getByRole("radio", { name: "Value", exact: true }).tap();
  await sort.getByRole("button", { name: "Close" }).tap();
  const amounts = page.locator('tr.md-record td[data-column="value"]');
  const rising = async () => {
    const shown = (await amounts.allTextContents()).map((text) => Number(text.replace(/[^\d.]/g, "")));
    return shown.length > 3 && shown.every((one, i) => !i || one >= shown[i - 1]);
  };
  await expect.poll(rising).toBe(true);

  await page.getByRole("button", { name: "Filters and grouping" }).tap();
  const filters = page.getByRole("dialog", { name: "Filters and grouping" });
  await filters.getByRole("checkbox", { name: "Won", exact: true }).tap();
  await filters.getByRole("button", { name: "Show the results" }).tap();
  await expect(filters).toHaveCount(0);
  await expect(page.locator(".md-facet")).toContainText(["Open"]);
  await fits(page);
  // the search is remembered: leave the usual one
  await page.getByRole("button", { name: "Filters and grouping" }).tap();
  await filters.getByRole("checkbox", { name: "Won", exact: true }).tap();
  await filters.getByRole("button", { name: "Show the results" }).tap();
  await expect(filters).toHaveCount(0);
});

test("a board: one column at a time, cards moved from their menu, new ones in that column", async ({ page }) => {
  const name = `Board ${Date.now().toString(36)}`;
  const [deal] = (await rpc(page.request, "crm.deal", "create", [[{ name }]])) as number[];
  await page.goto("/web/deals?view=kanban");
  const tabs = page.getByRole("group", { name: "Columns" });
  await expect(tabs.getByRole("button", { name: /^New/ })).toHaveAttribute("aria-current", "true");
  await fits(page);
  const box = (await page.locator('.md-column[data-column="0"]').boundingBox())!;
  expect(box.width).toBeGreaterThan(300);

  await page.getByRole("button", { name: `Actions of ${name}` }).tap();
  await expect(page.getByRole("menuitemradio", { name: "New" })).toBeChecked();
  await page.getByRole("menuitemradio", { name: "Proposal" }).tap();
  await expect(page.locator('[data-column="0"]').getByText(name)).toHaveCount(0);
  await tabs.getByRole("button", { name: /^Proposal/ }).tap();
  await expect(tabs.getByRole("button", { name: /^Proposal/ })).toHaveAttribute("aria-current", "true");
  const card = page.locator(".md-card", { hasText: name });
  await card.scrollIntoViewIfNeeded(); // down the column, never sideways
  await expect(card).toBeInViewport();
  await page.getByRole("button", { name: "New", exact: true }).tap();
  await expect(page.locator(".md-step-now")).toContainText("Proposal");
  await rpc(page.request, "crm.deal", "unlink", [], [deal]);
});

test("a calendar opens on the day with its week, or on the agenda as it was left", async ({ page }) => {
  await page.goto("/web/my-events");
  const days = page.getByRole("group", { name: "Days" });
  await expect(days.getByRole("button")).toHaveCount(7);
  await fits(page);
  const busy = days.getByRole("button", { name: /: [1-9]\d* record/ });
  if (await busy.count()) {
    await busy.first().tap();
    await page.locator(".md-cal-hours [data-event]").first().tap();
    const event = page.getByRole("dialog");
    await byThumb(event.getByRole("button", { name: "Open" }));
    await event.getByRole("button", { name: "Close" }).tap();
  }
  await page.getByRole("button", { name: "Show: Day" }).tap();
  await page.getByRole("menuitemradio", { name: "Agenda" }).tap();
  await expect(page.locator(".md-cal-agenda, .md-cal-none")).toBeVisible();
  await fits(page);
  await page.goto("/web/my-events");
  await expect(page.getByRole("button", { name: "Show: Agenda" })).toBeVisible();
  for (const mode of ["Month", "Week"]) {
    await page.getByRole("button", { name: /^Show:/ }).tap();
    await page.getByRole("menuitemradio", { name: mode }).tap();
    await expect(page.getByRole("button", { name: `Show: ${mode}` })).toBeVisible();
    await fits(page);
  }
});

test("analysis: a pivot says that more columns follow, graphs, activities and dashboards fit", async ({ page }) => {
  await page.goto("/web/deals?view=pivot");
  const hint = page.locator(".md-wide-hint");
  await expect(hint).toHaveText(/^Columns 1–\d of \d+ · swipe for more$/);
  await fits(page);
  const table = page.locator(".md-wide");
  const owner = table.locator("tbody th").first();
  const before = (await owner.boundingBox())!.x;
  await table.evaluate((element) => element.scrollTo(element.scrollWidth, 0));
  await expect(hint).not.toHaveText(/^Columns 1–/);
  expect(Math.abs((await owner.boundingBox())!.x - before)).toBeLessThan(2); // it stays
  await page.getByRole("button", { name: "Measures and groups" }).tap();
  await expect(page.getByRole("dialog").getByRole("group", { name: "Rows" }).or(page.getByRole("dialog").getByText("Rows")).first()).toBeVisible();
  await page.keyboard.press("Escape");

  for (const [url, shown] of [
    ["/web/deals?view=graph", ".md-graph"],
    ["/web/deals?view=activity", ".md-act"],
    ["/web/crm", ".md-dash-numbers"],
    ["/web/settings", ".md-settings"],
  ]) {
    await page.goto(url);
    await expect(page.locator(shown).first()).toBeVisible();
    await fits(page);
  }
  await page.goto("/web/crm");
  const tiles = page.locator(".md-dash-numbers > *");
  await expect(tiles.nth(1)).toBeVisible();
  expect((await tiles.nth(1).boundingBox())!.y).toBe((await tiles.first().boundingBox())!.y); // two in a row
});

test("a conversation has its place to write at the bottom", async ({ page }) => {
  await page.goto("/web/discuss");
  await page.getByRole("navigation", { name: "Rooms and chats" }).getByRole("button", { name: /General/ }).tap();
  const write = page.getByRole("textbox", { name: /Message/ });
  await expect(write).toBeVisible();
  expect((await write.boundingBox())!.y).toBeGreaterThan(560);
  await expect(bar(page)).toBeHidden();
  await fits(page);
  await page.getByRole("button", { name: "Back to all rooms" }).tap();
  await expect(page.getByRole("navigation", { name: "Rooms and chats" })).toBeVisible();
});
