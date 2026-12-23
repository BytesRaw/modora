// SPDX-License-Identifier: Apache-2.0
/** PLAN P18.4: a script is written after signing in again, tried without leaving anything
 * behind, saved, run from the form it is for, and an older version restored. */
import { expect, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

const SCRIPT = `Shout ${Date.now()}`;
const PERSON = "Script Sally";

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

async function xmlId(page: Page, name: string): Promise<number> {
  const [found] = await rpc(page.request, "sys.external_id", "search_read", [[["module", "=", "base"], ["name", "=", name]], ["res_id"]]);
  return found.res_id;
}

test.setTimeout(120_000); // many screens, each on a loaded machine

test("a script is written, tried, run and restored", async ({ page }) => {
  await login(page);
  const [admin, group] = [await xmlId(page, "user_admin"), await xmlId(page, "group_script")];
  await rpc(page.request, "auth.user", "write", [{ group_ids: [["link", group, 0]] }], [admin]);
  const created = await rpc(page.request, "contact.contact", "create", [{ name: PERSON }]);
  const person: number = Array.isArray(created) ? created[0] : created;
  let action: number | undefined;
  // as if the sign-in were long ago: the first save is refused until it is confirmed
  let asked = false;
  await page.route("**/rpc/sys.script/*", async (route) => {
    if (!asked && /\/(save|try_code)$/.test(route.request().url())) {
      asked = true;
      await route.fulfill({ status: 403, json: { error: { type: "ConfirmIdentity", message: "Sign in again to save or try a script.", status: 403 } } });
    } else await route.continue();
  });
  try {
    await page.goto("/web/scripts");
    await page.getByRole("button", { name: "New" }).click();
    await page.getByRole("textbox", { name: "Name" }).fill(SCRIPT);
    await page.getByLabel("Model").selectOption({ label: "Contact" });
    const code = page.getByRole("textbox", { name: "Code" });
    await code.fill("import os");
    await code.press("ControlOrMeta+End");
    await code.press("Enter");
    await code.pressSequentially("for person in records:");
    await code.press("Enter"); // indents the next line
    await code.pressSequentially("person.write({'function': person.name.upper()})");
    await expect(code).toHaveValue("import os\nfor person in records:\n    person.write({'function': person.name.upper()})");

    // trying: first who is it, then what is wrong, then what would change
    await page.getByRole("combobox", { name: "Records to try it on" }).fill(PERSON);
    await page.getByRole("option", { name: PERSON }).first().click();
    await page.getByRole("button", { name: "Try it" }).click();
    const again = page.getByRole("dialog", { name: "Sign in again" });
    await again.getByLabel("Password of admin").fill("wrong");
    await again.getByRole("button", { name: "Continue" }).click();
    await expect(again.getByRole("alert")).toContainText("not right");
    await again.getByLabel("Password of admin").fill("admin");
    await again.getByRole("button", { name: "Continue" }).click();
    await expect(again).toBeHidden();
    const trial = page.getByRole("region", { name: "Try it" });
    await expect(trial.getByRole("alert")).toContainText("Line 1: import is not available");
    await code.fill("for person in records:\n    person.write({'function': person.name.upper()})\nlog('shouted')");
    await trial.getByRole("button", { name: "Try it" }).click();
    await expect(trial.getByRole("row", { name: "Job position" })).toContainText("SCRIPT SALLY");
    await expect(trial).toContainText("shouted");
    const [before] = await rpc(page.request, "contact.contact", "read", [["function"]], [person]);
    expect(before.function).toBeFalsy();

    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByRole("button", { name: "Save", exact: true })).toBeHidden();
    const [script] = await rpc(page.request, "sys.script", "search_read", [[["name", "=", SCRIPT]], ["version"]]);
    expect(script.version).toBe(1);

    // from the form it is for
    const made = await rpc(page.request, "sys.action", "create", [
      { name: SCRIPT, type: "server", res_model: "contact.contact", step_ids: [["create", 0, { kind: "script", script_id: script.id }]] },
    ]);
    action = Array.isArray(made) ? made[0] : made;
    await page.goto(`/web/contacts/${person}`);
    await page.getByRole("button", { name: "More", exact: true }).click();
    await page.getByRole("menuitem", { name: SCRIPT }).click();
    await expect(page.getByLabel("Job position")).toHaveValue("SCRIPT SALLY");

    // another version, and back
    await page.goto(`/web/scripts/${script.id}`);
    await page.getByRole("textbox", { name: "Code" }).fill("pass");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByRole("button", { name: "Save", exact: true })).toBeHidden();
    await page.getByRole("tab", { name: "Versions" }).click();
    const versions = page.getByRole("list", { name: "Versions" });
    await expect(versions.getByRole("listitem")).toHaveCount(2);
    await versions.getByRole("button", { name: "Version 1" }).click();
    await expect(page.getByRole("textbox", { name: "Code" })).toHaveValue(/shouted/);
    await page.getByRole("button", { name: "Restore this version" }).click();
    await expect(page.getByRole("button", { name: "Restore this version" })).toBeHidden();
    // the script below shows it at once: the restored code is a version of its own
    await expect(versions.getByRole("listitem")).toHaveCount(3);
    await page.getByRole("tab", { name: "Code" }).click();
    await expect(page.getByRole("textbox", { name: "Code" })).toHaveValue(/shouted/);
  } finally {
    await page.unroute("**/rpc/sys.script/*");
    if (action) await rpc(page.request, "sys.action", "unlink", [], [action]);
    await rpc(page.request, "contact.contact", "unlink", [], [person]);
    await rpc(page.request, "auth.user", "write", [{ group_ids: [["unlink", group, 0]] }], [admin]);
  }
});
