// SPDX-License-Identifier: Apache-2.0
/** PLAN P23: calls between the people of a room, with the test pictures and sound of the
 * browser: one to one with and without a relay, ten seconds without network, four people, a
 * shared screen, ringing on two devices, and the ways to a call from contacts, meetings and
 * Settings. `MODORA_E2E_CALL_MINUTES` is how long the call of four people lasts. */
import { type Browser, type BrowserContext, expect, type Locator, type Page, test } from "@playwright/test";
import { hasRelay, RELAY, RELAY_SECRET, type Relay, startRelay } from "./relay";
import { rpc } from "./rpc";

test.use({
  launchOptions: { args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--autoplay-policy=no-user-gesture-required"] },
});
test.describe.configure({ timeout: 120_000 });

const MINUTES = Number(process.env.MODORA_E2E_CALL_MINUTES ?? 0.25);

declare global {
  interface Window {
    /** Every connection the page made. */
    connections: RTCPeerConnection[];
    /** The screen the page "shares": a canvas the test draws on. */
    drawn: HTMLCanvasElement;
    shared: MediaStreamTrack;
  }
}

const opened: BrowserContext[] = [];
test.afterEach(async () => {
  // a test that failed in a call leaves it, or the next ones find it going on
  for (const page of opened.flatMap((context) => context.pages())) {
    const leave = page.getByRole("button", { name: "Hang up" });
    if (await leave.isVisible()) await leave.click({ timeout: 2_000 }).catch(() => undefined);
  }
  for (const context of opened.splice(0)) await context.close();
});

async function signedIn(browser: Browser, user: string, password = user): Promise<Page> {
  const context = await browser.newContext({ permissions: ["microphone", "camera"] });
  opened.push(context);
  await context.addInitScript(() => {
    window.connections = [];
    const Real = window.RTCPeerConnection;
    window.RTCPeerConnection = class extends Real {
      constructor(config?: RTCConfiguration) {
        super(config);
        window.connections.push(this);
      }
    };
  });
  const page = await context.newPage();
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto("/web");
  await page.getByLabel("Login").fill(user);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Log in" }).click();
  await expect(page.locator(".md-app-tile").first()).toBeVisible();
  return page;
}

const uidOf = async (page: Page): Promise<number> => (await (await page.request.get("/web/session/info")).json()).uid;

/** The direct chat of `page` with `other`, open. */
async function chatWith(page: Page, other: Page): Promise<number> {
  const room = await rpc(page.request, "discuss.room", "open_direct", [[await uidOf(other)]]);
  await page.goto(`/web/discuss/${room}`);
  await expect(page.getByRole("button", { name: "Call", exact: true })).toBeVisible();
  return room;
}

const callOf = (page: Page) => page.getByRole("region", { name: /^Call: / });
const ringOf = (page: Page) => page.getByRole("alertdialog", { name: /is calling you$/ });
const tiles = (page: Page) => page.getByRole("list", { name: "People in the call" }).getByRole("listitem");
const hangUp = (page: Page) => page.getByRole("button", { name: "Hang up" }).click();
const enlarge = async (page: Page) => {
  const large = page.getByRole("button", { name: "Show the call large" });
  if (await large.isVisible()) await large.click();
};

/** Pictures move in it. */
async function moves(video: Locator) {
  const at = () => video.evaluate((element: HTMLVideoElement) => (element.videoWidth ? element.getVideoPlaybackQuality().totalVideoFrames : 0));
  await expect.poll(at, { timeout: 20_000 }).toBeGreaterThan(0);
  const before = await at();
  await expect.poll(at, { timeout: 10_000 }).toBeGreaterThan(before);
}

/** The connections that are up, and the kinds of ways they go (`host`, `relay` …). */
const ways = (page: Page) =>
  page.evaluate(async () => {
    const found: string[] = [];
    for (const connection of window.connections) {
      if (connection.connectionState !== "connected") continue;
      const stats = await connection.getStats();
      stats.forEach((entry) => {
        if (entry.type !== "transport" || !entry.selectedCandidatePairId) return;
        const pair = stats.get(entry.selectedCandidatePairId);
        found.push(stats.get(pair.localCandidateId).candidateType, stats.get(pair.remoteCandidateId).candidateType);
      });
    }
    return found;
  });

/** Packets of sound that came in and are lost, over the connections that are up. */
const soundOf = (page: Page) =>
  page.evaluate(async () => {
    const total = { got: 0, lost: 0, hidden: 0, all: 0 };
    for (const connection of window.connections) {
      if (connection.connectionState !== "connected") continue;
      (await connection.getStats()).forEach((entry) => {
        if (entry.type !== "inbound-rtp" || entry.kind !== "audio") return;
        total.got += entry.packetsReceived;
        total.lost += entry.packetsLost;
        total.hidden += entry.concealedSamples ?? 0;
        total.all += entry.totalSamplesReceived ?? 0;
      });
    }
    return total;
  });

async function setRelay(admin: Page, values: Record<string, unknown>) {
  const id = await rpc(admin.request, "sys.settings", "create", [
    { discuss_relay_servers: false, discuss_relay_secret: false, discuss_relay_user: false, discuss_relay_only: false, ...values },
  ]);
  await rpc(admin.request, "sys.settings", "execute", [], Array.isArray(id) ? id : [id]);
}

test("two people call, see and hear each other, and go on working", async ({ browser }) => {
  const [admin, demo] = [await signedIn(browser, "admin"), await signedIn(browser, "demo")];
  await demo.goto("/web/contacts");
  await chatWith(admin, demo);
  await admin.getByRole("button", { name: "Call", exact: true }).click();
  await expect(callOf(admin)).toContainText("Ringing…");
  await expect(ringOf(demo)).toContainText("Administrator");
  await ringOf(demo).getByRole("button", { name: "Answer", exact: true }).click();
  await expect(ringOf(demo)).toHaveCount(0);
  await expect(callOf(admin)).toContainText(/0:\d\d/);
  await expect(callOf(demo)).toContainText(/0:\d\d/);
  await enlarge(admin);
  await enlarge(demo);
  expect(await ways(admin)).not.toContain("relay");

  // the test sound beeps once a second: each hears the other
  await expect(admin.locator(".md-call-tile[data-speaking]", { hasText: "Demo User" })).toBeVisible({ timeout: 15_000 });
  await expect(demo.locator(".md-call-tile[data-speaking]", { hasText: "Administrator" })).toBeVisible({ timeout: 15_000 });

  // the camera goes on and off, the microphone too, and the other is told
  await demo.getByRole("button", { name: "Turn the camera on" }).click();
  await moves(admin.getByLabel("Picture of Demo User"));
  await demo.getByRole("button", { name: "Turn the camera off" }).click();
  await expect(admin.getByLabel("Picture of Demo User")).toHaveCount(0);
  await demo.getByRole("button", { name: "Turn the microphone off" }).click();
  await expect(admin.locator(".md-call-tile", { hasText: "Demo User" }).getByLabel("Microphone off", { exact: true })).toBeVisible();
  await demo.getByRole("button", { name: "Turn the microphone on" }).click();
  await expect(admin.getByLabel("Microphone off", { exact: true })).toHaveCount(0);

  // other screens, with the call in its small window: the same connection goes on
  await admin.getByRole("button", { name: /Go on working/ }).click();
  await admin.getByRole("link", { name: "Apps" }).click();
  await admin.locator(".md-app-tile", { hasText: "Contacts" }).click();
  await expect(admin).toHaveURL(/\/web\/contacts/);
  await expect(callOf(admin)).toContainText(/0:\d\d/);
  const before = await soundOf(admin);
  await expect.poll(async () => (await soundOf(admin)).got).toBeGreaterThan(before.got + 50);
  expect(await admin.evaluate(() => window.connections.length)).toBe(1);

  await hangUp(admin);
  await expect(callOf(demo)).toHaveCount(0);
  await expect(demo.getByRole("log", { name: "Messages" }).locator(".md-call-line").last()).toContainText(/Call, \d+ seconds?/);
  expect(await demo.evaluate(() => window.connections.every((one) => one.connectionState === "closed"))).toBe(true);
});

test("one's picture shows before a video call, and devices are chosen", async ({ browser }) => {
  const [admin, demo] = [await signedIn(browser, "admin"), await signedIn(browser, "demo")];
  await chatWith(admin, demo);
  await admin.getByRole("button", { name: "Video call" }).click();
  const ready = admin.getByRole("dialog", { name: "Call: Demo User" });
  await moves(ready.getByLabel("Your picture"));
  const microphones = ready.getByRole("combobox", { name: "Microphone" });
  const wanted = await microphones.locator("option").nth(1).getAttribute("value");
  await microphones.selectOption(wanted);
  await ready.getByRole("button", { name: "Call", exact: true }).click();
  await ringOf(demo).getByRole("button", { name: "With video" }).click();
  await moves(admin.getByLabel("Picture of Demo User"));
  await moves(demo.getByLabel("Picture of Administrator"));
  await admin.getByRole("button", { name: "Microphone and camera" }).click();
  await expect(admin.getByRole("dialog", { name: "Microphone and camera" }).getByRole("combobox", { name: "Microphone" })).toHaveValue(wanted as string);
  await admin.getByRole("button", { name: "Done" }).click();
  await hangUp(demo);
  await expect(callOf(admin)).toHaveCount(0);
});

test("a call rings on two devices and stops on the second when the first answers", async ({ browser }) => {
  const [admin, first, second] = [await signedIn(browser, "admin"), await signedIn(browser, "demo"), await signedIn(browser, "demo")];
  await chatWith(admin, first);
  await admin.getByRole("button", { name: "Call", exact: true }).click();
  await expect(ringOf(first)).toBeVisible();
  await expect(ringOf(second)).toBeVisible();
  await ringOf(first).getByRole("button", { name: "Answer", exact: true }).click();
  await expect(ringOf(second)).toHaveCount(0);
  await expect(callOf(admin)).toContainText(/0:\d\d/);

  // the second device can take it over
  await second.goto(first.url());
  await expect(second.getByText("You are in this call on another device")).toBeVisible();
  await second.getByRole("button", { name: "Go on here" }).click();
  await second.getByRole("dialog").getByRole("button", { name: "Join", exact: true }).click();
  await expect(callOf(first)).toHaveCount(0);
  await expect(first.getByText("The call goes on on your other device.")).toBeVisible();
  await expect(callOf(second)).toContainText(/0:\d\d/);
  await expect.poll(() => ways(admin)).toHaveLength(2);
  await hangUp(admin);
});

test("a call that is declined or missed says so", async ({ browser }) => {
  const [admin, demo] = [await signedIn(browser, "admin"), await signedIn(browser, "demo")];
  await rpc(demo.request, "mail.inbox", "mark_all_read");
  await chatWith(admin, demo);
  await admin.getByRole("button", { name: "Call", exact: true }).click();
  await ringOf(demo).getByRole("button", { name: "Decline" }).click();
  await expect(admin.getByText("The call was declined.")).toBeVisible();
  await expect(callOf(admin)).toHaveCount(0);

  await admin.getByRole("button", { name: "Call", exact: true }).click();
  await expect(ringOf(demo)).toBeVisible();
  await hangUp(admin);
  await expect(ringOf(demo)).toHaveCount(0);
  await expect(admin.locator(".md-call-line").last()).toContainText("Missed call");
  const items = (await rpc(demo.request, "mail.inbox", "load", [30, true])).items;
  expect(items.map((item: { summary: string }) => item.summary)).toContain("Missed call from Administrator");
});

test.describe("with a relay", () => {
  let relay: Relay;
  test.skip(!hasRelay(), "coturn is not installed");
  test.beforeAll(async () => {
    relay = await startRelay();
  });
  test.afterAll(() => relay?.stop());

  test("a call goes through the relay only, and survives ten seconds without network", async ({ browser }) => {
    const [admin, demo] = [await signedIn(browser, "admin"), await signedIn(browser, "demo")];
    await setRelay(admin, { discuss_relay_servers: RELAY, discuss_relay_secret: RELAY_SECRET, discuss_relay_only: true });
    try {
      await chatWith(admin, demo);
      await admin.getByRole("button", { name: "Call", exact: true }).click();
      await ringOf(demo).getByRole("button", { name: "Answer", exact: true }).click();
      await expect(callOf(admin)).toContainText(/0:\d\d/);
      await expect.poll(() => ways(admin), { timeout: 15_000 }).toEqual(["relay", "relay"]);
      await expect.poll(async () => (await soundOf(demo)).got).toBeGreaterThan(50);

      relay.pause();
      await demo.context().setOffline(true);
      await enlarge(admin);
      await admin.waitForTimeout(10_000);
      await expect(admin.getByText("Reconnecting…").or(admin.getByText("Weak connection"))).toBeVisible();
      const quiet = await soundOf(admin);
      await admin.waitForTimeout(500);
      expect((await soundOf(admin)).got - quiet.got).toBeLessThanOrEqual(0);
      relay.resume();
      await demo.context().setOffline(false);
      await expect.poll(() => ways(admin), { timeout: 25_000 }).toEqual(["relay", "relay"]);
      const back = await soundOf(admin);
      await expect.poll(async () => (await soundOf(admin)).got, { timeout: 25_000 }).toBeGreaterThan(back.got + 50);
      await expect(admin.getByText("Reconnecting…")).toHaveCount(0);
      await expect(callOf(demo)).toContainText(/0:\d\d/, { timeout: 20_000 });
      await hangUp(admin);
      await expect(callOf(demo)).toHaveCount(0);
    } finally {
      relay.resume();
      await setRelay(admin, {});
    }
  });

  test("Settings find a relay that is missing, wrong or away", async ({ browser }) => {
    const admin = await signedIn(browser, "admin");
    const check = async () => {
      await admin.goto("/web/settings");
      await admin.getByRole("button", { name: "Check the saved settings" }).click();
      return admin.getByRole("status", { name: "Will calls connect?" });
    };
    try {
      await setRelay(admin, {});
      await expect(await check()).toContainText("No relay is set");
      await setRelay(admin, { discuss_relay_servers: RELAY, discuss_relay_secret: "another" });
      await expect(await check()).toContainText("refuses the name or password", { timeout: 15_000 });
      await setRelay(admin, { discuss_relay_servers: "turn:127.0.0.1:34781?transport=udp", discuss_relay_secret: RELAY_SECRET });
      await expect(await check()).toContainText("cannot be reached", { timeout: 15_000 });
      await setRelay(admin, { discuss_relay_servers: RELAY, discuss_relay_secret: RELAY_SECRET });
      await expect(await check()).toContainText("works", { timeout: 15_000 });
    } finally {
      await setRelay(admin, {});
    }
  });
});

test("four people talk in a room, a fifth hears that it is full, and one leaving disturbs nobody", async ({ browser }) => {
  test.setTimeout(180_000 + MINUTES * 60_000);
  const admin = await signedIn(browser, "admin");
  const stamp = Date.now().toString(36);
  const names = ["Ana", "Ben", "Cleo"];
  const groups = await rpc(admin.request, "auth.user", "search_read", [[["login", "=", "demo"]], ["group_ids"]]);
  const users: number[] = await rpc(admin.request, "auth.user", "create", [
    names.map((name) => ({ name: `${name} ${stamp}`, login: `${name}-${stamp}`.toLowerCase(), password: `${name}-${stamp}-pass`, group_ids: [["set", 0, groups[0].group_ids]] })),
  ]);
  const demo = await signedIn(browser, "demo");
  const room = await rpc(admin.request, "discuss.room", "create_room", [`Team ${stamp}`, "private"], [], { user_ids: [...users, await uidOf(demo)] });
  const pages = [admin];
  for (const name of names) pages.push(await signedIn(browser, `${name}-${stamp}`.toLowerCase(), `${name}-${stamp}-pass`));
  for (const [i, page] of pages.entries()) {
    await page.goto(`/web/discuss/${room}`);
    if (!i) {
      await page.getByRole("button", { name: "Video call" }).click();
      await page.getByRole("dialog").getByRole("button", { name: "Call", exact: true }).click();
      await expect(callOf(page)).toContainText("Waiting for the others");
    } else {
      await page.getByRole("button", { name: "Join", exact: true }).click();
      await page.getByRole("dialog").getByRole("button", { name: "Join", exact: true }).click();
    }
    await expect(tiles(page)).toHaveCount(i + 1);
  }
  for (const page of pages) {
    await expect(tiles(page)).toHaveCount(4);
    await expect.poll(async () => (await ways(page)).length, { timeout: 30_000 }).toBe(6);
  }
  await moves(admin.getByLabel(`Picture of Cleo ${stamp}`));
  await demo.goto(`/web/discuss/${room}`);
  await expect(demo.getByText("The call is full: 4 people are in it")).toBeVisible();
  const refused = await rpc(demo.request, "discuss.room", "join_call", ["0123456789abcdef-e2e"], [room]).catch(String);
  expect(refused).toContain("This call is full");

  // it goes on: nobody falls out, and sound keeps coming to each from the three others
  const until = Date.now() + MINUTES * 60_000;
  let last = await Promise.all(pages.map(soundOf));
  const begun = last;
  while (Date.now() < until) {
    await admin.waitForTimeout(Math.min(10_000, Math.max(1_000, until - Date.now())));
    const now = await Promise.all(pages.map(soundOf));
    for (const [i, sound] of now.entries()) expect(sound.got, `sound reaches person ${i}`).toBeGreaterThan(last[i].got);
    last = now;
  }
  for (const [i, page] of pages.entries()) {
    expect(await page.evaluate(() => window.connections.length), "no connection was made again").toBe(3);
    const lost = last[i].lost - begun[i].lost;
    expect(lost / Math.max(1, lost + last[i].got - begun[i].got)).toBeLessThan(0.02);
  }

  await hangUp(pages[3]);
  for (const page of pages.slice(0, 3)) {
    await expect(tiles(page)).toHaveCount(3);
    expect(await page.evaluate(() => window.connections.filter((one) => one.connectionState === "connected").length)).toBe(2);
    expect(await page.evaluate(() => window.connections.length)).toBe(3);
  }
  const after = await soundOf(admin);
  await expect.poll(async () => (await soundOf(admin)).got).toBeGreaterThan(after.got + 50);
  // the one who left comes back late, and the fifth finds a place
  await expect(demo.getByRole("button", { name: "Join", exact: true })).toBeVisible();
  for (const page of pages.slice(0, 3)) await hangUp(page);
  await expect(demo.locator(".md-call-line").last()).toContainText(/Call, /);
});

test("a shared screen is sharp enough for small text, and the browser's own control ends it", async ({ browser }) => {
  const [admin, demo] = [await signedIn(browser, "admin"), await signedIn(browser, "demo")];
  // the screen: rows of small text, one letter apart from those it could be taken for
  const words = ["invoice 48217 is due", "invoice 48271 is due", "order S-00318 ready", "order S-00378 ready", "total 1,964.50 EUR", "total 1,984.50 EUR", "call Ms Hill at 9:15", "call Ms Hall at 9:15"];
  const shown = [0, 3, 5, 6].map((i) => words[i]);
  await admin.evaluate((lines) => {
    const canvas = document.createElement("canvas");
    [canvas.width, canvas.height] = [1280, 720];
    const context = canvas.getContext("2d") as CanvasRenderingContext2D;
    let count = 0;
    const draw = () => {
      context.fillStyle = "#ffffff";
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.fillStyle = "#111111";
      context.font = "12px sans-serif";
      lines.forEach((line, i) => context.fillText(line, 40, 100 + 40 * i));
      context.fillText(String((count += 1)), 1200, 700); // screens change
    };
    draw();
    setInterval(draw, 200);
    window.drawn = canvas;
    navigator.mediaDevices.getDisplayMedia = async () => {
      const stream = canvas.captureStream(10);
      window.shared = stream.getVideoTracks()[0];
      return stream;
    };
  }, shown);
  const room = await rpc(admin.request, "discuss.room", "open_direct", [[await uidOf(demo)]]);
  await admin.getByRole("link", { name: /Discuss/ }).first().click(); // without loading the page again
  await admin.evaluate((id) => window.history.pushState(null, "", `/web/discuss/${id}`), room);
  await admin.evaluate(() => window.dispatchEvent(new PopStateEvent("popstate")));
  await admin.getByRole("button", { name: "Call", exact: true }).click();
  await ringOf(demo).getByRole("button", { name: "Answer", exact: true }).click();
  await expect(callOf(admin)).toContainText(/0:\d\d/);
  await enlarge(admin);
  await enlarge(demo);
  await admin.getByRole("button", { name: "Share your screen" }).click();
  await expect(admin.getByText("The others see your screen")).toBeVisible();
  const screen = demo.getByLabel("Screen of Administrator");
  await moves(screen);
  await expect(demo.getByRole("button", { name: "Administrator is sharing already" })).toBeDisabled();

  // each row that arrived is nearer to what was written than to anything else
  const read = () =>
    screen.evaluate((video: HTMLVideoElement, [all, rows]) => {
      if (video.videoWidth !== 1280) return [`${video.videoWidth} pixels wide`];
      const pixels = (paint: (context: CanvasRenderingContext2D) => void, y: number) => {
        const canvas = document.createElement("canvas");
        [canvas.width, canvas.height] = [1280, 720];
        const context = canvas.getContext("2d", { willReadFrequently: true }) as CanvasRenderingContext2D;
        context.fillStyle = "#ffffff";
        context.fillRect(0, 0, 1280, 720);
        context.fillStyle = "#111111";
        context.font = "12px sans-serif";
        paint(context);
        const { data } = context.getImageData(38, y - 12, 160, 18);
        return Array.from({ length: data.length / 4 }, (_, i) => (data[4 * i] + data[4 * i + 1] + data[4 * i + 2]) / 3);
      };
      return Array.from({ length: rows as number }, (_, i) => {
        const y = 100 + 40 * i;
        const arrived = pixels((context) => context.drawImage(video, 0, 0), y);
        const far = (all as string[]).map((text) => {
          const wanted = pixels((context) => context.fillText(text, 40, y), y);
          return Math.sqrt(wanted.reduce((sum, value, at) => sum + (value - arrived[at]) ** 2, 0) / wanted.length);
        });
        const best = Math.min(...far);
        return best < 30 ? (all as string[])[far.indexOf(best)] : `not readable: ${best.toFixed(0)}`;
      });
    }, [words, shown.length] as const);
  await expect.poll(read, { timeout: 20_000 }).toEqual(shown);

  // the bar of the browser stops it: the track ends, and nobody pressed anything in Modora
  await admin.evaluate(() => {
    window.shared.stop();
    window.shared.dispatchEvent(new Event("ended"));
  });
  await expect(screen).toHaveCount(0);
  await expect(admin.getByText("The others see your screen")).toHaveCount(0);
  await expect(demo.getByRole("button", { name: "Share your screen" })).toBeEnabled();
  await hangUp(admin);
});

test("contacts who are users are called, and a meeting's call opens from its reminder", async ({ browser }) => {
  const [admin, demo] = [await signedIn(browser, "admin"), await signedIn(browser, "demo")];
  const [{ contact_id: contact }] = await rpc(admin.request, "auth.user", "search_read", [[["login", "=", "demo"]], ["contact_id"]]);
  const contactId = Array.isArray(contact) ? contact[0] : contact;
  await admin.goto(`/web/contacts/${contactId}`);
  await admin.getByRole("button", { name: "Call", exact: true }).click();
  await admin.getByRole("dialog", { name: "Call: Demo User" }).getByRole("button", { name: "Call", exact: true }).click();
  await ringOf(demo).getByRole("button", { name: "Decline" }).click();
  await expect(callOf(admin)).toHaveCount(0);

  const name = `Review ${Date.now().toString(36)}`;
  const at = (minutes: number) => new Date(Date.now() + minutes * 60_000).toISOString().slice(0, 19).replace("T", " ");
  await rpc(admin.request, "agenda.event", "create", [{ name, start: at(8), stop: at(38), in_discuss: true, attendee_ids: [["create", 0, { contact_id: contactId }]] }]);
  const [cron] = await rpc(admin.request, "sys.cron", "search_read", [[["method", "=", "_cron_remind"]], ["id"]]);
  await rpc(admin.request, "sys.cron", "run_now", [], [cron.id]);
  for (const page of [admin, demo]) {
    await page.goto("/web");
    await page.getByRole("button", { name: /^Inbox/ }).first().click();
    // the item itself: one that comes while the page is open shows as a banner too
    await page.locator(".md-inbox-item", { hasText: `${name} begins in` }).click({ timeout: 20_000 });
    await page.getByRole("dialog", { name: /^Join the call: / }).getByRole("button", { name: "Join", exact: true }).click();
  }
  await expect(callOf(admin)).toContainText(/0:\d\d/);
  await expect(ringOf(demo)).toHaveCount(0);
  await hangUp(demo);
  await expect(callOf(admin)).toContainText("Waiting for the others"); // a meeting waits for who comes back
  await hangUp(admin);
});
