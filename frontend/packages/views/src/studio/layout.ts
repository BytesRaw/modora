// SPDX-License-Identifier: Apache-2.0
/** What the studio knows of a form's layout: which parts can be named in a change, where a
 * part may go, and the operations that put it there (ARCHITECTURE §6.6). The server applies
 * them; nothing here changes a view. */

import type { ArchNode } from "@modora/core";

/** A node of a view, as operations name it. */
export interface Item {
  tag: string;
  name?: string;
  /** The view it is in, when a field holds that: `line_ids/list`, one `field/type` per level. */
  in?: string;
}

export type Position = "before" | "after" | "inside";

export type Operation =
  | { op: "add"; node: ArchNode; target: Item; position: Position }
  | { op: "move"; item: Item; target: Item; position: Position }
  | { op: "change"; item: Item; set: Record<string, unknown> }
  | { op: "own"; item: Item; type: string }
  | { op: "remove" | "restore"; item: Item };

/** A node with its place. `item` is null when no change can name it. */
export interface Placed {
  node: ArchNode;
  item: Item | null;
  parent: Placed | null;
  children: Placed[];
}

/** What is dragged or placed by keyboard: a part of the form, or a new one. */
export type Part = { placed: Placed } | { node: ArchNode };

export const keyOf = (item: Item) => `${item.in ? `${item.in}>` : ""}${item.tag}:${item.name ?? ""}`;

/** `item` in the view at `place`; without one, in the view that is edited. */
export const inPlace = (item: Item, place?: string): Item => (place ? { ...item, in: place } : item);

export const newNode = (tag: string, attrs: Record<string, unknown> = {}, children: ArchNode[] = []): ArchNode => ({ tag, attrs, children });

/** Nodes whose children are views of their own. */
const HOLDS_VIEWS = new Set(["field", "tile"]);

/** The nodes of a view with their places; subviews are not looked into. `place`: where the
 * view itself is, when a field holds it. */
export function layoutOf(arch: ArchNode, place?: string): Placed {
  const named = new Map<string, number>();
  const tags = new Map<string, number>();
  const count = (map: Map<string, number>, key: string) => map.set(key, (map.get(key) ?? 0) + 1);
  const visit = (node: ArchNode) => {
    count(tags, node.tag);
    if (typeof node.attrs.name === "string") count(named, `${node.tag}:${node.attrs.name}`);
    if (!HOLDS_VIEWS.has(node.tag)) node.children.forEach(visit);
  };
  visit(arch);
  const itemOf = (node: ArchNode): Item | null => {
    const { name } = node.attrs;
    if (typeof name === "string") return named.get(`${node.tag}:${name}`) === 1 ? inPlace({ tag: node.tag, name }, place) : null;
    return tags.get(node.tag) === 1 ? inPlace({ tag: node.tag }, place) : null;
  };
  const put = (node: ArchNode, parent: Placed | null): Placed => {
    const placed: Placed = { node, item: itemOf(node), parent, children: [] };
    if (!HOLDS_VIEWS.has(node.tag)) placed.children = node.children.map((child) => put(child, placed));
    return placed;
  };
  return put(arch, null);
}

export function everyPlaced(root: Placed): Placed[] {
  return [root, ...root.children.flatMap(everyPlaced)];
}

/** Whether a group shows its children as columns. */
export const holdsGroups = (placed: Placed) => placed.children.length > 0 && placed.children.every((child) => child.node.tag === "group");

const within = (placed: Placed | null, root: Placed): boolean => placed !== null && (placed === root || within(placed.parent, root));

const SMALL = new Set(["field", "separator"]);
/** The parts that hold groups side by side or one after the other. */
const AREAS = new Set(["sheet", "page", "form"]);

/** A name for a new part that nothing has: `studio_group_3`. */
export function freshName(tag: string, taken: Iterable<string>): string {
  const names = new Set(taken);
  let number = 1;
  while (names.has(`studio_${tag}_${number}`)) number += 1;
  return `studio_${tag}_${number}`;
}

/** The operations that put `part` at a place, or null when it cannot go there. A field that
 * lands where only groups stand gets a group of its own, so it keeps its label and column. */
export function placeAt(part: Part, target: Placed, position: Position, taken: Iterable<string>): Operation[] | null {
  const moved = "placed" in part ? part.placed : null;
  const tag = moved ? moved.node.tag : (part as { node: ArchNode }).node.tag;
  if (!target.item || (moved && (!moved.item || within(target, moved)))) return null;
  const at = { target: target.item, position };
  const put = (where = at): Operation[] =>
    moved ? [{ op: "move", item: moved.item as Item, ...where }] : [{ op: "add", node: (part as { node: ArchNode }).node, ...where }];
  const holder = position === "inside" ? target : target.parent;
  if (!holder) return null;
  const into = holder.node.tag;
  if (SMALL.has(tag)) {
    if (position !== "inside" && target.node.tag === "page") return null;
    if (into === "group" && !holdsGroups(holder)) return put();
    if (!AREAS.has(into) && into !== "group") return null;
    if (tag === "separator") return into === "group" ? null : put();
    const name = freshName("group", taken);
    if (!moved) return [{ op: "add", node: newNode("group", { name }, [(part as { node: ArchNode }).node]), ...at }];
    return [{ op: "add", node: newNode("group", { name }), ...at }, ...put({ target: inPlace({ tag: "group", name }, target.item.in), position: "inside" })];
  }
  if (tag === "group") return AREAS.has(into) || (into === "group" && holdsGroups(holder)) ? put() : null;
  if (tag === "page") return into === "notebook" ? put() : null;
  if (tag === "notebook") return AREAS.has(into) ? put() : null;
  // a button: in the header, or on the form between its groups
  if (tag === "button") return into === "header" || AREAS.has(into) ? put() : null;
  if (tag === "stat_button") return into === "stat_buttons" ? put() : null;
  return null;
}

/** Where a part goes when it is moved one place up (-1) or down (1) with the keyboard: past
 * its neighbour, or for a field into the group before or after. */
export function stepFrom(root: Placed, placed: Placed, delta: -1 | 1): { target: Placed; position: Position } | null {
  const { tag } = placed.node;
  let steps: Placed[];
  if (SMALL.has(tag)) {
    const stops = (one: Placed): Placed[] => {
      if (one.node.tag === "header") return [];
      if (SMALL.has(one.node.tag)) return one.item ? [one] : [];
      if (one.node.tag === "group" && !one.children.length) return one.item ? [one] : [];
      return one.children.flatMap(stops);
    };
    steps = stops(root);
  } else {
    const alike = tag === "page" || tag === "stat_button" || placed.parent?.node.tag === "header";
    steps = (placed.parent?.children ?? []).filter((one) => one.item && (!alike || one.node.tag === tag));
  }
  const target = steps[steps.indexOf(placed) + delta];
  if (!target || !steps.includes(placed)) return null;
  if (target.node.tag === "group" && SMALL.has(tag)) return { target, position: "inside" };
  const beside = target.parent === placed.parent;
  return { target, position: (delta < 0) === beside ? "before" : "after" };
}

/** Where a new part goes when it is not dragged: beside or into what is selected, else at
 * the end of the form's first group (a field), sheet (a group) or tabs (a tab). */
export function insertion(root: Placed, selected: Placed | null, node: ArchNode, taken: Iterable<string>): Operation[] | null {
  const part = { node };
  const all = everyPlaced(root);
  const tries: [Placed | null | undefined, Position][] = [];
  for (let one = selected; one; one = one.parent) tries.push([one, "inside"], [one, "after"]);
  if (selected && SMALL.has(selected.node.tag)) tries.unshift([selected, "after"]);
  if (node.tag === "page") {
    tries.push([all.find((one) => one.node.tag === "notebook"), "inside"]);
    tries.push(...all.filter((one) => one.node.tag === "page").reverse().map((one): [Placed, Position] => [one, "after"]));
  }
  // buttons go to the header, counters to theirs: the server puts these on a form without
  if (node.tag === "button" || node.tag === "stat_button") {
    const holder = node.tag === "button" ? "header" : "stat_buttons";
    const there = all.find((one) => one.node.tag === holder);
    if (!there && !root.item?.in) {
      const chosen = node.tag === "button" ? tries.map(([target, position]) => target && placeAt(part, target, position, taken)).find(Boolean) : null;
      return chosen ?? [{ op: "add", node, target: { tag: holder }, position: "inside" }];
    }
    tries.push([there, "inside"]); // the form of a line may have no such bar: they go on its sheet
  }
  if (node.tag === "field") tries.push([all.find((one) => one.node.tag === "group" && one.item && !holdsGroups(one)), "inside"]);
  tries.push([all.find((one) => one.node.tag === "sheet"), "inside"], [root, "inside"]);
  for (const [target, position] of tries) {
    const operations = target && placeAt(part, target, position, taken);
    if (operations) return operations;
  }
  if (node.tag !== "page") return null;
  // the form has no tabs yet
  return insertion(root, null, newNode("notebook", { name: freshName("notebook", taken) }, [node]), taken);
}

/** The move that puts one of `parts` (a list in order) a place up (-1) or down (1); parts no
 * change can name are passed over. */
export function reorder(parts: Placed[], placed: Placed, delta: -1 | 1): Operation[] | null {
  const named = parts.filter((one) => one.item);
  const target = named[named.indexOf(placed) + delta];
  if (!placed.item || !target?.item || !named.includes(placed)) return null;
  return [{ op: "move", item: placed.item, target: target.item, position: delta < 0 ? "before" : "after" }];
}
