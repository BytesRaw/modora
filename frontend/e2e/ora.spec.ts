// SPDX-License-Identifier: Apache-2.0
/**
 * PLAN P12.6: Ora in the client. With a scripted model, a user asks about the order open on
 * screen, approves the change Ora proposes, and sees the form update without reloading.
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

async function rpc(request: APIRequestContext, model: string, method: string, args: unknown[] = [], ids: number[] = []) {
  const info = await (await request.get("/web/session/info")).json();
  const response = await request.post(`/rpc/${model}/${method}`, {
    headers: { "X-CSRF-Token": info.csrf_token },
    data: { ids, args, kwargs: {}, context: {} },
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

test("Ora answers about the open order and applies an approved change", async ({ page }) => {
  await login(page);
  const request = page.request;
  const [[customerId]] = await rpc(request, "contact.contact", "name_search", [""]);
  const [orderId] = await rpc(request, "shop.order", "create", [[{ customer_id: customerId }]]);
  const [{ display_name: orderName }] = await rpc(request, "shop.order", "read", [["display_name"]], [orderId]);

  // a scripted model: read the order, propose a note, then answer with a link to it
  const script = [
    { tool: "read_record", arguments: { model: "shop.order", id: orderId, fields: ["state", "note"] } },
    { tool: "update_records", arguments: { model: "shop.order", ids: [orderId], values: { note: "Rush delivery" } } },
    `Done: [${orderName}](/web/shop-orders/${orderId}) is now marked **Rush delivery**.`,
  ];
  const [providerId] = await rpc(request, "ai.provider", "create", [[{ name: "Ora script", kind: "fake", fake_script: script }]]);
  const [llmId] = await rpc(request, "ai.llm", "create", [
    [{ name: "Ora scripted", model_id: "ora-1", kind: "fake", provider_id: providerId }],
  ]);
  const settings = await rpc(request, "sys.settings", "create", [[{ ai_llm_agent: llmId }]]);
  await rpc(request, "sys.settings", "execute", [], settings);

  // the order is open; Ora sees it (from 1240 px the panel is a column beside the stage)
  await page.setViewportSize({ width: 1240, height: 860 });
  await page.goto(`/web/shop-orders/${orderId}`);
  await expect(page.locator(".md-form-title")).toHaveText(orderName);
  await page.getByRole("button", { name: "Ask Ora" }).click();
  const panel = page.getByRole("complementary", { name: "Ora" });
  await expect(panel).toBeVisible();
  await expect(panel.getByText(`Sees: Orders · ${orderName}`)).toBeVisible();

  await panel.getByRole("textbox", { name: "Message Ora" }).fill("This one is urgent, can you mark it?");
  await panel.getByRole("textbox", { name: "Message Ora" }).press("Enter");
  await expect(panel.getByRole("log").getByText("This one is urgent, can you mark it?")).toBeVisible();

  // the proposed change waits for approval
  const card = panel.getByRole("region", { name: "Proposed change" });
  await expect(card).toContainText("Notes: (empty) → Rush delivery");
  // the field the card talks about stays in view beside the panel
  await page.getByRole("tab", { name: "Notes" }).click();
  const notes = page.getByRole("tabpanel").locator("textarea");
  const [field, room] = [await notes.boundingBox(), await panel.boundingBox()];
  expect(field && room).toBeTruthy();
  if (field && room) expect(field.x + field.width).toBeLessThanOrEqual(room.x);
  await card.getByRole("button", { name: "Approve" }).click();
  await expect(card).toContainText("Done");

  // the answer links the order, and the open form shows the new note without a reload
  const link = panel.getByRole("link", { name: orderName });
  await expect(link).toBeVisible();
  await expect(panel.locator("strong", { hasText: "Rush delivery" })).toBeVisible();
  await expect(page.getByRole("tabpanel").locator("textarea")).toHaveValue("Rush delivery");

  // the chat is in the history; the panel stays open on other screens
  await panel.getByRole("button", { name: "Chat history" }).click();
  await expect(panel.getByRole("button", { name: /This one is urgent/ })).toBeVisible();
  await page.goto("/web/shop-orders");
  await expect(page.getByRole("complementary", { name: "Ora" })).toBeVisible();
  await expect(page.getByRole("complementary", { name: "Ora" }).getByText("Sees: Orders")).toBeVisible();
  // Ctrl+J closes it
  await panel.getByRole("button", { name: "Chat history" }).click();
  await panel.getByRole("button", { name: /This one is urgent/ }).click();
  await expect(panel.getByRole("log").getByText("This one is urgent, can you mark it?")).toBeVisible();
  await page.keyboard.press("Control+j");
  await expect(page.getByRole("complementary", { name: "Ora" })).toHaveCount(0);

  // its chat is deleted meanwhile: the panel opens with a new one, without an error
  const chats = await rpc(request, "ai.chat", "search", [[["name", "like", "This one is urgent"]]]);
  await rpc(request, "ai.chat", "unlink", [], chats);
  const answered = page.waitForResponse((response) => response.url().endsWith("/rpc/ai.chat/load_chat"));
  await page.keyboard.press("Control+j");
  expect((await answered).status()).toBe(200);
  await expect(panel.getByRole("textbox", { name: "Message Ora" })).toBeVisible();
  await expect(panel.getByRole("log").getByText("This one is urgent, can you mark it?")).toHaveCount(0);
  await expect(panel.getByRole("alert")).toHaveCount(0);
  await page.keyboard.press("Control+j");
  await rpc(request, "shop.order", "unlink", [], [orderId]); // other tests count the orders
});

test("Ora's proposed image shows as a picture, and the form shows it once approved", async ({ page }) => {
  await login(page);
  const request = page.request;
  const [contactId] = await rpc(request, "contact.contact", "create", [[{ name: "Pictured Person" }]]);
  // a real 24x24 PNG (Ora refuses made-up placeholder pixels)
  const png =
    "iVBORw0KGgoAAAANSUhEUgAAABgAAAAYCAIAAABvFaqvAAAAH0lEQVR4nGO4Y2NDFcQwatCoQaMGjRo0atCoQQNvEADETf0fnHzjMQAAAABJRU5ErkJggg==";
  const script = [
    { tool: "update_records", arguments: { model: "contact.contact", ids: [contactId], values: { image: png } } },
    "The picture is set.",
  ];
  const [providerId] = await rpc(request, "ai.provider", "create", [[{ name: "Ora image script", kind: "fake", fake_script: script }]]);
  const [llmId] = await rpc(request, "ai.llm", "create", [
    [{ name: "Ora image scripted", model_id: "ora-img", kind: "fake", provider_id: providerId }],
  ]);
  const settings = await rpc(request, "sys.settings", "create", [[{ ai_llm_agent: llmId }]]);
  await rpc(request, "sys.settings", "execute", [], settings);

  await page.goto(`/web/contacts/${contactId}`);
  await expect(page.locator(".md-form-title")).toHaveText("Pictured Person");
  await page.getByRole("button", { name: "Ask Ora" }).click();
  const panel = page.getByRole("complementary", { name: "Ora" });
  await panel.getByRole("textbox", { name: "Message Ora" }).fill("Add a picture for this contact");
  await panel.getByRole("textbox", { name: "Message Ora" }).press("Enter");

  // the card describes the file and shows it, never its base64 text
  const card = panel.getByRole("region", { name: "Proposed change" });
  await expect(card).toContainText("Image: (empty) → PNG image, 24x24 px");
  await expect(card).not.toContainText(png.slice(0, 20));
  const preview = card.getByRole("img", { name: "Image" });
  await expect(preview).toHaveAttribute("src", `data:image/png;base64,${png}`);
  await card.getByRole("button", { name: "Approve" }).click();
  await expect(card).toContainText("Done");

  // the open form shows the new picture without a reload: its address carries the record's
  // version, so the empty answer fetched before is not reused
  const formImage = page.locator(".md-form .md-image-field img");
  await expect(formImage).toHaveAttribute("src", new RegExp(`^/web/content/contact\\.contact/${contactId}/image\\?v=`));
  await expect.poll(() => formImage.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(24);
  await rpc(request, "contact.contact", "unlink", [], [contactId]);
});
