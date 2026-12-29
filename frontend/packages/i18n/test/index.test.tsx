// SPDX-License-Identifier: Apache-2.0
import { render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { lineKey, loadLanguage, locale, plural, rememberLanguage, rich, setLanguage, t } from "../src";

afterEach(() => {
  setLanguage("en_US", {});
  localStorage.clear();
  vi.unstubAllGlobals();
});

describe("texts", () => {
  it("are English without translations", () => {
    expect(t("Save")).toBe("Save");
    expect(t("Delete {name}?", { name: "Acme" })).toBe("Delete Acme?");
    expect(plural(1, "1 record", "{count} records")).toBe("1 record");
    expect(plural(1200, "1 record", "{count} records")).toBe("1,200 records");
  });

  it("follow the language, with its plural forms", () => {
    const forms = ["لا سجلات", "سجل واحد", "سجلان", "{count} سجلات", "{count} سجلًا", "{count} سجل"];
    setLanguage("ar_SA", { Save: "حفظ", "1 record": forms }, "rtl");
    expect(t("Save")).toBe("حفظ");
    expect([0, 1, 2, 5, 11, 100].map((n) => plural(n, "1 record", "{count} records"))).toEqual([
      "لا سجلات", "سجل واحد", "سجلان", "5 سجلات", "11 سجلًا", "100 سجل",
    ]);
    expect(document.documentElement.dir).toBe("rtl");
    expect(document.documentElement.lang).toBe("ar-SA");
    setLanguage("fr_FR", { "1 record": ["{count} enregistrement", "{count} enregistrements"] });
    expect([0, 1, 2, 1_000_000].map((n) => plural(n, "1 record", "{count} records").replace(/[\s\u202f]/g, " "))).toEqual([
      "0 enregistrement", "1 enregistrement", "2 enregistrements", "1 000 000 enregistrements",
    ]);
  });

  it("keep Latin names apart from the words around them, from right to left only", () => {
    expect(t("Message {name}", { name: "#General" })).toBe("Message #General");
    setLanguage("ar_SA", { "Message {name}": "رسالة إلى {name}" }, "rtl");
    expect(t("Message {name}", { name: "#General" })).toBe("رسالة إلى \u2068#General\u2069");
    expect(t("Message {name}", { name: "ليلى" })).toBe("رسالة إلى ليلى");
  });

  it("hold elements where the translation wants them", () => {
    setLanguage("ar_SA", { "Open {screen} to change it.": "لتغييره افتح {screen}." }, "rtl");
    const { container } = render(<p>{rich("Open {screen} to change it.", { screen: <b>X</b> })}</p>);
    expect(container.innerHTML).toBe("<p>لتغييره افتح <b>X</b>.</p>");
  });

  it("keep a value that looks like a name in braces", () => {
    expect(t("Delete {name}?", { name: "{name}" })).toBe("Delete {name}?");
  });
});

describe("the language of the page", () => {
  it("turns the arrow keys around from right to left", () => {
    expect(lineKey("ArrowLeft")).toBe("ArrowLeft");
    setLanguage("ar_SA", {}, "rtl");
    expect(["ArrowLeft", "ArrowRight", "ArrowUp"].map(lineKey)).toEqual(["ArrowRight", "ArrowLeft", "ArrowUp"]);
  });

  it("has dates and digits like the server's", () => {
    setLanguage("ar_SA", {}, "rtl");
    expect(new Intl.NumberFormat(locale()).format(1234)).toBe("1,234");
    expect(new Intl.DateTimeFormat(locale(), { year: "numeric" }).format(new Date(2026, 5, 1))).toContain("2026");
  });

  it("asks for another page once when the user has another one", () => {
    expect(rememberLanguage("ar_SA")).toBe(true);
    expect(rememberLanguage("ar_SA")).toBe(false); // there are no translations of it
    expect(rememberLanguage("en_US")).toBe(false);
  });

  it("is loaded before the client, or English", async () => {
    localStorage.setItem("modora.lang", "ar_SA");
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ lang: "ar_SA", direction: "rtl", terms: { Save: "حفظ" } }))));
    await loadLanguage();
    expect(t("Save")).toBe("حفظ");
    setLanguage("en_US", {});
    vi.stubGlobal("fetch", vi.fn(async () => new Response("", { status: 404 })));
    await loadLanguage();
    expect(t("Save")).toBe("Save");
  });
});
