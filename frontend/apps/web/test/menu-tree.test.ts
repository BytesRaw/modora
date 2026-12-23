// SPDX-License-Identifier: Apache-2.0
/** P18.7: the menu tree while it is arranged, and what a save sends. */
import { describe, expect, test } from "vitest";
import { type ArrangedMenu, childrenOf, menuChanges, place, restored, stepMenu } from "../src/menu-tree";

const menu = (id: number, parent_id: number | null, sequence: number, more: Partial<ArrangedMenu> = {}): ArrangedMenu => {
  const state = { name: `M${id}`, parent_id, sequence, hidden: false, group_ids: [] };
  return { id, ...state, opens: null, made: false, changed: false, original: state, ...more };
};
const MENUS = [menu(1, null, 10), menu(2, null, 20), menu(3, 1, 10), menu(4, 1, 20), menu(5, 4, 10)];
const ids = (menus: ArrangedMenu[] | null, parent: number | null) => childrenOf(menus ?? [], parent).map((one) => one.id);

describe("moving", () => {
  test("beside and into other menus, never below itself", () => {
    expect(ids(place(MENUS, 2, 1, "before"), null)).toEqual([2, 1]);
    expect(ids(place(MENUS, 5, 3, "after"), 1)).toEqual([3, 5, 4]);
    expect(ids(place(MENUS, 2, 1, "inside"), 1)).toEqual([3, 4, 2]);
    expect(ids(place(MENUS, 3, null, "inside"), null)).toEqual([1, 2, 3]);
    expect(place(MENUS, 1, 5, "inside")).toBeNull();
    expect(place(MENUS, 1, 2, "before")).toBeNull(); // it is there
  });

  test("with the keyboard", () => {
    expect(ids(stepMenu(MENUS, 4, "up"), 1)).toEqual([4, 3]);
    expect(stepMenu(MENUS, 3, "up")).toBeNull();
    expect(ids(stepMenu(MENUS, 4, "in"), 3)).toEqual([4]);
    expect(ids(stepMenu(MENUS, 5, "out"), 1)).toEqual([3, 4, 5]);
    expect(stepMenu(MENUS, 1, "out")).toBeNull();
  });
});

describe("what a save sends", () => {
  test("nothing for what is as before", () => {
    expect(menuChanges(MENUS, MENUS)).toEqual({ set: {}, add: [], delete: [] });
  });

  test("names, places and numbers that say the order", () => {
    const renamed = MENUS.map((one) => (one.id === 2 ? { ...one, name: "Two", hidden: true } : one));
    expect(menuChanges(MENUS, renamed).set).toEqual({ 2: { name: "Two", hidden: true } });
    expect(menuChanges(MENUS, place(MENUS, 4, 3, "before") as ArrangedMenu[]).set).toEqual({ 4: { sequence: 10 }, 3: { sequence: 20 } });
    // at the end of another menu its own number is good enough
    expect(menuChanges(MENUS, place(MENUS, 5, 1, "inside") as ArrangedMenu[]).set).toMatchObject({ 5: { parent_id: 1 } });
  });

  test("new menus after the new one they are below, and deleted ones from below", () => {
    const now = [...MENUS.filter((one) => one.id !== 4 && one.id !== 5), menu(-2, -1, 10, { name: "Below" }), menu(-1, null, 30, { name: "App" })];
    const found = menuChanges(MENUS, now);
    expect(found.add.map((one) => one.key)).toEqual([-1, -2]);
    expect(found.delete).toEqual([5, 4]);
  });
});

test("a menu goes back to its module's place", () => {
  const moved = MENUS.map((one) => (one.id === 3 ? { ...one, parent_id: 2, name: "Else" } : one));
  const back = restored(moved, 3);
  expect(ids(back, 1)).toEqual([3, 4]);
  expect(menuChanges(moved, back).set).toEqual({ 3: { name: "M3", parent_id: 1 } });
});
