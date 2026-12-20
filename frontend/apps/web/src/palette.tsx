// SPDX-License-Identifier: Apache-2.0
/** `Ctrl+K` (⌘K): the palette that finds any menu the user may open, in every app, by its
 * name or the names above it. The top bar's button opens it too. */

import { type Menu, menuPlaces, searchMenus } from "@modora/core";
import { CommandPalette, MenuSearchIcon } from "@modora/ui";
import { useNavigate } from "@tanstack/react-router";
import { useEffect, useMemo, useState } from "react";
import { AppIcon } from "./avatar";
import { freshTrail } from "./trail";

export function MenuPalette({ menus }: { menus: Menu[] }) {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const places = useMemo(() => menuPlaces(menus), [menus]);
  const found = useMemo(() => searchMenus(places, text), [places, text]);
  const show = (next: boolean) => {
    setText("");
    setOpen(next);
  };
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      // the text editor has its own Ctrl+K (a link), and says so by preventing the default
      if (event.defaultPrevented || !(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey) return;
      if (event.key.toLowerCase() !== "k") return;
      event.preventDefault();
      setText("");
      setOpen((now) => !now);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  return (
    <>
      <button
        type="button"
        className="md-icon-button md-palette-button"
        aria-label="Search menus"
        aria-keyshortcuts="Control+K Meta+K"
        title="Search menus (Ctrl+K)"
        onClick={() => show(true)}
      >
        <MenuSearchIcon />
      </button>
      <CommandPalette
        open={open}
        onOpenChange={show}
        label="Search menus"
        placeholder="Search menus…"
        text={text}
        onTextChange={setText}
        items={found.map((place) => ({
          key: place.id,
          label: place.name,
          detail: place.path.join(" › "),
          icon: <AppIcon menu={place.app} size="sm" />,
        }))}
        empty={`No menu matches “${text.trim()}”.`}
        onSelect={(item, { newTab }) => {
          const place = found.find((one) => one.id === item.key);
          if (!place) return;
          if (newTab) {
            window.open(`/web/${place.ref}`, "_blank", "noopener");
            return;
          }
          show(false);
          navigate({ to: "/web/$", params: { _splat: place.ref }, state: freshTrail });
        }}
      />
    </>
  );
}
