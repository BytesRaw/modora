// SPDX-License-Identifier: Apache-2.0
/**
 * The main screens in Arabic, from right to left (PLAN P25.6), in Chromium: a picture of each is
 * compared with the one kept next to this file, nothing scrolls sideways, and axe finds no
 * serious or critical issue. The screens of the test addons are not among them: only what ships
 * with the package is translated. Runs after `screens.spec.ts`, whose pictures have one language.
 */
import AxeBuilder from "@axe-core/playwright";
import { type APIRequestContext, expect, type Locator, type Page, test } from "@playwright/test";

const LOGIN = "layla";
const PASSWORD = "Layla-reads-Arabic-1";

async function rpc(request: APIRequestContext, model: string, method: string, args: unknown[] = [], ids: number[] = []) {
  const info = await (await request.get("/web/session/info")).json();
  const response = await request.post(`/rpc/${model}/${method}`, {
    headers: { "X-CSRF-Token": info.csrf_token },
    data: { ids, args, kwargs: {}, context: {} },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

async function login(page: Page) {
  await page.goto("/web");
  await page.getByLabel("اسم الدخول").fill(LOGIN);
  await page.getByLabel("كلمة المرور").fill(PASSWORD);
  await page.getByRole("button", { name: "تسجيل الدخول", exact: true }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

interface Screen {
  name: string;
  anonymous?: boolean;
  open: (page: Page) => Promise<void>;
  mask?: (page: Page) => Locator[];
  phone?: boolean;
  dark?: boolean;
}

const dates = (page: Page) => [page.locator("time"), page.locator(".md-message-date, .md-date, [data-name*='date']")];
const contactForm = async (page: Page) => {
  const [id] = await rpc(page.request, "contact.contact", "search", [[["name", "=", "Bluefin Logistics"]], 0, 1]);
  await page.goto(`/web/contacts/${id}`);
  await expect(page.locator(".md-form-title, .md-topline .md-crumb-here").filter({ hasText: "Bluefin Logistics" }).first()).toBeVisible();
};
const contactList = async (page: Page) => {
  await page.goto("/web/contacts?view=list");
  await expect(page.locator("tr.md-record").first()).toBeVisible();
};
const room = async (page: Page) => {
  const [id] = await rpc(page.request, "discuss.room", "search", [[["name", "=", "General"]], 0, 1]);
  await rpc(page.request, "discuss.room", "join", [], [id]);
  await page.goto(`/web/discuss/${id}`);
  await expect(page.getByText("I will take care of the leaflets.", { exact: true })).toBeVisible();
};
/** What a customer who reads Arabic gets. */
const quotationOnline = async (page: Page) => {
  const find = async (model: string, domain: unknown[]) => (await rpc(page.request, model, "search", [domain, 0, 1]))[0] as number | undefined;
  let id = await find("sales.order", [["customer_reference", "=", "S-ARABIC"]]);
  if (!id) {
    const lang = await find("sys.lang", [["code", "=", "ar_SA"]]);
    const [customer] = await rpc(page.request, "contact.contact", "create", [[{ name: "ليلى", lang_id: lang }]]);
    const lines = [["create", 0, { product_id: await find("catalog.product", [["code", "=", "DESK-01"]]) }], ["create", 0, { product_id: await find("catalog.product", [["code", "=", "LAMP-01"]]), optional: true }]];
    [id] = await rpc(page.request, "sales.order", "create", [[{ name: "S-ARABIC", customer_reference: "S-ARABIC", date: "2026-06-15", valid_until: "2099-01-31", contact_id: customer, line_ids: lines }]]);
    await rpc(page.request, "sales.order", "action_mark_sent", [], [id!]);
  }
  const { url } = await rpc(page.request, "sales.order", "action_open_online", [], [id!]);
  await page.goto(`/link/${url.split("/link/")[1]}`);
  await expect(page.getByRole("button", { name: "وقّع واطلب" })).toBeVisible();
};
const chatTimes = (page: Page) => [page.locator(".md-talk-day"), page.locator(".md-talk time"), page.locator(".md-room time")];

const SCREENS: Screen[] = [
  {
    name: "sign-in",
    anonymous: true,
    open: async (page) => {
      await page.goto("/web/login");
      await expect(page.getByRole("button", { name: "تسجيل الدخول", exact: true })).toBeVisible();
    },
  },
  {
    name: "home",
    dark: true,
    open: async (page) => {
      await page.goto("/web");
      await expect(page.locator(".md-app-tile").first()).toBeVisible();
    },
  },
  { name: "contacts-list", open: contactList },
  {
    name: "contacts-kanban",
    open: async (page) => {
      await page.goto("/web/contacts?view=kanban");
      await expect(page.locator(".md-card").first()).toBeVisible();
    },
  },
  { name: "contact-form", dark: true, open: contactForm, mask: dates },
  {
    name: "deals",
    open: async (page) => {
      await page.goto("/web/deals?view=kanban");
      await expect(page.locator(".md-card").first()).toBeVisible();
    },
    mask: (page) => [...dates(page), page.locator(".md-card")],
  },
  {
    name: "calendar",
    open: async (page) => {
      await page.goto("/web/agenda?view=calendar");
      await expect(page.locator(".md-cal-head").first()).toBeVisible();
    },
  },
  {
    name: "settings",
    open: async (page) => {
      await page.goto("/web");
      await page.locator(".md-app-tile", { hasText: "الإعدادات" }).click();
      await expect(page.locator(".md-breadcrumbs h1")).toHaveText("الإعدادات");
    },
  },
  {
    name: "profile",
    open: async (page) => {
      await page.goto("/web");
      await page.getByRole("button", { name: "قائمة المستخدم" }).click();
      await page.getByRole("button", { name: "ملفي الشخصي" }).click();
      await expect(page.getByRole("dialog", { name: "ملفي الشخصي" })).toBeVisible();
    },
  },
  {
    name: "custom-filter",
    open: async (page) => {
      await contactList(page);
      await page.getByRole("button", { name: "المرشّحات والتجميع" }).click();
      await page.getByRole("button", { name: "مرشّح مخصص…" }).click();
      await expect(page.getByRole("dialog", { name: "مرشّح مخصص" })).toBeVisible();
    },
  },
  { name: "discuss", open: room, mask: chatTimes },
  { name: "phone-home", phone: true, open: async (page) => expect(page.locator(".md-app-tile").first()).toBeVisible() },
  { name: "phone-list", phone: true, open: contactList },
  { name: "phone-form", phone: true, open: contactForm, mask: dates },
  { name: "phone-discuss", phone: true, open: room, mask: chatTimes },
  { name: "phone-quotation-online", phone: true, open: quotationOnline },
];

test.beforeAll(async ({ playwright, baseURL, browserName }) => {
  test.skip(browserName !== "chromium", "the pictures are Chromium's");
  const request = await playwright.request.newContext({ baseURL });
  const answer = await request.post("/web/session/login", { data: { login: "admin", password: "admin" } });
  expect(answer.ok(), await answer.text()).toBeTruthy();
  if (!(await rpc(request, "auth.user", "search", [[["login", "=", LOGIN]]])).length) {
    const arabic = await rpc(request, "sys.lang", "search", [[["code", "=", "ar_SA"], ["active", "in", [true, false]]]]);
    await rpc(request, "sys.lang", "write", [{ active: true }], arabic);
    const [admin] = await rpc(request, "auth.user", "search_read", [[["login", "=", "admin"]], ["group_ids"]]);
    await rpc(request, "auth.user", "create", [{ name: "ليلى", login: LOGIN, password: PASSWORD, lang: "ar_SA", tz: "UTC", group_ids: [["set", 0, admin.group_ids]] }]);
  }
  await request.dispose();
});

for (const theme of ["light", "dark"] as const) {
  test.describe(`arabic ${theme}`, () => {
    test.use({ colorScheme: theme, timezoneId: "UTC", locale: "ar-SA" });
    for (const screen of SCREENS.filter((one) => theme === "light" || one.dark)) {
      test(screen.name, async ({ page }) => {
        const errors: string[] = [];
        page.on("pageerror", (error) => errors.push(String(error)));
        await page.clock.setFixedTime(new Date("2026-06-15T10:00:00Z"));
        await page.setViewportSize(screen.phone ? { width: 390, height: 844 } : { width: 1440, height: 900 });
        if (!screen.anonymous) await login(page);
        await screen.open(page);
        await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
        await page.evaluate(() => document.fonts.ready);
        await page.waitForTimeout(400); // the last glass refraction and pop-in
        const sideways = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
        expect(sideways, "scrolls sideways").toBeLessThanOrEqual(0);
        await expect(page).toHaveScreenshot(`ar-${screen.name}-${theme}.png`, { mask: screen.mask?.(page) ?? [] });
        const axe = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
        const serious = axe.violations
          .filter((v) => v.impact === "serious" || v.impact === "critical")
          .map((v) => `${v.id}: ${v.help} (${v.nodes.map((n) => n.target.join(" ")).slice(0, 4).join(", ")})`);
        expect(serious).toEqual([]);
        expect(errors).toEqual([]);
      });
    }
  });
}
