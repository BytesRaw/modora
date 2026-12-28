// SPDX-License-Identifier: Apache-2.0
/** The menus while they are arranged (ARCHITECTURE §6.6): a flat list in order, the moves on
 * it, and what a save sends. A menu not saved yet has a negative id. */

export interface MenuState {
  name: string;
  parent_id: number | null;
  sequence: number;
  hidden: boolean;
  group_ids: number[];
}

export interface ArrangedMenu extends MenuState {
  id: number;
  /** The name of the action it opens. */
  opens: string | null;
  /** Made here: it belongs to no module, and can be deleted. */
  made: boolean;
  changed: boolean;
  original: MenuState;
  /** New menus: what they open. */
  model?: string;
  domain?: unknown[];
  dashboard?: boolean;
  rules?: unknown;
}

export type Place = "before" | "after" | "inside";

export const childrenOf = (menus: ArrangedMenu[], parent: number | null) => menus.filter((one) => one.parent_id === parent);

/** Whether `id` is `above` or somewhere below it. */
export function isBelow(menus: ArrangedMenu[], id: number | null, above: number): boolean {
  const parents = new Map(menus.map((one) => [one.id, one.parent_id]));
  for (let at = id; at !== null && at !== undefined; at = parents.get(at) ?? null) if (at === above) return true;
  return false;
}

/** The menus with `id` placed at `target`; null when it cannot go there. */
export function place(menus: ArrangedMenu[], id: number, target: number | null, where: Place): ArrangedMenu[] | null {
  if (id === target || (target !== null && isBelow(menus, target, id))) return null;
  const moved = menus.find((one) => one.id === id);
  const at = menus.find((one) => one.id === target);
  if (!moved || (where !== "inside" && !at)) return null;
  const parent = where === "inside" ? target : (at as ArrangedMenu).parent_id;
  const rest = menus.filter((one) => one.id !== id);
  const placed = { ...moved, parent_id: parent };
  const index = where === "inside" ? rest.length : rest.indexOf(at as ArrangedMenu) + (where === "after" ? 1 : 0);
  const next = [...rest.slice(0, index), placed, ...rest.slice(index)];
  return same(menus, next) ? null : next;
}

const orderOf = (menus: ArrangedMenu[], parent: number | null) => childrenOf(menus, parent).map((one) => one.id);

const same = (a: ArrangedMenu[], b: ArrangedMenu[]) =>
  [...new Set([...a, ...b].map((one) => one.parent_id))].every((parent) => orderOf(a, parent).join() === orderOf(b, parent).join());

/** One step with the keyboard: among its siblings, into the one above it, or out beside its parent. */
export function stepMenu(menus: ArrangedMenu[], id: number, key: "up" | "down" | "in" | "out"): ArrangedMenu[] | null {
  const menu = menus.find((one) => one.id === id);
  if (!menu) return null;
  const siblings = orderOf(menus, menu.parent_id);
  const at = siblings.indexOf(id);
  if (key === "up") return at > 0 ? place(menus, id, siblings[at - 1], "before") : null;
  if (key === "down") return at < siblings.length - 1 ? place(menus, id, siblings[at + 1], "after") : null;
  if (key === "in") return at > 0 ? place(menus, id, siblings[at - 1], "inside") : null;
  return menu.parent_id === null ? null : place(menus, id, menu.parent_id, "after");
}

/** What `sys.menu` changes make `now` from `before`: the argument of `studio.menu` `apply`. */
export function menuChanges(before: ArrangedMenu[], now: ArrangedMenu[]) {
  const was = new Map(before.map((one) => [one.id, one]));
  const set: Record<string, Partial<MenuState>> = {};
  const changed = (id: number, values: Partial<MenuState>) => {
    set[id] = { ...set[id], ...values };
  };
  const sequence = new Map<number, number>();
  for (const parent of new Set(now.map((one) => one.parent_id))) {
    const order = orderOf(now, parent);
    const numbers = order.map((id) => now.find((one) => one.id === id)?.sequence ?? 0);
    // the numbers stay as they are while they say this order
    const fits = numbers.every((number, i) => !i || number > numbers[i - 1] || (number === numbers[i - 1] && order[i] > order[i - 1]));
    for (const [i, id] of order.entries()) sequence.set(id, fits ? numbers[i] : (i + 1) * 10);
  }
  for (const menu of now) {
    const old = was.get(menu.id);
    if (!old) continue;
    if (menu.name !== old.name) changed(menu.id, { name: menu.name });
    if (menu.parent_id !== old.parent_id) changed(menu.id, { parent_id: menu.parent_id });
    if (menu.hidden !== old.hidden) changed(menu.id, { hidden: menu.hidden });
    if (menu.group_ids.join() !== old.group_ids.join()) changed(menu.id, { group_ids: menu.group_ids });
    if (sequence.get(menu.id) !== old.sequence) changed(menu.id, { sequence: sequence.get(menu.id) });
  }
  const depth = (menu: ArrangedMenu): number => {
    const parent = now.find((one) => one.id === menu.parent_id);
    return parent ? depth(parent) + 1 : 0;
  };
  // new menus after those they are below
  const add = now
    .filter((one) => !was.has(one.id))
    .sort((a, b) => depth(a) - depth(b))
    .map(({ id, name, parent_id, group_ids, model, domain, rules, dashboard }) => ({ key: id, name, parent_id, group_ids, sequence: sequence.get(id), model, domain, rules, ...(dashboard ? { dashboard } : {}) }));
  const left = new Set(now.map((one) => one.id));
  // those below first
  const gone = before.filter((one) => !left.has(one.id)).map((one) => one.id).reverse();
  return { set, add, delete: gone };
}

/** The menus with `id` as its module has it: its name, groups, and place among the others. */
export function restored(menus: ArrangedMenu[], id: number): ArrangedMenu[] {
  const next = menus.map((one) => (one.id === id ? { ...one, ...one.original } : one));
  const parent = next.find((one) => one.id === id)?.parent_id ?? null;
  if (parent !== null && (!next.some((one) => one.id === parent) || isBelow(next, parent, id))) return menus;
  const siblings = childrenOf(next, parent).sort((a, b) => a.sequence - b.sequence || a.id - b.id);
  return [...next.filter((one) => one.parent_id !== parent), ...siblings];
}
