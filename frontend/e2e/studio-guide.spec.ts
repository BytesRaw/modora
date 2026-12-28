// SPDX-License-Identifier: Apache-2.0
/** PLAN P22.6: the example of `docs/guide/shaping.md` ("from a bare form to a finished screen"),
 * step by step. The steps have the titles of the guide, and every button and field that the
 * guide names in italics is one the step uses, so the guide says what the screen says. */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { type APIRequestContext, expect, test } from "@playwright/test";
import { rpc } from "./rpc";

const guide = readFileSync(join(import.meta.dirname, "../../docs/guide/shaping.md"), "utf-8");
const example = guide.split("### An example, from a bare form to a finished screen")[1].split("\n### ")[0];

/** The steps of the guide: what each is called, and what it names on the screen. */
const written = [...example.matchAll(/^\d+\. \*\*(.+?)\.\*\*([\s\S]*?)(?=^\d+\. |^What you made)/gm)].map(([, title, text]) => ({
  title,
  names: [...text.replaceAll(/\s+/g, " ").matchAll(/\*([^*]+)\*/g)].map((match) => match[1]),
}));

async function clean(request: APIRequestContext) {
  const { menus } = await rpc(request, "studio.menu", "load", []);
  const made = menus.filter((menu: { made: boolean }) => menu.made).map((menu: { id: number }) => menu.id);
  if (made.length) await rpc(request, "studio.menu", "apply", [{ delete: made }]);
  const rows = await rpc(request, "studio.customization", "search", [[["model", "like", "contact."]]]);
  if (rows.length) await rpc(request, "studio.customization", "action_original", [], rows);
}

const shots = process.env.MODORA_SHOTS;

test.setTimeout(150_000);

test("the example of the guide", async ({ page }) => {
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();
  await clean(page.request);
  const [industry] = [await rpc(page.request, "contact.industry", "create", [{ name: "Beekeeping", full_name: "Bees and honey" }])].flat();
  const people = [await rpc(page.request, "contact.contact", "create", [{ name: "Honey House", is_company: true, industry_id: industry, child_ids: [["create", 0, { name: "Bea", website: "https://bea.example" }]] }])].flat();

  let used = new Set<string>();
  /** A name that the guide gives too. */
  const the = (name: string) => {
    used.add(name);
    return name;
  };
  const panel = page.getByRole("complementary", { name: "Parts and settings" });
  const bar = page.getByRole("toolbar", { name: "Customize" });
  const form = page.getByRole("region", { name: "The form" });
  const gear = async () => {
    await page.getByRole("button", { name: "Customize this screen" }).click();
    await expect(bar).toBeVisible();
  };
  const save = async () => {
    await bar.getByRole("button", { name: the("Save") }).click();
    await expect(bar).toHaveCount(0);
  };

  const steps: Record<string, () => Promise<void>> = {
    "How many contacts there are": async () => {
      await panel.getByRole("button", { name: the("Counter…") }).click();
      const dialog = page.getByRole("dialog", { name: "New counter" });
      await dialog.getByLabel(the("Counts")).selectOption({ label: the("Contact (Industry)") });
      await dialog.getByRole("textbox", { name: "Label", exact: true }).fill("Contacts");
      await dialog.getByRole("button", { name: the("Add the counter") }).click();
      await expect(dialog).toBeHidden();
    },
    "A look at the web": async () => {
      await panel.getByRole("button", { name: the("Close the settings") }).click();
      await panel.getByRole("button", { name: the("Button…") }).click();
      const dialog = page.getByRole("dialog", { name: "New button" });
      await dialog.getByRole("textbox", { name: "Label", exact: true }).fill("Look it up");
      await dialog.getByLabel(the("What it does")).selectOption({ label: the("Open a link") });
      await dialog.getByLabel(the("Address")).fill("https://example.com/search?q={name}");
      await dialog.getByRole("button", { name: the("Add the button") }).click();
      await expect(dialog).toBeHidden();
    },
    "A better label, in a better place": async () => {
      await form.getByRole("button", { name: `${the("Full name")}, field` }).click();
      const label = panel.getByRole("textbox", { name: the("Label") });
      await label.fill("Description");
      await label.press("Enter");
      await expect(form.getByRole("button", { name: "Description, field" })).toBeVisible();
      await panel.getByRole("button", { name: the("Move down") }).click();
      await expect(bar).toContainText("4 unsaved changes");
      if (shots) await page.screenshot({ path: `${shots}/studio-guide-form.png` });
    },
    Save: async () => {
      await save();
      await expect(page.getByRole("button", { name: "Look it up" })).toBeVisible();
      await page.getByRole("button", { name: /1\s*Contacts/ }).click();
      await expect(page.getByText("Honey House").first()).toBeVisible();
    },
    "A column for the people of a company": async () => {
      await page.goto(`/web/contacts/${people[0]}`);
      await gear();
      await form.locator("[data-part='field:child_ids']").click();
      await expect(panel.getByRole("heading", { name: the("Contacts") })).toBeVisible();
      const lines = panel.getByRole("region", { name: the("Its lines") });
      await lines.getByRole("group", { name: the("List"), exact: true }).getByRole("button", { name: the("Change…") }).click();
      await panel.getByRole("list", { name: the("Fields not shown") }).getByRole("button", { name: the("Website") }).click();
      await expect(bar).toContainText("1 unsaved change");
      await save();
    },
    "An overview": async () => {
      await page.getByRole("link", { name: the("Arrange the menus") }).click();
      const menus = page.getByRole("toolbar", { name: "Menus" });
      await page.getByRole("region", { name: "The menus" }).getByRole("list", { name: "Menus of Contacts", exact: true }).getByRole("button", { name: "Contacts" }).click();
      await menus.getByRole("button", { name: the("New menu…") }).click();
      const dialog = page.getByRole("dialog", { name: "New menu" });
      await dialog.getByRole("textbox", { name: "Name" }).fill("Overview");
      await dialog.getByRole("combobox", { name: "Opens" }).selectOption({ label: the("Contact") });
      await dialog.getByRole("radio", { name: the("A new dashboard") }).click();
      await dialog.getByRole("button", { name: the("Add the menu") }).click();
      await menus.getByRole("button", { name: the("Save") }).click();
      await expect(menus).toContainText("For everyone");
    },
    "Its numbers and charts": async () => {
      await page.goto("/web/contacts");
      await page.getByRole("navigation", { name: "Menu" }).getByRole("link", { name: "Overview" }).click();
      await expect(page.locator(".md-kpi")).toHaveCount(1);
      await gear();
      await panel.getByRole("button", { name: the("New chart or list…") }).click();
      const dialog = page.getByRole("dialog", { name: "New chart or list" });
      await dialog.getByRole("textbox", { name: "Title" }).fill("By industry");
      await dialog.getByLabel("Grouped by").selectOption({ label: the("Industry") });
      await dialog.getByRole("button", { name: the("Add"), exact: true }).click();
      await save();
      await expect(page.getByRole("region", { name: "By industry" }).locator("svg, canvas").first()).toBeVisible();
      if (shots) await page.screenshot({ path: `${shots}/studio-guide-done.png` });
    },
  };

  try {
    expect(written.map((step) => step.title)).toEqual(Object.keys(steps));
    await page.goto(`/web/model-contact.industry/${industry}`);
    await gear();
    for (const { title, names } of written) {
      used = new Set();
      await test.step(title, steps[title]);
      expect([...used], `what the guide names in "${title}"`).toEqual(expect.arrayContaining(names));
    }
  } finally {
    await clean(page.request);
    await rpc(page.request, "contact.contact", "unlink", [], people);
    await rpc(page.request, "contact.industry", "unlink", [], [industry]);
  }
});
