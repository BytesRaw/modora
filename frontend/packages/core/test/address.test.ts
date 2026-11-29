// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";
import type { Menu } from "../src/actions";
import { actionRef, findMenuPath, firstActionMenu, formatSteps, menuRef, parseSteps } from "../src/address";

describe("addresses", () => {
  it("parses and formats the steps of an address", () => {
    const cases: [string, ReturnType<typeof parseSteps>][] = [
      ["", []],
      ["contacts", [{ ref: "contacts", id: null }]],
      ["contacts/42", [{ ref: "contacts", id: 42 }]],
      ["contacts/new", [{ ref: "contacts", id: "new" }]],
      [
        "contacts/42/action-7/3",
        [
          { ref: "contacts", id: 42 },
          { ref: "action-7", id: 3 },
        ],
      ],
      ["contacts/42/contact-tags", [{ ref: "contacts", id: 42 }, { ref: "contact-tags", id: null }]],
    ];
    for (const [path, steps] of cases) {
      expect(parseSteps(path)).toEqual(steps);
      expect(formatSteps(steps)).toBe(path);
    }
  });

  it("stops at a record segment without an action", () => {
    expect(parseSteps("42/contacts")).toEqual([]);
    expect(parseSteps("contacts/1/2/tags")).toEqual([{ ref: "contacts", id: 1 }]);
    expect(parseSteps("/contacts//7/")).toEqual([{ ref: "contacts", id: 7 }]);
  });

  it("names actions and finds their menus", () => {
    expect(actionRef({ id: 5, path: "contacts" })).toBe("contacts");
    expect(actionRef({ id: 5, path: null })).toBe("action-5");
    const leaf = (id: number, action_id: number | null, action_path: string | null = null): Menu => ({
      id, name: `m${id}`, icon: null, action_id, action_path, children: [],
    });
    const tags = leaf(3, 9);
    const app: Menu = { ...leaf(1, null), children: [leaf(2, 8, "contacts"), { ...leaf(4, null), children: [tags] }] };
    expect(firstActionMenu(app)?.id).toBe(2);
    expect(menuRef(tags)).toBe("action-9");
    expect(findMenuPath([app], "action-9").map((m) => m.id)).toEqual([1, 4, 3]);
    expect(findMenuPath([app], "contacts").map((m) => m.id)).toEqual([1, 2]);
    expect(findMenuPath([app], "contact.action_tags", 9).map((m) => m.id)).toEqual([1, 4, 3]);
    expect(findMenuPath([app], "nothing")).toEqual([]);
  });
});
