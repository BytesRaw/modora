// SPDX-License-Identifier: Apache-2.0
/**
 * PLAN P12.3: an administrator configures a model provider in the browser and loads its
 * models. P12.7: an automation rule asks Ora to fill a field (scripted model, run by the job
 * worker).
 */
import { type APIRequestContext, expect, type Page, test } from "@playwright/test";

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

test("an administrator configures a provider and tests it", async ({ page }) => {
  await login(page);
  // a provider with a key: the key is stored and never shown again
  await page.goto("/web/ai-providers/new");
  await page.getByRole("textbox", { name: "Name" }).fill("Vendor API");
  await page.getByLabel("Protocol").selectOption({ label: "OpenAI-compatible (chat completions)" });
  await page.getByLabel("API key").fill("sk-test-secret");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".md-form-title")).toHaveText("Vendor API");
  await expect(page.getByRole("switch", { name: "Key set" })).toBeChecked();
  await expect(page.getByLabel("API key")).toHaveValue("");
  await expect(page.getByText("sk-test-secret")).toHaveCount(0);

  // a scripted provider, a model that runs on it, and a test call
  await page.goto("/web/ai-providers/new");
  await page.getByRole("textbox", { name: "Name" }).fill("Office server");
  await page.getByLabel("Protocol").selectOption({ label: "Scripted (tests and demos)" });
  await page.getByLabel("Script").fill('["Ready to help."]');
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".md-form-title")).toHaveText("Office server");
  const provider = page.url();

  await page.goto("/web/ai-models/new");
  await page.getByRole("textbox", { name: "Name" }).fill("Office model");
  await page.getByRole("textbox", { name: "Model id" }).fill("office-1");
  await page.getByLabel("Protocol").selectOption({ label: "Scripted (tests and demos)" });
  await page.getByRole("combobox", { name: "Provider" }).fill("Office");
  await page.getByRole("option", { name: "Office server" }).click();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".md-form-title")).toHaveText("Office model");

  await page.goto(provider);
  await page.getByRole("button", { name: "Test" }).click();
  await expect(page.getByText("OK, Office model answered 'Ready to help.'")).toBeVisible();
  // loading the provider's list of models: the one it runs is already there
  await page.getByRole("button", { name: "Load models" }).click();
  await expect(page.getByText("Loaded 0 new models; 1 already there.")).toBeVisible();

  // the usage of the test is recorded
  await page.goto("/web/ai-usage");
  await expect(page.getByRole("gridcell", { name: "Office model" }).first()).toBeVisible();
});

test("a provider's failing test shows its error on the form", async ({ page }) => {
  await login(page);
  await page.goto("/web/ai-providers/new");
  await page.getByRole("textbox", { name: "Name" }).fill("No key");
  await page.getByLabel("Protocol").selectOption({ label: "Google Gemini API" });
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.locator(".md-form-title")).toHaveText("No key");
  await page.getByRole("button", { name: "Test" }).click();
  await expect(page.getByRole("alert")).toHaveText("The AI provider No key has no API key.");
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

test("an automation rule asks Ora to fill a field", async ({ page }) => {
  await login(page);
  const request = page.request;
  const [contactId] = await rpc(request, "contact.contact", "create", [[{ name: "Ora Lead" }]]);
  try {
    const answer = JSON.stringify({ results: [{ id: contactId, function: "Head of purchasing" }] });
    const [providerId] = await rpc(request, "ai.provider", "create", [[{ name: "Rules script", kind: "fake", fake_script: [{ text: answer }] }]]);
    const [llmId] = await rpc(request, "ai.llm", "create", [[{ name: "Rules model", model_id: "rules-1", kind: "fake", provider_id: providerId }]]);
    const settings = await rpc(request, "sys.settings", "create", [[{ ai_llm_fast: llmId }]]);
    await rpc(request, "sys.settings", "execute", [], settings);

    // the rule: when a contact's notes change, Ora fills the job position from them
    await page.goto("/web/automation-rules/new");
    await page.getByRole("textbox", { name: "Name" }).fill("Ora reads notes");
    await page.getByLabel("Model").selectOption({ label: "Contact" });
    await page.getByLabel("Trigger").selectOption({ label: "Record changed" });
    await page.getByRole("textbox", { name: "Changed fields" }).fill("comment");
    await page.getByRole("button", { name: "Add a line" }).click();
    const line = page.locator(".md-record-table tbody tr").first();
    await line.getByLabel("Kind").selectOption({ label: "Ask Ora" });
    await line.getByLabel("Task").selectOption({ label: "Fill fields" });
    await line.getByRole("textbox", { name: "Read fields" }).fill("comment");
    await line.getByRole("textbox", { name: "Fields to fill" }).fill("function");
    await line.getByRole("textbox", { name: "Fields to fill" }).press("Tab");
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByRole("button", { name: "Save" })).toBeHidden();

    // the notes change: the job worker runs the rule, Ora's answer is checked and written
    await rpc(request, "contact.contact", "write", [{ comment: "Head of purchasing at Acme" }], [contactId]);
    await page.goto(`/web/contacts/${contactId}`);
    await expect(async () => {
      await page.reload();
      await expect(page.getByLabel("Job position")).toHaveValue("Head of purchasing", { timeout: 5_000 });
    }).toPass({ timeout: 30_000 });
    await page.goto("/web/automation-runs");
    await expect(page.locator("tr.md-record", { hasText: "Ora reads notes" }).first()).toContainText("Done");
    // the call is in Ora's usage
    await page.goto("/web/ai-usage");
    await expect(page.getByRole("gridcell", { name: "Rules model" }).first()).toBeVisible();
  } finally {
    // removed again, also when a step failed (later tests count contacts)
    const rules = await rpc(request, "sys.automation_rule", "search", [[["name", "=", "Ora reads notes"]]]);
    if (rules.length) await rpc(request, "sys.automation_rule", "unlink", [], rules);
    await rpc(request, "contact.contact", "unlink", [], [contactId]);
  }
});
