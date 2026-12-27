// SPDX-License-Identifier: Apache-2.0
/** The shell: the apps home, the sidebar of an app, the user menu, the profile and the theme;
 * PLAN P16.5: the glass shell at 360, 720, 1280 and 1920 px, with and without Ora open. */
import { type APIRequestContext, expect, type Page, test } from "@playwright/test";

async function login(page: Page, user: string, password: string) {
  await page.goto("/web");
  await page.getByLabel("Login").fill(user);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
}

test.beforeEach(async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
});

test("the apps button goes home; the sidebar opens an app's menus", async ({ page }) => {
  await login(page, "admin", "admin");
  await page.locator(".md-app-tile", { hasText: "Contacts" }).click();
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Contacts");
  const sidebar = page.getByRole("navigation", { name: "Menu" });
  await sidebar.getByRole("link", { name: "Tags" }).click();
  await expect(page.locator(".md-breadcrumbs h1")).toHaveText("Contact tags");
  await expect(sidebar.getByRole("link", { name: "Tags" })).toHaveAttribute("aria-current", "page");
  // sections fold
  await sidebar.getByRole("button", { name: "Configuration" }).click();
  await expect(sidebar.getByRole("link", { name: "Tags" })).toBeHidden();

  await page.getByRole("link", { name: "Apps" }).click();
  await expect(page).toHaveURL(/\/web$/);
  await expect(page.locator(".md-app-tile", { hasText: "Contacts" })).toBeVisible();
  await expect(page.locator(".md-app-tile", { hasText: "Settings" })).toBeVisible();
  // app icons: SVG files of the addons' static folders, drawn on the tiles
  for (const [app, file] of [["Contacts", "contact/icons/app.svg"], ["Settings", "base/icons/settings.svg"]]) {
    await expect(page.locator(".md-app-tile", { hasText: app }).locator(".md-app-glyph")).toBeVisible();
    const icon = await page.request.get(`/web/static/${file}`);
    expect(icon.ok()).toBe(true);
    expect(icon.headers()["content-type"]).toContain("image/svg+xml");
  }
});

test("addresses name the actions opened in turn and survive a reload", async ({ page }) => {
  await login(page, "admin", "admin");
  await page.locator(".md-app-tile", { hasText: "Contacts" }).click();
  await expect(page).toHaveURL(/\/web\/contacts$/);
  await page.locator(".md-switcher").getByRole("radio", { name: "List" }).click();
  await expect(page).toHaveURL(/\/web\/contacts\?view=list$/);
  await page.locator("tr.md-record", { hasText: "Jonas Weber" }).click();
  await expect(page).toHaveURL(/\/web\/contacts\/\d+$/);
  const contact = new URL(page.url()).pathname;

  // a second action opened from the record: both stay in the address and the breadcrumbs
  await page.goto(`${contact}/contact-tags`);
  const crumbs = page.locator(".md-breadcrumbs");
  await expect(crumbs.locator("h1")).toHaveText("Contact tags");
  await expect(crumbs.locator(".md-crumb")).toHaveText(["Contacts", "Jonas Weber"]);
  await page.locator("tr.md-record", { hasText: "VIP" }).click();
  await expect(page).toHaveURL(new RegExp(`${contact}/contact-tags/\\d+$`));
  await page.reload();
  await expect(crumbs.locator(".md-crumb")).toHaveText(["Contacts", "Jonas Weber", "Contact tags"]);
  await expect(page.getByLabel("Name", { exact: true })).toHaveValue("VIP");
  await crumbs.getByRole("button", { name: "Jonas Weber" }).click();
  await expect(page).toHaveURL(new RegExp(`${contact}$`));
  await expect(page.locator(".md-form-title")).toHaveText("Jonas Weber");
  // the sidebar follows the first action
  const sidebar = page.getByRole("navigation", { name: "Menu" });
  await expect(sidebar.getByRole("link", { name: "Contacts" })).toHaveAttribute("aria-current", "page");

  // new records, ids and external ids work as addresses too
  await page.goto("/web/contacts/new");
  await expect(page.locator(".md-form-title")).toHaveText("New");
  await page.goto("/web/contact.action_tags");
  await expect(crumbs.locator("h1")).toHaveText("Contact tags");
  await page.goto("/web/no-such-action");
  await expect(page.getByRole("alert")).toContainText("not found");
});

test("the trail and the search sit in the top bar; the form's pager walks the list", async ({ page }) => {
  await login(page, "admin", "admin");
  await page.goto("/web/contacts?view=list");
  const navbar = page.locator(".md-navbar");
  await expect(navbar.locator(".md-breadcrumbs h1")).toHaveText("Contacts");
  await expect(navbar.getByRole("search")).toBeVisible();
  await expect(page.locator(".md-main .md-breadcrumbs")).toHaveCount(0); // one trail only
  // the view switcher shows icons, named for screen readers
  await expect(page.locator(".md-switcher").getByRole("radio", { name: "Kanban" })).toHaveText("");

  // "select all" lines up with the rows' checkboxes
  const rows = page.locator("tr.md-record");
  await expect(rows.first()).toBeVisible();
  const head = await page.locator("thead .md-select-cell").boundingBox();
  const cell = await rows.first().locator(".md-select-cell").boundingBox();
  expect(Math.abs((head?.x ?? 0) - (cell?.x ?? 99))).toBeLessThan(1);

  const names = await rows.locator("td:nth-child(2)").allTextContents();
  await rows.first().click();
  await expect(page.locator(".md-form-title")).toHaveText(names[0]);
  await expect(navbar.locator(".md-breadcrumbs")).toContainText(`Contacts/${names[0]}`);
  await expect(navbar.getByRole("search")).toHaveCount(0);
  const pager = page.getByRole("group", { name: "Pager" });
  await expect(pager).toContainText(`1 / ${names.length}`);
  await expect(pager.getByRole("button", { name: "Previous record" })).toBeDisabled();

  // unsaved changes are saved before the pager moves on
  await page.getByLabel("Job position").fill("Pager check");
  await pager.getByRole("button", { name: "Next record" }).click();
  await expect(page.locator(".md-form-title")).toHaveText(names[1]);
  await expect(pager).toContainText(`2 / ${names.length}`);
  await pager.getByRole("button", { name: "Previous record" }).click();
  await expect(page.locator(".md-form-title")).toHaveText(names[0]);
  await expect(page.getByLabel("Job position")).toHaveValue("Pager check");
  await page.getByLabel("Job position").fill("Operations Manager");
  await page.getByLabel("Job position").press("Tab");
  await page.locator(".md-save-bar").getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".md-save-bar")).toHaveCount(0);

  // the trail's step back returns to the list; opened by its address, a form has no pager
  await navbar.locator(".md-breadcrumbs").getByRole("button", { name: "Contacts" }).click();
  await rows.first().click();
  await expect(page.locator(".md-form-title")).toHaveText(names[0]);
  await page.reload();
  await expect(pager).toContainText(`1 / ${names.length}`); // a reload keeps it
  const other = await page.context().newPage();
  await other.goto(page.url());
  await expect(other.locator(".md-form-title")).toHaveText(names[0]);
  await expect(other.getByRole("group", { name: "Pager" })).toHaveCount(0);
  await other.close();
});

test("the sun and moon button turns the theme", async ({ page }) => {
  await login(page, "demo", "demo");
  const html = page.locator("html");
  const night = await html.evaluate((root) => root.hasAttribute("data-night"));
  await page.getByRole("button", { name: night ? "Switch to light" : "Switch to dark" }).click();
  await expect(html).toHaveAttribute("data-theme", night ? "light" : "dark");
  await page.getByRole("button", { name: night ? "Switch to dark" : "Switch to light" }).click();
  await expect(html).toHaveAttribute("data-theme", night ? "dark" : "light");
});

test("the profile changes the user's preferences, theme and password", async ({ page }) => {
  await login(page, "demo", "demo");
  const html = page.locator("html");

  // the theme from the user menu applies at once and is kept across reloads
  const saved = () => page.waitForResponse((response) => response.url().endsWith("/update_preferences") && response.ok());
  await page.getByRole("button", { name: "User menu" }).click();
  const theme = saved();
  await page.getByRole("radio", { name: "Dark" }).click();
  await expect(html).toHaveAttribute("data-theme", "dark");
  await theme;
  await page.reload();
  await expect(html).toHaveAttribute("data-theme", "dark");
  await expect(html).toHaveAttribute("data-night", "");

  // clear or tinted glass, next to the theme
  await expect(html).toHaveAttribute("data-glass", "clear");
  await page.getByRole("button", { name: "User menu" }).click();
  const glass = saved();
  await page.getByRole("radio", { name: "Tinted", exact: true }).click();
  await expect(html).toHaveAttribute("data-glass", "tinted");
  await glass;
  await page.reload();
  await expect(html).toHaveAttribute("data-glass", "tinted");

  // the profile dialog
  await page.getByRole("button", { name: "User menu" }).click();
  await page.getByRole("button", { name: "My profile" }).click();
  const dialog = page.getByRole("dialog", { name: "My profile" });
  await expect(dialog).toBeVisible();
  await dialog.getByLabel("Name", { exact: true }).fill("Demo Person");
  await dialog.getByLabel("Email", { exact: true }).fill("demo.person@example.com");
  await dialog.getByRole("combobox", { name: "Notifications" }).selectOption("Daily digest"); // the mail module's choice
  await dialog.getByText("Light", { exact: true }).click();
  await expect(html).toHaveAttribute("data-theme", "light"); // previewed
  await expect(html).not.toHaveAttribute("data-night", "");
  await dialog.getByText("Clear", { exact: true }).click();
  await expect(html).toHaveAttribute("data-glass", "clear");
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.locator(".md-user-name")).toHaveText("Demo Person");
  await page.reload();
  await expect(html).toHaveAttribute("data-theme", "light");
  await expect(html).toHaveAttribute("data-glass", "clear");
  await expect(page.locator(".md-user-name")).toHaveText("Demo Person");

  // a theme previewed and cancelled is dropped
  await page.getByRole("button", { name: "User menu" }).click();
  await page.getByRole("button", { name: "My profile" }).click();
  await expect(dialog.getByRole("combobox", { name: "Notifications" })).toHaveValue("digest");
  await dialog.getByText("Dark", { exact: true }).click();
  await expect(html).toHaveAttribute("data-theme", "dark");
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(html).toHaveAttribute("data-theme", "light");

  // password: a mismatch is refused, then changed and changed back
  await page.getByRole("button", { name: "User menu" }).click();
  await page.getByRole("button", { name: "My profile" }).click();
  const password = dialog.getByRole("form", { name: "Change password" });
  await password.getByLabel("Current password").fill("demo");
  await password.getByLabel("New password", { exact: true }).fill("demo-2");
  await password.getByLabel("Confirm new password").fill("demo-3");
  await password.getByRole("button", { name: "Change password" }).click();
  await expect(password.getByRole("alert")).toHaveText("The new passwords do not match.");
  await password.getByLabel("Confirm new password").fill("demo-2");
  await password.getByRole("button", { name: "Change password" }).click();
  await expect(password.getByRole("status")).toContainText("Password changed");
  await password.getByLabel("Current password").fill("demo-2");
  await password.getByLabel("New password", { exact: true }).fill("demo");
  await password.getByLabel("Confirm new password").fill("demo");
  await password.getByRole("button", { name: "Change password" }).click();
  await expect(password.getByRole("status")).toContainText("Password changed");

  // back to the defaults for other tests
  await dialog.getByLabel("Name", { exact: true }).fill("Demo User");
  await dialog.getByText("System", { exact: true }).click();
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(dialog).toBeHidden();
  await expect(html).not.toHaveAttribute("data-theme", /.+/);
});

async function rpc(request: APIRequestContext, model: string, method: string, args: unknown[] = [], ids: number[] = []) {
  const info = await (await request.get("/web/session/info")).json();
  const response = await request.post(`/rpc/${model}/${method}`, {
    headers: { "X-CSRF-Token": info.csrf_token },
    data: { ids, args, kwargs: {}, context: {} },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

/** Nothing scrolls sideways: not the page, not the stage the views sit on. */
async function expectNoSidewaysScroll(page: Page, where: string) {
  const widths = await page.evaluate(() => {
    const main = document.querySelector(".md-main");
    return {
      page: document.documentElement.scrollWidth - document.documentElement.clientWidth,
      stage: main ? main.scrollWidth - main.clientWidth : 0,
    };
  });
  expect(widths, `${where}: sideways overflow in px`).toEqual({ page: 0, stage: 0 });
}

test("the shell fits phones, tablets and desktops, with and without Ora", async ({ page }) => {
  test.setTimeout(120_000);
  await login(page, "admin", "admin");
  // Ora needs a model: a scripted one, unless an earlier test chose one
  const settings = await rpc(page.request, "sys.settings", "default_get", [["ai_llm_agent"]]);
  if (!settings.ai_llm_agent) {
    const [provider] = await rpc(page.request, "ai.provider", "create", [[{ name: "Shell script", kind: "fake", fake_script: ["Hello."] }]]);
    const [llm] = await rpc(page.request, "ai.llm", "create", [[{ name: "Shell model", model_id: "shell-1", kind: "fake", provider_id: provider }]]);
    const created = await rpc(page.request, "sys.settings", "create", [[{ ai_llm_agent: llm }]]);
    await rpc(page.request, "sys.settings", "execute", [], created);
  }
  const contact = (await rpc(page.request, "contact.contact", "name_search", ["Jonas"]))[0][0];

  for (const width of [360, 720, 1280, 1920]) {
    await page.setViewportSize({ width, height: width < 600 ? 780 : 900 });
    const phone = width <= 860;
    for (const ora of [false, true]) {
      const label = `${width} px${ora ? ", Ora open" : ""}`;
      await page.goto("/web");
      await expect(page.locator(".md-app-tile", { hasText: "Contacts" })).toBeVisible();
      const small = width <= 600; // Ora is in the user's sheet, and fills the screen
      const askOra = page.getByRole("button", { name: "Ask Ora" });
      if (small && ora) {
        await page.getByRole("button", { name: /^User menu/ }).click();
        await askOra.click();
      } else if (!small && (await askOra.getAttribute("aria-pressed")) !== String(ora)) await askOra.click();
      const panel = page.getByRole("complementary", { name: "Ora" });
      await expect(panel).toBeVisible({ visible: ora });
      await expectNoSidewaysScroll(page, `home, ${label}`);

      if (small && ora) {
        expect((await panel.boundingBox())!.width).toBe(width);
        await panel.getByRole("button", { name: /^Close/ }).click();
        await expect(panel).toBeHidden();
        continue;
      }

      await page.goto("/web/contacts?view=list");
      await expect(page.locator("tr.md-record").first()).toBeVisible();
      await expectNoSidewaysScroll(page, `list, ${label}`);
      // the app's menus: the sidebar, or on phones the bottom bar and its drawer
      if (phone) {
        const bar = page.getByRole("navigation", { name: "Sections" });
        await expect(bar.getByRole("link", { name: "Contacts" })).toHaveAttribute("aria-current", "page");
        if (!ora || width > 600) {
          await bar.getByRole("button", { name: "Menu" }).click();
          const menus = small ? page.getByRole("dialog") : page.getByRole("navigation", { name: "Menu" });
          await expect(menus.getByRole("link", { name: "Tags" })).toBeVisible();
          await page.keyboard.press("Escape");
          await expect(menus).toBeHidden();
        }
      } else {
        await expect(page.getByRole("navigation", { name: "Menu" }).getByRole("link", { name: "Tags" })).toBeVisible();
        await expect(page.getByRole("navigation", { name: "Sections" })).toBeHidden();
      }

      await page.goto(`/web/contacts/${contact}`);
      await expect(page.locator(small ? ".md-crumb-here" : ".md-form-title")).toHaveText("Jonas Weber");
      await expectNoSidewaysScroll(page, `form, ${label}`);
      if (ora && width >= 1240) {
        // the content moves aside (an animation): then the panel covers none of it
        await expect
          .poll(async () => {
            const stage = await page.locator(".md-main").boundingBox();
            const side = await panel.boundingBox();
            return Boolean(stage && side && stage.x + stage.width <= side.x);
          })
          .toBe(true);
      }
    }
  }
  await page.getByRole("button", { name: "Ask Ora" }).click(); // leave it closed for later tests
});

test("an addon's panel shows beside the app tiles; without one the tiles take the room", async ({ page }) => {
  await login(page, "admin", "admin");
  const tiles = page.getByRole("navigation", { name: "Apps" });
  const alone = (await tiles.boundingBox())?.width ?? 0;
  await page.evaluate(async () => {
    const web = "@modora/web";
    const { HomePanel, registry } = await import(/* @vite-ignore */ web);
    const { createElement } = await import(/* @vite-ignore */ "react");
    registry.homePanels.add("zz_test", () => createElement(HomePanel, { title: "Team notes" }, "Hello from an addon."));
  });
  const panel = page.getByRole("region", { name: "Team notes" });
  await expect(panel).toContainText("Hello from an addon.");
  const shared = (await tiles.boundingBox())?.width ?? 0;
  expect(shared).toBeLessThan(alone);
});

test("the page declares its icon, so browsers do not ask for /favicon.ico", async ({ page }) => {
  await page.goto("/web/login");
  const href = await page.locator('link[rel="icon"]').getAttribute("href");
  expect(href).toBeTruthy();
  const icon = await page.request.get(href as string);
  expect(icon.status()).toBe(200);
  expect(icon.headers()["content-type"]).toContain("image/svg+xml");
});
