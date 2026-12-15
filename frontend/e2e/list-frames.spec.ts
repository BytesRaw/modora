// SPDX-License-Identifier: Apache-2.0
/**
 * PLAN P16.6: scrolling a list of 10,000 rows drops no more frames with the glass look than
 * with the old one. Both are measured in this run, in turn, on the same page: the old look is
 * the client's stylesheet as built at P16.5 (`fixtures/look-p16.5.css`), put in place of the
 * current one. Six rounds each; the medians are compared, with the 20% by which the medians of
 * the same build differ between runs on a shared machine (four rounds at 15% failed one run
 * in two with no change to the client).
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { type APIRequestContext, expect, type Page, test } from "@playwright/test";

const ROWS = 10_000;
const PREFIX = "Frame row";
const oldLook = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "fixtures", "look-p16.5.css"), "utf8");

async function rpc(request: APIRequestContext, model: string, method: string, args: unknown[] = [], ids: number[] = []) {
  const info = await (await request.get("/web/session/info")).json();
  const response = await request.post(`/rpc/${model}/${method}`, {
    headers: { "X-CSRF-Token": info.csrf_token },
    data: { ids, args, kwargs: {}, context: {} },
    timeout: 120_000,
  });
  expect(response.ok(), await response.text()).toBeTruthy();
  return response.json();
}

/** Scrolls the list down and up again at a steady 60 px a frame (a quick flick, about
 * 3,600 px a second); returns the frames dropped: each frame that took longer than 1.5 frames
 * of 60 Hz counts the frames it skipped. */
async function scrollFrames(page: Page): Promise<number> {
  return page.evaluate(async () => {
    const scroller = document.querySelector<HTMLElement>(".md-list .md-scroll");
    if (!scroller) throw new Error("no list");
    scroller.scrollTop = 0;
    const frame = () => new Promise<number>((resolve) => requestAnimationFrame(resolve));
    for (let i = 0; i < 10; i++) await frame(); // settle
    let dropped = 0;
    let last = await frame();
    for (let i = 1; i <= 300; i++) {
      scroller.scrollTop += i <= 150 ? 60 : -60;
      const now = await frame();
      const took = now - last;
      if (took > 25) dropped += Math.round(took / 16.7) - 1;
      last = now;
    }
    return dropped;
  });
}

const median = (values: number[]) => [...values].sort((a, b) => a - b)[Math.floor(values.length / 2)];

async function useLook(page: Page, look: "glass" | "old") {
  await page.evaluate(
    ({ look, css }) => {
      for (const sheet of Array.from(document.styleSheets)) {
        const owner = sheet.ownerNode as HTMLElement | null;
        if (owner?.id !== "md-old-look") sheet.disabled = look === "old";
      }
      document.getElementById("md-old-look")?.remove();
      if (look === "old") {
        const style = document.createElement("style");
        style.id = "md-old-look";
        style.textContent = css;
        document.head.append(style);
      }
    },
    { look, css: oldLook },
  );
  // the rows are measured again in the new look before the scrolling starts
  await page.locator(".md-list .md-scroll").evaluate((el) => {
    el.scrollTop = 1;
    el.scrollTop = 0;
  });
  await page.waitForTimeout(300);
}

test("10,000 rows scroll with no more dropped frames than the old look", async ({ page }) => {
  test.setTimeout(600_000);
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill("admin");
  await page.getByLabel("Password").fill("admin");
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-navbar")).toBeVisible();

  const request = page.request;
  for (let start = 0; start < ROWS; start += 2_000) {
    const batch = Array.from({ length: 2_000 }, (_, i) => ({
      name: `${PREFIX} ${String(start + i + 1).padStart(5, "0")}`,
      email: `row${start + i + 1}@frames.example`,
      city: ["Lyon", "Oslo", "Lima", "Pune"][i % 4],
    }));
    await rpc(request, "contact.contact", "create", [batch]);
  }
  try {
    await page.goto("/web/contacts?view=list");
    await page.getByLabel("Search", { exact: true }).fill(PREFIX);
    await page.getByLabel("Search", { exact: true }).press("Enter");
    await expect(page.locator(".md-pager")).toContainText(`/ ${ROWS}`);
    // the whole result on one page: the range of the pager is typed
    await page.locator(".md-pager-range").click();
    await page.getByLabel("Records shown").fill(`1-${ROWS}`);
    await page.getByLabel("Records shown").press("Enter");
    await expect(page.locator(".md-pager-range")).toHaveText(`1-${ROWS}`);
    await expect(page.locator("tr.md-record").first()).toContainText(`${PREFIX} 00001`, { timeout: 60_000 });

    // in turn, so a busy machine weighs on both alike; the medians are compared, with the
    // 20% that the same build's medians vary between runs on a shared machine
    const glass: number[] = [];
    const old: number[] = [];
    for (let round = 0; round < 6; round++) {
      await useLook(page, "glass");
      glass.push(await scrollFrames(page));
      await useLook(page, "old");
      old.push(await scrollFrames(page));
    }
    await useLook(page, "glass");
    test.info().annotations.push({ type: "dropped frames", description: JSON.stringify({ glass, old }) });
    console.log(`dropped frames while scrolling ${ROWS} rows: glass ${glass.join(", ")}; old ${old.join(", ")}`);
    expect(median(glass), `dropped frames: glass ${glass}, old ${old}`).toBeLessThanOrEqual(median(old) * 1.2 + 2);
  } finally {
    const ids = await rpc(request, "contact.contact", "search", [[["name", "=like", `${PREFIX} %`]]]);
    if (ids.length) await rpc(request, "contact.contact", "unlink", [], ids);
  }
});
