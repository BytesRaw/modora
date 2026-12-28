// SPDX-License-Identifier: Apache-2.0
/** PLAN P17: two people talk in Discuss, live: rooms, mentions, answers, reactions, files,
 * records, who is typing and online, and being removed from a room. */
import { type Browser, expect, type Page, test } from "@playwright/test";
import { rpc } from "./rpc";

test.use({ actionTimeout: 8_000 });

async function signedIn(browser: Browser, user: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill(user);
  await page.getByLabel("Password").fill(user);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-app-tile").first()).toBeVisible();
  return page;
}

/** What the demo data left unread is read. */
async function readAll(page: Page) {
  for (const room of await rpc(page.request, "discuss.room", "overview")) {
    if (room.last) await rpc(page.request, "discuss.room", "mark_read", [room.last.id], [room.id]);
  }
  await rpc(page.request, "mail.inbox", "mark_all_read"); // what other tests left
}

const composer = (page: Page) => page.getByRole("textbox", { name: /^Message / });
const messages = (page: Page) => page.getByRole("log", { name: "Messages" });
const said = (page: Page, text: string) => messages(page).locator(".md-talk-message", { hasText: text });

async function say(page: Page, text: string) {
  await composer(page).fill(text);
  await composer(page).press("Enter");
  await expect(said(page, text.replaceAll("**", ""))).toHaveCount(1);
  await expect(page.locator(".md-talk-pending")).toHaveCount(0);
}

async function newRoom(page: Page, name: string, invited: string) {
  await page.goto("/web/discuss");
  await page.getByRole("button", { name: "New room or browse" }).click();
  await page.getByRole("menuitem", { name: "New room" }).click();
  const form = page.getByRole("form", { name: "New room" });
  await form.getByLabel("Name").fill(name);
  await form.getByRole("radio", { name: "By invitation" }).click();
  await form.getByRole("combobox", { name: "People" }).fill(invited.slice(0, 4));
  await page.getByRole("option", { name: invited }).click();
  await form.getByRole("button", { name: "Create" }).click();
  await expect(page.getByText(`This is the beginning of #${name}`)).toBeVisible();
}

test("two people talk in a room", async ({ browser }) => {
  test.slow();
  const admin = await signedIn(browser, "admin");
  const demo = await signedIn(browser, "demo");
  await readAll(admin);
  await readAll(demo);
  const name = `Trip ${Date.now().toString(36)}`;
  await newRoom(admin, name, "Demo User");

  // the room is there for the other at once, and the message counts and shows as a banner
  await demo.goto("/web/contacts");
  await expect(demo.getByRole("button", { name: /^Chat/ })).toBeVisible();
  await say(admin, "The train leaves at **nine**");
  await expect(said(admin, "The train").locator("strong", { hasText: "nine" })).toBeVisible();
  const banner = demo.getByRole("article", { name: `Administrator · ${name}` });
  await expect(banner).toContainText("The train leaves at nine");
  await expect(demo.getByRole("button", { name: "Chat, 1 unread" })).toBeVisible();
  await expect(demo).toHaveTitle(/^\(1\) /);
  await banner.getByRole("button", { name: "Open" }).click();
  await expect(demo).toHaveURL(/\/web\/discuss\/\d+\?message=\d+$/);
  await expect(said(demo, "The train")).toBeVisible();
  await expect(demo).not.toHaveTitle(/^\(\d+\)/); // read

  // typing, answering, reacting
  await composer(demo).pressSequentially("Which ");
  await expect(admin.getByText("Demo is typing…")).toBeVisible();
  await composer(demo).fill("");
  await said(demo, "The train").hover();
  await demo.getByRole("button", { name: "Answer" }).click();
  await expect(demo.getByText("Answering Administrator")).toBeVisible();
  await say(demo, "Which platform?");
  await expect(said(admin, "Which platform?").locator(".md-talk-reply")).toContainText("The train leaves at");
  await said(admin, "Which platform?").hover();
  await admin.getByRole("button", { name: "React with 👍" }).click();
  await expect(demo.getByRole("button", { name: "👍 1: Administrator" })).toBeVisible();

  // Up edits the last message; both see it
  await composer(demo).press("ArrowUp");
  await expect(composer(demo)).toHaveValue("Which platform?");
  await composer(demo).fill("Which platform is it?");
  await composer(demo).press("Enter");
  await expect(said(admin, "Which platform is it?")).toContainText("edited");

  // a file and a record: shown to the reader
  await demo.getByLabel("Files to send").setInputFiles({ name: "ticket.txt", mimeType: "text/plain", buffer: Buffer.from("seat 12") });
  await expect(demo.getByRole("button", { name: "Leave out ticket.txt" })).toBeVisible();
  const [contact]: { id: number }[] = await rpc(admin.request, "contact.contact", "search_read", [[["name", "ilike", "Alice"]], ["name"]]);
  await composer(demo).fill(`For ${new URL(demo.url()).origin}/web/contacts/${contact.id}`);
  await expect(demo.getByRole("button", { name: "Send", exact: true })).toBeEnabled();
  await composer(demo).press("Enter");
  await expect(messages(admin).getByRole("link", { name: /ticket\.txt/ })).toBeVisible();
  await messages(admin).getByRole("link", { name: /Alice/ }).click();
  await expect(admin).toHaveURL(new RegExp(`/web/contacts/${contact.id}$`));

  // a mention: in the inbox, and it opens at the message
  await composer(demo).pressSequentially("@Adm");
  await demo.getByRole("option", { name: "Administrator" }).click();
  await composer(demo).pressSequentially("are you coming?");
  await composer(demo).press("Enter");
  await expect(said(demo, "are you coming?").locator(".md-mention-name")).toHaveText("@Administrator");
  await admin.getByRole("article", { name: `Demo User mentioned you in ${name}` }).getByRole("button", { name: "Open" }).click();
  await expect(said(admin, "are you coming?")).toBeVisible();
  // settled by reading (other items may come meanwhile: a meeting of another test is about to begin)
  const mention = [["summary", "=", `Demo User mentioned you in ${name}`]];
  await expect.poll(async () => (await rpc(admin.request, "mail.inbox", "search_read", [mention, ["is_read"]])).map((item: { is_read: boolean }) => item.is_read)).toEqual([true]);

  // deleted for both
  await said(demo, "are you coming?").hover();
  await demo.getByRole("button", { name: "More", exact: true }).click();
  await demo.getByRole("menuitem", { name: "Delete" }).click();
  await demo.getByRole("alertdialog").getByRole("button", { name: "Delete" }).click();
  await expect(messages(admin).getByText("Message deleted")).toBeVisible();

  // someone removed is out at once
  await admin.getByRole("button", { name: "About this conversation" }).click();
  await admin.getByRole("button", { name: "Change Demo User" }).click();
  await admin.getByRole("menuitem", { name: "Remove" }).click();
  await admin.getByRole("alertdialog").getByRole("button", { name: "Remove" }).click();
  await expect(demo.getByText("You are not in this room")).toBeVisible();
  await expect(demo.getByRole("navigation", { name: "Rooms and chats" }).getByText(name)).toHaveCount(0);
  await admin.context().close();
  await demo.context().close();
});

test("a direct chat about a record, in the panel beside it", async ({ browser }) => {
  const admin = await signedIn(browser, "admin");
  const demo = await signedIn(browser, "demo");
  const mark = `Chat ${Date.now().toString(36)}`;
  const [id]: number[] = await rpc(admin.request, "contact.contact", "create", [[{ name: mark }]]);
  try {
    await admin.goto(`/web/contacts/${id}`);
    await admin.getByRole("button", { name: "Discuss", exact: true }).click();
    const panel = admin.getByRole("complementary", { name: "Chat" });
    await panel.getByRole("searchbox", { name: "Search rooms, people and messages" }).fill("Demo");
    await panel.getByRole("region", { name: "People" }).getByRole("button", { name: /Demo User/ }).click();
    await expect(panel.getByText("Online")).toBeVisible(); // the other has the client open
    await expect(panel.getByRole("button", { name: `Leave out ${mark}` })).toBeVisible();
    await say(admin, `Shall we call ${mark}?`);
    await expect(messages(admin).getByRole("link", { name: new RegExp(mark) })).toBeVisible();

    // the record tells what was said about it
    await demo.goto(`/web/contacts/${id}`);
    await demo.getByRole("button", { name: "Discuss", exact: true }).click();
    const about = demo.getByRole("region", { name: "Said about this record" });
    await about.getByRole("button", { name: /Shall we call/ }).click();
    await say(demo, "Yes, today");
    await expect(said(admin, "Yes, today")).toBeVisible();

    // found again by its words, and Ora's place is taken in turn
    await demo.goto("/web/discuss");
    await expect(demo.getByText("Pick a conversation")).toBeVisible(); // before, what is typed may be lost
    await demo.getByRole("searchbox", { name: "Search rooms, people and messages" }).fill(`call ${mark.slice(5)}`);
    await demo.getByRole("region", { name: "Messages found" }).getByRole("button").first().click();
    await expect(demo).toHaveURL(/message=\d+$/);
    await expect(said(demo, "Shall we call")).toBeVisible();
  } finally {
    await rpc(admin.request, "contact.contact", "unlink", [], [id]);
    await admin.context().close();
    await demo.context().close();
  }
});

test("a muted room is silent but for mentions, and quiet hours show no banner", async ({ browser }) => {
  const admin = await signedIn(browser, "admin");
  const demo = await signedIn(browser, "demo");
  await readAll(demo);
  const name = `Noise ${Date.now().toString(36)}`;
  await newRoom(admin, name, "Demo User");
  const room = Number(admin.url().match(/discuss\/(\d+)/)?.[1]);
  const [me]: { id: number }[] = (await rpc(admin.request, "discuss.room", "members", [], [room])).members.filter((member: { name: string }) => member.name === "Demo User");
  await demo.goto(`/web/discuss/${room}`);
  await demo.getByRole("button", { name: "About this conversation" }).click();
  await demo.getByRole("switch", { name: "Mute" }).click();
  await expect(demo.getByRole("switch", { name: "Mute" })).toBeChecked();
  await demo.goto("/web/contacts");
  await expect(demo.getByRole("button", { name: "Chat", exact: true })).toBeVisible();
  await rpc(admin.request, "discuss.room", "post", ["Just talking"], [room]);
  await rpc(admin.request, "discuss.room", "post", ["@Demo User please look", null, null, [me.id]], [room]);
  await expect(demo.getByRole("article", { name: `Administrator mentioned you in ${name}` })).toBeVisible();
  await expect(demo.getByRole("button", { name: "Chat, 1 unread" })).toBeVisible(); // the mention alone
  await expect(demo.getByRole("article", { name: `Administrator · ${name}` })).toHaveCount(0);

  // all day quiet (to 0.01 h): counted, but no banner
  await rpc(demo.request, "auth.user", "update_preferences", [{ quiet_from: 0.01, quiet_to: 0 }]);
  try {
    await demo.goto("/web/contacts");
    await expect(demo.getByRole("button", { name: "Chat, 1 unread" })).toBeVisible();
    await rpc(admin.request, "discuss.room", "post", ["@Demo User once more", null, null, [me.id]], [room]);
    await expect(demo.getByRole("button", { name: "Chat, 2 unread" })).toBeVisible();
    await expect(demo.getByRole("region", { name: "Notifications" }).getByRole("article")).toHaveCount(0);
  } finally {
    await rpc(demo.request, "auth.user", "update_preferences", [{ quiet_from: 0, quiet_to: 0 }]);
    await readAll(demo);
  }
  await admin.context().close();
  await demo.context().close();
});

test("what is typed right after a mention or an emoji stays in order", async ({ browser }) => {
  const admin = await signedIn(browser, "admin");
  await newRoom(admin, `Order ${Date.now().toString(36)}`, "Demo User");
  // a page that draws late: nothing about the caret may wait for the next frame
  await admin.evaluate(() => {
    window.requestAnimationFrame = (draw) => window.setTimeout(() => draw(performance.now()), 400);
  });
  await composer(admin).pressSequentially("see you @De");
  await admin.getByRole("option", { name: "Demo User" }).click();
  await admin.keyboard.type("at nine", { delay: 80 });
  await expect(composer(admin)).toHaveValue("see you @Demo User at nine");
  // in the middle of a text too
  await composer(admin).press("Home");
  await admin.keyboard.type("@De");
  await admin.getByRole("option", { name: "Demo User" }).click();
  await admin.keyboard.type("and I ", { delay: 80 });
  await expect(composer(admin)).toHaveValue("@Demo User and I see you @Demo User at nine");
  // an emoji goes where the caret was, and writing goes on after it
  await admin.getByRole("button", { name: "Emoji", exact: true }).click();
  await admin.getByRole("textbox", { name: "Find an emoji" }).fill("thumbs up");
  await admin.getByRole("textbox", { name: "Find an emoji" }).press("Enter");
  await expect(composer(admin)).toBeFocused();
  await admin.keyboard.type(" we ", { delay: 80 });
  await expect(composer(admin)).toHaveValue(/^@Demo User and I \S+ we see you @Demo User at nine$/);
  await composer(admin).fill("");
  await admin.context().close();
});

test("Ora answers in a room and sums up what one missed", async ({ browser }) => {
  const admin = await signedIn(browser, "admin");
  const request = admin.request;
  const script = ["We meet on **Friday**.", { text: "You missed the plan for Friday.", when: "Summarise" }];
  const [provider] = await rpc(request, "ai.provider", "create", [[{ name: "Room script", kind: "fake", fake_script: script }]]);
  const [llm] = await rpc(request, "ai.llm", "create", [[{ name: "Room model", model_id: "room-1", kind: "fake", provider_id: provider }]]);
  await rpc(request, "sys.settings", "execute", [], await rpc(request, "sys.settings", "create", [[{ ai_llm_agent: llm }]]));
  const demo = await signedIn(browser, "demo");
  const name = `Plans ${Date.now().toString(36)}`;
  await newRoom(admin, name, "Demo User");
  await say(admin, "Friday it is");
  await composer(admin).pressSequentially("@Or");
  await admin.getByRole("option", { name: "Ora" }).click();
  await composer(admin).pressSequentially("when do we meet?");
  await composer(admin).press("Enter");
  await expect(said(admin, "We meet on Friday.")).toBeVisible();
  await expect(said(admin, "We meet on Friday.").locator(".md-talk-reply")).toContainText("when do we meet?");

  // much was said while the other was away: Ora sums it up in their own chat
  const room = Number(admin.url().match(/discuss\/(\d+)/)?.[1]);
  for (let i = 0; i < 9; i++) await rpc(request, "discuss.room", "post", [`Point ${i}`], [room]);
  await demo.goto(`/web/discuss/${room}`);
  await demo.getByRole("button", { name: "Summarise" }).click();
  const ora = demo.getByRole("complementary", { name: "Ora" });
  await expect(ora.getByText("You missed the plan for Friday.")).toBeVisible();
  await admin.context().close();
  await demo.context().close();
});

test("a phone shows the rooms or a conversation", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await page.goto("/web");
  await page.getByLabel("Login").fill("demo");
  await page.getByLabel("Password").fill("demo");
  await page.getByRole("button", { name: "Log in" }).click();
  await page.getByRole("link", { name: "Discuss" }).click();
  await page.getByRole("navigation", { name: "Rooms and chats" }).getByRole("button", { name: /Offers/ }).click();
  await expect(messages(page).getByText("Alice asked for the offer")).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Rooms and chats" })).toHaveCount(0);
  await page.getByRole("button", { name: "Back to all rooms" }).click();
  await expect(page.getByRole("navigation", { name: "Rooms and chats" })).toBeVisible();
});
