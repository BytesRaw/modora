// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";
import { screen } from "../src/screen";

describe("screen", () => {
  it("tells its followers what is on screen", () => {
    const seen: unknown[] = [];
    const stop = screen.subscribe(() => seen.push(screen.get()));
    screen.set({ action: "Orders", model: "shop.order", id: 7 });
    screen.patch("shop.order", { ids: [1, 2] });
    screen.patch("contact.contact", { ids: [3] }); // another model: not this screen
    stop();
    screen.set({});
    expect(seen).toEqual([
      { action: "Orders", model: "shop.order", id: 7 },
      { action: "Orders", model: "shop.order", id: 7, ids: [1, 2] },
    ]);
  });
});
