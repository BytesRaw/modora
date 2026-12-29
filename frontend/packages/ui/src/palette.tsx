// SPDX-License-Identifier: Apache-2.0
/** The command palette: a search over the page with the matches below it. Focus stays in the
 * input; the arrow keys move the active row, Enter picks it (with Ctrl or ⌘: in a new tab),
 * Escape or the close button closes. What it finds is up to the caller, which follows the text. */

import { t } from "@modora/i18n";
import * as RadixDialog from "@radix-ui/react-dialog";
import { Fragment, type ReactNode, useEffect, useId, useRef, useState } from "react";
import { highlight } from "./combobox";
import { CloseIcon, SearchIcon } from "./icons";
import { usePhone } from "./media";
import { useOpenSheet } from "./sheets";

export interface PaletteItem {
  key: string | number;
  label: string;
  /** Where it is, shown quietly after the label. */
  detail?: string;
  icon?: ReactNode;
  /** A heading over the first item of each group; the items of a group follow each other. */
  group?: string;
}

export interface CommandPaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The accessible name of the palette and its input. */
  label: string;
  placeholder?: string;
  text: string;
  onTextChange: (text: string) => void;
  items: PaletteItem[];
  onSelect: (item: PaletteItem, how: { newTab: boolean }) => void;
  /** Shown when nothing matches. */
  empty?: ReactNode;
}

export function CommandPalette({ open, onOpenChange, label, placeholder, text, onTextChange, items, onSelect, empty = t("Nothing found") }: CommandPaletteProps) {
  useOpenSheet(usePhone() && open, () => onOpenChange(false));
  return (
    <RadixDialog.Root open={open} onOpenChange={onOpenChange}>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className="md-veil" />
        <RadixDialog.Content className="md-glass md-glass-float md-palette" aria-describedby={undefined}>
          <RadixDialog.Title className="md-visually-hidden">{label}</RadixDialog.Title>
          <Search onClose={() => onOpenChange(false)} label={label} placeholder={placeholder} text={text} onTextChange={onTextChange} items={items} onSelect={onSelect} empty={empty} />
        </RadixDialog.Content>
      </RadixDialog.Portal>
    </RadixDialog.Root>
  );
}

function Search({ label, placeholder, text, onTextChange, items, onSelect, empty, onClose }: Omit<CommandPaletteProps, "open" | "onOpenChange"> & { onClose: () => void }) {
  const id = useId();
  const [active, setActive] = useState(0);
  const list = useRef<HTMLDivElement>(null);
  const at = Math.min(active, items.length - 1);
  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" });
  }, [at, items]);
  return (
    <>
      <div className="md-palette-search">
        <SearchIcon />
        <input
          className="md-search-input"
          type="search"
          role="combobox"
          aria-label={label}
          aria-expanded="true"
          aria-controls={id}
          aria-autocomplete="list"
          aria-activedescendant={at >= 0 ? `${id}-${at}` : undefined}
          placeholder={placeholder}
          autoComplete="off"
          spellCheck={false}
          value={text}
          onChange={(event) => {
            onTextChange(event.target.value);
            setActive(0);
          }}
          onKeyDown={(event) => {
            const moves: Record<string, number> = { ArrowDown: at + 1, ArrowUp: at - 1, PageDown: at + 8, PageUp: at - 8 };
            if (event.key in moves && items.length) {
              event.preventDefault();
              const next = moves[event.key];
              // the single steps go round; the long ones stop at the ends
              if (event.key.startsWith("Arrow")) setActive((next + items.length) % items.length);
              else setActive(Math.min(items.length - 1, Math.max(0, next)));
            } else if (event.key === "Enter" && items[at]) {
              event.preventDefault();
              onSelect(items[at], { newTab: event.ctrlKey || event.metaKey });
            }
          }}
        />
        {/* the Escape key on keyboards; a cross to tap on touch screens */}
        <kbd className="md-kbd" aria-hidden="true">
          {t("Esc")}
        </kbd>
        <button type="button" className="md-palette-close" aria-label={t("Close")} title={t("Close")} onClick={onClose}>
          <CloseIcon />
        </button>
      </div>
      <div className="md-palette-list" role="listbox" id={id} aria-label={label} ref={list}>
        {items.map((item, i) => (
          <Fragment key={item.key}>
          {item.group && item.group !== items[i - 1]?.group ? <div className="md-palette-group" role="presentation">{item.group}</div> : null}
          <div
            id={`${id}-${i}`}
            role="option"
            aria-selected={i === at}
            className="md-palette-item"
            onPointerMove={() => i !== at && setActive(i)}
            onClick={(event) => onSelect(item, { newTab: event.ctrlKey || event.metaKey })}
          >
            {item.icon}
            <span className="md-palette-label">{highlight(item.label, text)}</span>
            {item.detail ? <span className="md-palette-detail">{highlight(item.detail, text)}</span> : null}
          </div>
          </Fragment>
        ))}
      </div>
      {items.length ? null : (
        <p className="md-palette-empty" role="status">
          {empty}
        </p>
      )}
    </>
  );
}
