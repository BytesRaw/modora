// SPDX-License-Identifier: Apache-2.0
/** The command palette by keyboard: the input keeps focus, the arrows move, Enter picks. */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CommandPalette, type PaletteItem } from "../src";

const ITEMS: PaletteItem[] = [
  { key: 1, label: "Contacts" },
  { key: 2, label: "Contact tags", detail: "Contacts › Configuration" },
  { key: 3, label: "Users", detail: "Settings" },
];

afterEach(cleanup);

function Sample({ onSelect }: { onSelect: (item: PaletteItem, how: { newTab: boolean }) => void }) {
  const [open, setOpen] = useState(true);
  const [text, setText] = useState("");
  const items = ITEMS.filter((item) => item.label.toLowerCase().includes(text.toLowerCase()));
  return <CommandPalette open={open} onOpenChange={setOpen} label="Search menus" text={text} onTextChange={setText} items={items} onSelect={onSelect} empty="No menu" />;
}

describe("CommandPalette", () => {
  it("moves with the arrows, round at the ends, and picks with Enter", () => {
    const onSelect = vi.fn();
    render(<Sample onSelect={onSelect} />);
    const input = screen.getByRole("combobox", { name: "Search menus" });
    expect(document.activeElement).toBe(input);
    const active = () => screen.getByRole("option", { selected: true }).textContent;
    expect(active()).toBe("Contacts");
    fireEvent.keyDown(input, { key: "ArrowUp" });
    expect(active()).toContain("Users");
    expect(input.getAttribute("aria-activedescendant")).toBe(screen.getByRole("option", { selected: true }).id);
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "Enter", ctrlKey: true });
    expect(onSelect).toHaveBeenLastCalledWith(ITEMS[1], { newTab: true });
  });

  it("typing starts at the first match; nothing found says so; Escape closes", () => {
    const onSelect = vi.fn();
    render(<Sample onSelect={onSelect} />);
    const input = screen.getByRole("combobox");
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.change(input, { target: { value: "use" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onSelect).toHaveBeenLastCalledWith(ITEMS[2], { newTab: false });
    fireEvent.change(input, { target: { value: "zzz" } });
    expect(screen.getByRole("status").textContent).toBe("No menu");
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onSelect).toHaveBeenCalledTimes(1);
    fireEvent.keyDown(input, { key: "Escape" });
    expect(screen.queryByRole("combobox")).toBeNull();
  });

  it("closes with its button too (touch screens have no Escape key)", () => {
    render(<Sample onSelect={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("combobox")).toBeNull();
  });
});
