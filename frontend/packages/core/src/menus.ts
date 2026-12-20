// SPDX-License-Identifier: Apache-2.0
/** Finding a menu by its name (the palette of `Ctrl+K`). */

import type { Menu } from "./actions";
import { firstActionMenu, menuRef } from "./address";

/** A menu that opens an action, and where it is. */
export interface MenuPlace {
  id: number;
  name: string;
  /** The menus above it, the app first. */
  path: string[];
  app: Menu;
  /** The name of its action in addresses. */
  ref: string;
}

/** Every menu of the tree that opens something, in order. An app stands for its first
 * action; that menu is left out when it repeats the app's name ("Contacts › Contacts"). */
export function menuPlaces(menus: Menu[]): MenuPlace[] {
  const places: MenuPlace[] = [];
  for (const app of menus) {
    const first = firstActionMenu(app);
    const target = first && menuRef(first);
    if (!target) continue;
    places.push({ id: app.id, name: app.name, path: [], app, ref: target });
    const walk = (menu: Menu, path: string[]) => {
      for (const child of menu.children) {
        const ref = menuRef(child);
        if (ref && !(ref === target && child.name === app.name)) {
          places.push({ id: child.id, name: child.name, path, app, ref });
        }
        walk(child, [...path, child.name]);
      }
    };
    walk(app, [app.name]);
  }
  return places;
}

/** Lower case without accents, so "societe" finds "Société". */
export function foldText(text: string): string {
  return text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
}

/** The places matching every word of `text`, in the menu's name or the names above it: those
 * whose own name fits best first. */
export function searchMenus(places: MenuPlace[], text: string): MenuPlace[] {
  const needle = foldText(text).trim();
  if (!needle) return places;
  const words = needle.split(/\s+/);
  const rank = (place: MenuPlace): number => {
    const name = foldText(place.name);
    const all = `${foldText(place.path.join(" "))} ${name}`;
    if (!words.every((word) => all.includes(word))) return -1;
    if (name === needle) return 0;
    if (name.startsWith(needle)) return 1;
    if (name.split(/[^\p{L}\p{N}]+/u).some((word) => word.startsWith(needle))) return 2;
    if (name.includes(needle)) return 3;
    return words.some((word) => name.includes(word)) ? 4 : 5;
  };
  return places
    .map((place, order) => ({ place, order, rank: rank(place) }))
    .filter((found) => found.rank >= 0)
    .sort((a, b) => a.rank - b.rank || a.order - b.order)
    .map((found) => found.place);
}
