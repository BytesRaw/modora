// SPDX-License-Identifier: Apache-2.0
/** P18.6: where the parts of a form may go, and the operations that put them there. */
import type { ArchNode } from "@modora/core";
import { describe, expect, test } from "vitest";
import { everyPlaced, freshName, insertion, keyOf, layoutOf, newNode, placeAt, type Placed, stepFrom } from "../src/studio/layout";

const field = (name: string, children: ArchNode[] = []) => newNode("field", { name }, children);
const group = (name: string | null, ...children: ArchNode[]) => newNode("group", name ? { name } : {}, children);

const FORM = newNode("form", {}, [
  newNode("header", {}, [newNode("button", { name: "act" }), field("state")]),
  newNode("sheet", {}, [
    group(null, group("left", field("name"), field("email")), group("right", field("phone"))),
    newNode("notebook", {}, [
      newNode("page", { name: "lines" }, [field("line_ids", [newNode("list", {}, [field("name")])])]),
      newNode("page", { name: "notes" }, [group("empty")]),
    ]),
  ]),
]);

const root = layoutOf(FORM);
const at = (key: string): Placed => {
  const found = everyPlaced(root).find((one) => one.item && keyOf(one.item) === key);
  if (!found) throw new Error(`no ${key}`);
  return found;
};

describe("names", () => {
  test("a part is named by its name, or its tag when it is the only one", () => {
    expect(at("sheet:").item).toEqual({ tag: "sheet" });
    expect(at("field:name").parent?.node.attrs.name).toBe("left"); // not the subview's
    const columns = at("group:left").parent;
    expect(columns?.item).toBeNull(); // one of several groups, without a name
    expect(freshName("group", ["studio_group_1", "x"])).toBe("studio_group_2");
  });
});

describe("buttons", () => {
  const button = newNode("button", { name: "studio_button_1" });
  const counter = newNode("stat_button", { name: "studio_stat_button_1" });

  test("a new one goes to the header, or after what is chosen on the form", () => {
    expect(insertion(root, null, button, [])).toEqual([{ op: "add", node: button, target: { tag: "header" }, position: "inside" }]);
    expect(insertion(root, at("button:act"), button, [])).toEqual([{ op: "add", node: button, target: { tag: "button", name: "act" }, position: "after" }]);
    expect(insertion(root, at("page:lines"), button, [])).toEqual([{ op: "add", node: button, target: { tag: "page", name: "lines" }, position: "inside" }]);
  });

  test("counters go together, on a form that has none as well", () => {
    expect(insertion(root, at("field:phone"), counter, [])).toEqual([{ op: "add", node: counter, target: { tag: "stat_buttons" }, position: "inside" }]);
    expect(placeAt({ node: counter }, at("header:"), "inside", [])).toBeNull();
  });
});

describe("the view of lines a field holds", () => {
  const place = "line_ids/form";
  const lines = layoutOf(newNode("form", {}, [newNode("sheet", {}, [group("main", field("name"))])]), place);

  test("every part and every place says where it is", () => {
    const [, sheet, main, name] = everyPlaced(lines);
    expect(sheet.item).toEqual({ tag: "sheet", in: place });
    expect(keyOf(name.item as { tag: string })).toBe("line_ids/form>field:name");
    expect(placeAt({ node: field("price") }, sheet, "inside", [])).toEqual([
      { op: "add", node: group("studio_group_1", field("price")), target: { tag: "sheet", in: place }, position: "inside" },
    ]);
    expect(placeAt({ placed: name }, main, "after", [])?.[1]).toMatchObject({ target: { tag: "group", name: "studio_group_1", in: place } });
  });

  test("a button goes on its sheet: only a form of its own gets a header", () => {
    const button = newNode("button", { name: "studio_button_1" });
    expect(insertion(lines, null, button, [])).toEqual([{ op: "add", node: button, target: { tag: "sheet", in: place }, position: "inside" }]);
    expect(insertion(lines, null, newNode("stat_button", { name: "x" }), [])).toBeNull();
  });
});

describe("dropping", () => {
  const move = (key: string, target: string, position: "before" | "after" | "inside") => placeAt({ placed: at(key) }, at(target), position, []);

  test("a field beside another or into a group", () => {
    expect(move("field:phone", "field:name", "before")).toEqual([
      { op: "move", item: { tag: "field", name: "phone" }, target: { tag: "field", name: "name" }, position: "before" },
    ]);
    expect(move("field:phone", "group:left", "inside")).toHaveLength(1);
  });

  test("a field where groups stand gets a group", () => {
    expect(move("field:phone", "group:left", "after")).toEqual([
      { op: "add", node: group("studio_group_1"), target: { tag: "group", name: "left" }, position: "after" },
      { op: "move", item: { tag: "field", name: "phone" }, target: { tag: "group", name: "studio_group_1" }, position: "inside" },
    ]);
    expect(placeAt({ node: field("city") }, at("page:lines"), "inside", ["studio_group_1"])).toEqual([
      { op: "add", node: group("studio_group_2", field("city")), target: { tag: "page", name: "lines" }, position: "inside" },
    ]);
  });

  test("what makes no sense is refused", () => {
    expect(move("group:left", "field:name", "after")).toBeNull(); // into itself
    expect(move("group:left", "field:phone", "after")).toBeNull(); // among fields
    expect(move("page:notes", "group:left", "inside")).toBeNull();
    expect(move("field:phone", "page:notes", "before")).toBeNull();
    expect(move("field:phone", "button:act", "after")).toBeNull();
    expect(move("button:act", "page:lines", "after")).toBeNull(); // among tabs
    expect(move("button:act", "field:phone", "after")).toBeNull(); // among fields
    expect(move("page:notes", "page:lines", "before")).toHaveLength(1);
    expect(move("group:right", "group:left", "before")).toHaveLength(1);
  });
});

describe("by keyboard", () => {
  const step = (key: string, delta: -1 | 1) => {
    const to = stepFrom(root, at(key), delta);
    return to && `${to.position} ${keyOf(to.target.item as { tag: string })}`;
  };

  test("a field goes past its neighbours, then into the next group", () => {
    expect(step("field:name", 1)).toBe("after field:email");
    expect(step("field:email", -1)).toBe("before field:name");
    expect(step("field:email", 1)).toBe("before field:phone");
    expect(step("field:phone", -1)).toBe("after field:email");
    expect(step("field:line_ids", 1)).toBe("inside group:empty");
    expect(step("field:name", -1)).toBeNull();
  });

  test("groups and tabs change places", () => {
    expect(step("group:right", -1)).toBe("before group:left");
    expect(step("page:lines", 1)).toBe("after page:notes");
    expect(step("page:notes", 1)).toBeNull();
  });
});

describe("adding", () => {
  test("beside what is selected, else in the first group", () => {
    expect(insertion(root, at("field:phone"), field("city"), [])).toMatchObject([{ position: "after", target: { name: "phone" } }]);
    expect(insertion(root, null, field("city"), [])).toMatchObject([{ position: "inside", target: { name: "left" } }]);
    expect(insertion(root, at("field:phone"), newNode("group", { name: "g" }), [])).toMatchObject([{ position: "after", target: { name: "right" } }]);
    expect(insertion(root, at("field:phone"), newNode("page", { name: "p" }), [])).toMatchObject([{ position: "inside", target: { tag: "notebook" } }]);
  });

  test("a form without tabs gets them with the first one", () => {
    const plain = layoutOf(newNode("form", {}, [newNode("sheet", {}, [group("main", field("name"))])]));
    expect(insertion(plain, null, newNode("page", { name: "p" }), [])).toEqual([
      { op: "add", node: newNode("notebook", { name: "studio_notebook_1" }, [newNode("page", { name: "p" })]), target: { tag: "sheet" }, position: "inside" },
    ]);
  });
});
