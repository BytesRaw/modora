// SPDX-License-Identifier: Apache-2.0
/**
 * Every screen of the client in its glass look (PLAN P16.12). Chromium compares a picture of
 * each screen in light and dark with the one kept next to this file, and runs axe on it: no
 * serious or critical accessibility issue. Firefox and WebKit open the same screens and check
 * that nothing fails and nothing scrolls sideways. Times and dates that change from run to run
 * are masked.
 */
import AxeBuilder from "@axe-core/playwright";
import { type APIRequestContext, expect, type Locator, type Page, test } from "@playwright/test";

async function login(page: Page) {
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  // a failure tells whether the server refused the sign-in or the page did not go on from it
  const answer = page.waitForResponse("**/web/session/login");
  await page.getByRole("button", { name: "Log in" }).click();
  expect((await answer).status(), "the server's answer to the sign-in").toBe(200);
  await expect(page.locator(".md-navbar")).toBeVisible();
  // what the demo data left unread is read, so the chat's count is the same on every screen
  for (const room of await rpc(page.request, "discuss.room", "overview")) {
    if (room.unread) await rpc(page.request, "discuss.room", "mark_read", [room.last.id], [room.id]);
  }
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

async function idOf(page: Page, model: string, domain: unknown[]): Promise<number> {
  const [id] = await rpc(page.request, model, "search", [domain, 0, 1]);
  return id;
}

interface Screen {
  name: string;
  /** Signed out (the sign-in page). */
  anonymous?: boolean;
  open: (page: Page) => Promise<void>;
  /** What changes from run to run. */
  mask?: (page: Page) => Locator[];
  phone?: boolean;
}

const contactForm = async (page: Page) => {
  const id = await idOf(page, "contact.contact", [["name", "=", "Bluefin Logistics"]]);
  await page.goto(`/web/contacts/${id}`);
  // on a phone the top bar holds the title
  await expect(page.locator(".md-form-title, .md-topline .md-crumb-here").filter({ hasText: "Bluefin Logistics" }).first()).toBeVisible();
};
const contactList = async (page: Page) => {
  await page.goto("/web/contacts?view=list");
  await expect(page.locator("tr.md-record").first()).toBeVisible();
};
const priceCheck = async (page: Page) => {
  const read = async (model: string, field: string, value: string) => idOf(page, model, [[field, "=", value]]);
  const customer = await read("contact.contact", "name", "Bluefin Logistics");
  const lines = await Promise.all(["PAPER-A4", "CHAIR-01"].map(async (code) => ["create", 0, { product_id: await read("catalog.product", "code", code), quantity: 3 }]));
  const made = await rpc(page.request, "catalog.price_check", "create", [{ contact_id: customer, date: "2026-06-15", line_ids: lines }]);
  await page.goto(`/web/price-check/${Array.isArray(made) ? made[0] : made}`);
  await expect(page.getByText("VAT 15%").first()).toBeVisible();
};
/** A sent quotation with a heading, a note and an optional item, made once per `reference`. */
const quotation = async (page: Page, reference: string) => {
  const known = await rpc(page.request, "sales.order", "search", [[["customer_reference", "=", reference]], 0, 1]);
  if (known.length) return known[0] as number;
  const product = async (code: string) => idOf(page, "catalog.product", [["code", "=", code]]);
  const lines = [
    { kind: "section", description: "Your office" },
    { product_id: await product("DESK-01"), quantity: 2 },
    { product_id: await product("CHAIR-01"), quantity: 2 },
    { kind: "note", description: "We can deliver from Monday to Thursday." },
    { product_id: await product("LAMP-01"), quantity: 2, optional: true },
  ];
  const values = { name: reference, customer_reference: reference, date: "2026-06-15", valid_until: "2099-01-31", contact_id: await idOf(page, "contact.contact", [["name", "=", "Jonas Weber"]]) };
  const [id] = await rpc(page.request, "sales.order", "create", [[{ ...values, line_ids: lines.map((line) => ["create", 0, line]) }]]);
  await rpc(page.request, "sales.order", "action_mark_sent", [], [id]);
  return id as number;
};
const quotationForm = async (page: Page) => {
  await page.goto(`/web/quotations/${await quotation(page, "S-FORM")}`);
  await expect(page.getByText("[DESK-01] Standing desk").first()).toBeVisible();
};
const quotationOnline = async (page: Page) => {
  const { url } = await rpc(page.request, "sales.order", "action_open_online", [], [await quotation(page, "S-ONLINE")]);
  await page.goto(`/link/${url.split("/link/")[1]}`);
  await expect(page.getByRole("button", { name: "Sign and order" })).toBeVisible();
};
/** The request of the demo data that three suppliers answered. */
const compare = async (page: Page) => {
  const id = await idOf(page, "purchasing.request", [["subject", "=", "New meeting rooms"]]);
  await rpc(page.request, "purchasing.request", "write", [{ answer_until: "2099-01-31" }], [id]); // the demo's follows the day
  await page.goto(`/web/purchase-requests/${id}`);
  await expect(page.getByRole("region", { name: "Compare the answers" }).getByText("Cheapest").nth(1)).toBeVisible();
};
/** What a supplier sees of a request: prices to fill in. */
const answerOnline = async (page: Page) => {
  const known = await rpc(page.request, "purchasing.order", "search", [[["supplier_reference", "=", "P-ONLINE"]], 0, 1]);
  let id = known[0];
  if (!id) {
    const line = { product_id: await idOf(page, "catalog.product", [["code", "=", "CHAIR-01"]]), quantity: 12 };
    const values = { name: "P-ONLINE", supplier_reference: "P-ONLINE", date: "2026-06-15", answer_until: "2099-01-31", contact_id: await idOf(page, "contact.contact", [["name", "=", "Jonas Weber"]]) };
    [id] = await rpc(page.request, "purchasing.order", "create", [[{ ...values, line_ids: [["create", 0, line]] }]]);
    await rpc(page.request, "purchasing.order", "action_mark_asked", [], [id]);
  }
  const { url } = await rpc(page.request, "purchasing.order", "action_open_online", [], [id]);
  await page.goto(`/link/${url.split("/link/")[1]}`);
  await expect(page.getByRole("button", { name: "Send the answer" })).toBeVisible();
};
/** An entry of the books, posted in a year of its own so that its number is always the same. */
const entry = async (page: Page) => {
  const known = await rpc(page.request, "accounting.entry", "search", [[["memo", "=", "Chairs for the office"]], 0, 1]);
  let id = known[0];
  if (!id) {
    const line = async (code: string, side: "debit" | "credit") => ["create", 0, { account_id: await idOf(page, "accounting.account", [["code", "=", code]]), [side]: 640 }];
    const values = { memo: "Chairs for the office", reference: "CH-118", date: "2020-06-15", journal_id: await idOf(page, "accounting.journal", [["code", "=", "GEN"]]) };
    [id] = await rpc(page.request, "accounting.entry", "create", [[{ ...values, line_ids: [await line("1800", "debit"), await line("1200", "credit")] }]]);
    await rpc(page.request, "accounting.entry", "action_post", [], [id]);
  }
  await page.goto(`/web/journal-entries/${id}`);
  await expect(page.getByText("1800 Office equipment")).toBeVisible();
};
const room = async (page: Page) => {
  const [{ id }] = (await rpc(page.request, "discuss.room", "overview")).filter((known: { name: string }) => known.name === "General");
  await page.goto(`/web/discuss/${id}`);
  await expect(page.getByRole("log", { name: "Messages" }).getByText("I will take care of the leaflets.")).toBeVisible();
};
const chatTimes = (page: Page) => [page.locator(".md-talk-day"), page.locator(".md-talk time"), page.locator(".md-room time")];
const customFilter = async (page: Page) => {
  await contactList(page);
  await page.getByRole("button", { name: "Filters and grouping" }).click();
  await page.getByRole("button", { name: "Custom filter…" }).click();
  const dialog = page.getByRole("dialog", { name: "Custom filter" });
  await dialog.getByLabel("Value").fill("log");
  await dialog.getByRole("button", { name: "Add a rule" }).click();
  await dialog.getByLabel("Field").nth(1).selectOption({ label: "Country" });
  await expect(dialog.getByRole("radio", { name: "Any of these" })).toBeVisible();
};
const dates = (page: Page) => [page.locator("time"), page.locator(".md-message-date, .md-date, [data-name*='date']")];

const SCREENS: Screen[] = [
  {
    name: "sign-in",
    anonymous: true,
    open: async (page) => {
      await page.goto("/web/login");
      await expect(page.getByRole("button", { name: "Log in" })).toBeVisible();
    },
  },
  {
    name: "home",
    open: async (page) => {
      await page.goto("/web");
      await expect(page.locator(".md-app-tile").first()).toBeVisible();
    },
  },
  {
    name: "contacts-kanban",
    open: async (page) => {
      await page.goto("/web/contacts?view=kanban");
      await expect(page.locator(".md-card").first()).toBeVisible();
    },
  },
  { name: "contacts-list", open: contactList },
  { name: "contact-form", open: contactForm, mask: dates },
  {
    name: "order-form",
    open: async (page) => {
      // one order for every run of the screen, so its number and the customer's count stay put
      let id = await idOf(page, "shop.order", [["note", "=", "Screens"]]);
      if (!id) {
        // not Bluefin: its form is a screen too, and would count the order
        const customer = await idOf(page, "contact.contact", [["name", "=", "Dune Analytics"]]);
        const created = await rpc(page.request, "shop.order", "create", [
          {
            customer_id: customer,
            note: "Screens",
            line_ids: [
              ["create", 0, { product: "Glass panel", quantity: 3, price: 120 }],
              ["create", 0, { product: "Mounting kit", quantity: 1, price: 45.5 }],
            ],
          },
        ]);
        id = Array.isArray(created) ? created[0] : created;
      }
      await page.goto(`/web/shop-orders/${id}`);
      await expect(page.getByRole("toolbar", { name: "Write" })).toBeVisible();
    },
    mask: (page) => [...dates(page), page.getByLabel("Order date", { exact: true })],
  },
  {
    // by customer and status: the demo orders are dated the day they were made
    name: "orders-pivot",
    open: async (page) => {
      await page.goto("/web/shop-orders?view=pivot");
      await page.getByRole("button", { name: "Order date: Month" }).click();
      await page.getByRole("menuitem", { name: "Remove" }).click();
      await page.getByRole("button", { name: "Add to columns" }).click();
      await page.getByRole("menuitem", { name: "Status", exact: true }).click();
      await expect(page.locator(".md-pivot thead")).toContainText("Draft");
    },
  },
  {
    name: "orders-graph",
    open: async (page) => {
      await page.goto("/web/shop-orders?view=graph");
      await page.getByRole("button", { name: "Order date: Month" }).click();
      await page.getByRole("menuitem", { name: "Remove" }).click();
      await expect(page.locator(".md-chart-bar").first()).toBeVisible();
    },
  },
  {
    // the fixed day of these pictures has no orders: the empty month, always the same
    name: "orders-calendar",
    open: async (page) => {
      await page.goto("/web/shop-orders?view=calendar");
      await expect(page.getByRole("heading", { name: "June 2026" })).toBeVisible();
    },
  },
  {
    name: "orders-grouped",
    open: async (page) => {
      await page.goto("/web/shop-orders?view=kanban");
      await expect(page.locator("section[data-column]").first()).toBeVisible();
    },
    mask: (page) => [...dates(page), page.locator(".md-card")],
  },
  {
    name: "settings",
    open: async (page) => {
      await page.goto("/web");
      await page.locator(".md-app-tile", { hasText: "Settings" }).click();
      await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Settings");
    },
  },
  {
    name: "profile",
    open: async (page) => {
      await page.goto("/web");
      await page.getByRole("button", { name: "User menu" }).click();
      await page.getByRole("button", { name: "My profile" }).click();
      await expect(page.getByRole("dialog", { name: "My profile" })).toBeVisible();
    },
  },
  {
    name: "companies",
    open: async (page) => {
      await contactList(page);
      await page.getByRole("button", { name: "Companies:" }).click();
      await expect(page.getByRole("button", { name: "With branches" })).toBeVisible();
    },
  },
  {
    name: "companies-ticked",
    open: async (page) => {
      await contactList(page);
      await page.getByRole("button", { name: "Companies:" }).click();
      await page.getByRole("button", { name: "Choose companies…" }).click();
      await page.getByRole("checkbox", { name: /Harbour Trading/ }).check();
    },
  },
  {
    name: "phone-companies",
    phone: true,
    open: async (page) => {
      await contactList(page);
      await page.getByRole("button", { name: /^User menu/ }).click();
      await page.getByRole("button", { name: "Companies:" }).click();
      await expect(page.getByRole("button", { name: "With branches" })).toBeVisible();
    },
  },
  {
    name: "user-menu",
    open: async (page) => {
      await page.goto("/web");
      await page.getByRole("button", { name: "User menu" }).click();
      await expect(page.getByRole("button", { name: "My profile" })).toBeVisible();
    },
  },
  {
    name: "notifications",
    open: async (page) => {
      await page.goto("/web");
      await page.getByRole("button", { name: /^Inbox/ }).click();
      await expect(page.getByRole("dialog", { name: "Notifications" })).toBeVisible();
    },
    mask: (page) => [...dates(page), page.locator(".md-notify-item")],
  },
  {
    name: "ora",
    open: async (page) => {
      await contactForm(page);
      await page.getByRole("button", { name: "Ask Ora" }).click();
      await expect(page.getByText("What can I do for you?")).toBeVisible();
    },
    mask: dates,
  },
  {
    name: "export",
    open: async (page) => {
      await contactList(page);
      await page.getByRole("button", { name: "Export", exact: true }).click();
      await expect(page.getByRole("dialog", { name: "Export Contacts" })).toBeVisible();
    },
  },
  {
    name: "import",
    open: async (page) => {
      await contactList(page);
      await page.getByRole("button", { name: "Import", exact: true }).click();
      const dialog = page.getByRole("dialog", { name: "Import Contacts" });
      await dialog.getByLabel("File to import").setInputFiles({
        name: "contacts.csv",
        mimeType: "text/csv",
        buffer: Buffer.from("Name,Email,Notes\nAda Lane,ada@example.com,first\nBo Stone,bo@example.com,second\n"),
      });
      await expect(dialog.getByLabel("Field for Name")).toHaveValue("name");
    },
  },
  {
    name: "palette",
    open: async (page) => {
      await contactList(page);
      await page.keyboard.press("Control+k");
      await page.getByRole("combobox", { name: "Search everything" }).fill("con");
      await expect(page.getByRole("option").first()).toBeVisible();
    },
  },
  {
    name: "search-panel",
    open: async (page) => {
      await contactList(page);
      await page.getByRole("button", { name: "Filters and grouping" }).click();
      await page.getByRole("checkbox", { name: "Country" }).click();
      await page.getByLabel("Custom group").selectOption({ label: "Created" });
      await expect(page.getByLabel("Period of Created")).toHaveValue("month");
      // the groups are named after the month the database was made; a mask would cover the panel
      await page.addStyleTag({ content: ".md-groups { visibility: hidden; }" });
    },
  },
  {
    name: "custom-filter",
    open: customFilter,
  },
  {
    name: "discuss",
    open: async (page) => {
      await room(page);
      await page.getByRole("button", { name: "About this conversation" }).click();
      await expect(page.getByRole("complementary", { name: "About this conversation" }).getByText("Demo User")).toBeVisible();
    },
    mask: chatTimes,
  },
  {
    name: "discuss-panel",
    open: async (page) => {
      await contactForm(page);
      await page.getByRole("button", { name: "Discuss", exact: true }).click();
      await expect(page.getByText("Where do you want to talk about it?")).toBeVisible();
    },
    mask: (page) => [...dates(page), ...chatTimes(page)],
  },
  {
    name: "product-form",
    open: async (page) => {
      await page.goto(`/web/products/${await idOf(page, "catalog.product", [["code", "=", "SHIRT"]])}`);
      await page.getByRole("tab", { name: "Variants" }).click();
      await expect(page.getByText("Colour: Blue").first()).toBeVisible();
    },
  },
  { name: "price-check", open: priceCheck },
  { name: "quotation-form", open: quotationForm, mask: dates },
  { name: "quotation-online", open: quotationOnline },
  { name: "purchase-compare", open: compare, mask: dates },
  { name: "purchase-online", open: answerOnline },
  { name: "entry-form", open: entry },
  {
    name: "connections",
    open: async (page) => {
      await page.goto("/web/connections");
      await expect(page.getByRole("button", { name: "Switch off" }).first()).toBeVisible();
    },
  },
  { name: "phone-discuss", phone: true, open: room, mask: chatTimes },
  { name: "phone-list", phone: true, open: contactList },
  { name: "phone-custom-filter", phone: true, open: customFilter },
  { name: "phone-form", phone: true, open: contactForm, mask: dates },
  { name: "phone-price-check", phone: true, open: priceCheck },
  { name: "phone-quotation-form", phone: true, open: quotationForm, mask: dates },
  { name: "phone-quotation-online", phone: true, open: quotationOnline },
  { name: "phone-purchase-compare", phone: true, open: compare, mask: dates },
  { name: "phone-purchase-online", phone: true, open: answerOnline },
  { name: "phone-entry-form", phone: true, open: entry },
];

for (const theme of ["light", "dark"] as const) {
  test.describe(theme, () => {
    // a fixed day and hour for the home screen's date and greeting, and one timezone
    test.use({ colorScheme: theme, timezoneId: "UTC", locale: "en-US" });
    for (const screen of SCREENS) {
      test(screen.name, async ({ page, browserName, baseURL }) => {
        const errors: string[] = [];
        // WebKit's words for a request that starts while its page is being left (the sign-in goes
        // straight on to another address); our own server has no access control to fail
        const left = `Fetch API cannot load ${baseURL?.replace("//", " /")}/`;
        page.on("pageerror", (error) => {
          const text = String(error);
          if (browserName === "webkit" && text.startsWith(left) && text.endsWith("due to access control checks.")) return;
          errors.push(text);
        });
        await page.clock.setFixedTime(new Date("2026-06-15T10:00:00Z"));
        await page.setViewportSize(screen.phone ? { width: 390, height: 844 } : { width: 1440, height: 900 });
        if (!screen.anonymous) await login(page);
        await screen.open(page);
        await page.evaluate(() => document.fonts.ready);
        await page.waitForTimeout(400); // the last glass refraction and pop-in
        const sideways = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
        expect(sideways, "scrolls sideways").toBeLessThanOrEqual(0);
        if (browserName === "chromium") {
          await expect(page).toHaveScreenshot(`${screen.name}-${theme}.png`, { mask: screen.mask?.(page) ?? [] });
          const axe = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
          const serious = axe.violations
            .filter((v) => v.impact === "serious" || v.impact === "critical")
            .map((v) => `${v.id}: ${v.help} (${v.nodes.map((n) => n.target.join(" ")).slice(0, 4).join(", ")})`);
          expect(serious).toEqual([]);
        }
        expect(errors).toEqual([]);
      });
    }
  });
}
