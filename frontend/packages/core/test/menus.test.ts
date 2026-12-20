// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";
import type { Menu } from "../src/actions";
import { menuPlaces, searchMenus } from "../src/menus";

let next = 0;
const menu = (name: string, action_path: string | null, children: Menu[] = []): Menu => ({
  id: ++next, name, icon: null, action_id: action_path ? next + 100 : null, action_path, children,
});
const MENUS = [
  menu("Contacts", null, [
    menu("Contacts", "contacts"),
    menu("Configuration", null, [menu("Tags", "contact-tags"), menu("Sociétés", "companies")]),
  ]),
  menu("Settings", null, [menu("General settings", "settings"), menu("Technical", null, [menu("Scheduled jobs", "crons"), menu("Job queue", "jobs")])]),
  menu("Empty", null),
];
const found = (text: string) => searchMenus(menuPlaces(MENUS), text).map((place) => [...place.path, place.name].join(" › "));

describe("the menus of the palette", () => {
  it("lists every menu that opens something, an app's own name once", () => {
    expect(found("")).toEqual([
      "Contacts",
      "Contacts › Configuration › Tags",
      "Contacts › Configuration › Sociétés",
      "Settings",
      "Settings › General settings",
      "Settings › Technical › Scheduled jobs",
      "Settings › Technical › Job queue",
    ]);
    expect(menuPlaces(MENUS)[0].ref).toBe("contacts");
  });

  it("finds by any word of the name or the path, accents aside, the best name first", () => {
    expect(found("job")).toEqual(["Settings › Technical › Job queue", "Settings › Technical › Scheduled jobs"]);
    expect(found("settings")).toEqual(["Settings", "Settings › General settings", "Settings › Technical › Scheduled jobs", "Settings › Technical › Job queue"]);
    expect(found("contact tag")).toEqual(["Contacts › Configuration › Tags"]);
    expect(found("societe")).toEqual(["Contacts › Configuration › Sociétés"]);
    expect(found("nothing")).toEqual([]);
  });
});
