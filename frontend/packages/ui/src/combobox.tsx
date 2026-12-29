// SPDX-License-Identifier: Apache-2.0
/** Search while typing (`Combobox`): a text input whose list of matches follows the text,
 * with extra rows after the matches (create, search more). The ARIA combobox pattern: focus
 * stays in the input, the arrow keys move the active row, Enter picks it, Escape closes the
 * list and puts the text back. `TagInput` adds coloured tags with it. */

import { t } from "@modora/i18n";
import * as RadixPopover from "@radix-ui/react-popover";
import {
  type ComponentType,
  forwardRef,
  type ReactNode,
  useCallback,
  useEffect,
  useId,
  useImperativeHandle,
  useRef,
  useState,
} from "react";
import { cx } from "./cx";
import type { IconProps } from "./icons";
import { Avatar, Tag } from "./misc";
import { type Tone, tone as toneOf } from "./status";

export interface ComboOption {
  key: string | number;
  label: string;
  description?: string;
  /** A person or a company: shown with their picture or initials. */
  avatar?: { name: string; src?: string | null };
  tone?: Tone | number;
  disabled?: boolean;
}

export interface ComboExtra {
  key: string;
  label: ReactNode;
  icon?: ComponentType<IconProps>;
  onSelect: (text: string) => void;
}

export interface ComboboxProps {
  /** The accessible name of the input. */
  label: string;
  /** The text of the current value (empty when there is none). */
  value: string;
  /** The matches for a text (called while typing, after a short pause). */
  load: (text: string) => Promise<ComboOption[]>;
  /** A match was picked; `null` when the user emptied the input. */
  onSelect: (option: ComboOption | null) => void;
  /** Rows after the matches: create "text", search more. */
  extras?: (text: string, options: ComboOption[]) => ComboExtra[];
  placeholder?: string;
  disabled?: boolean;
  readOnly?: boolean;
  invalid?: boolean;
  /** Empty the input after a pick (tags); otherwise it shows the picked label. */
  clearOnSelect?: boolean;
  /** Buttons after the input (open the record). */
  suffix?: ReactNode;
  /** Milliseconds between the last key and the search (default 150). */
  delay?: number;
  className?: string;
  name?: string;
  id?: string;
  /** Called on Backspace in an empty input (removes the last tag). */
  onBackspaceEmpty?: () => void;
  "aria-describedby"?: string;
}

/** Mark the part of `label` that matches `text`. */
export function highlight(label: string, text: string): ReactNode {
  const needle = text.trim().toLowerCase();
  if (!needle) return label;
  const at = label.toLowerCase().indexOf(needle);
  if (at < 0) return label;
  return (
    <>
      {label.slice(0, at)}
      <mark>{label.slice(at, at + needle.length)}</mark>
      {label.slice(at + needle.length)}
    </>
  );
}

export const Combobox = forwardRef<HTMLInputElement, ComboboxProps>(function Combobox(
  {
    label,
    value,
    load,
    onSelect,
    extras,
    placeholder,
    disabled = false,
    readOnly = false,
    invalid = false,
    clearOnSelect = false,
    suffix,
    delay = 150,
    className,
    name,
    id,
    onBackspaceEmpty,
    "aria-describedby": describedBy,
  },
  forwarded,
) {
  const input = useRef<HTMLInputElement>(null);
  useImperativeHandle(forwarded, () => input.current as HTMLInputElement);
  const listId = useId();
  const [text, setText] = useState(clearOnSelect ? "" : value);
  const [typed, setTyped] = useState(false);
  const [open, setOpen] = useState(false);
  const [options, setOptions] = useState<ComboOption[]>([]);
  const [loading, setLoading] = useState(false);
  const [active, setActive] = useState(0);
  const request = useRef(0);
  const loader = useRef(load);
  loader.current = load;

  useEffect(() => {
    if (!clearOnSelect) setText(value);
    setTyped(false);
  }, [value, clearOnSelect]);

  // the matches of the text; before the user types, of nothing (the first rows)
  const query = typed ? text : "";
  useEffect(() => {
    if (!open) return;
    const ticket = ++request.current;
    setLoading(true);
    const timer = window.setTimeout(() => {
      loader
        .current(query)
        .then((found) => {
          if (ticket !== request.current) return;
          setOptions(found);
          setActive(0);
        })
        .catch(() => ticket === request.current && setOptions([]))
        .finally(() => ticket === request.current && setLoading(false));
    }, delay);
    return () => window.clearTimeout(timer);
  }, [open, query, delay]);

  const rows = [...options.map((option) => ({ kind: "option" as const, option })), ...(extras?.(query, options) ?? []).map((extra) => ({ kind: "extra" as const, extra }))];

  const close = useCallback(() => {
    setOpen(false);
    request.current++;
  }, []);

  const pick = (index: number) => {
    const row = rows[index];
    if (!row) return;
    if (row.kind === "option") {
      if (row.option.disabled) return;
      onSelect(row.option);
      setText(clearOnSelect ? "" : row.option.label);
    } else {
      row.extra.onSelect(query);
      if (clearOnSelect) setText("");
    }
    setTyped(false);
    close();
  };

  const restore = () => {
    setText(clearOnSelect ? "" : value);
    setTyped(false);
  };

  const activeId = open && rows[active] ? `${listId}-${active}` : undefined;
  const editable = !disabled && !readOnly;

  return (
    <RadixPopover.Root open={open && editable && (rows.length > 0 || loading)} onOpenChange={(next) => !next && close()}>
      <RadixPopover.Anchor asChild>
        <span className={cx("md-input-frame md-combobox", className)} data-invalid={invalid || undefined} data-disabled={disabled || undefined}>
          <input
            ref={input}
            id={id}
            name={name}
            className="md-input-control"
            role="combobox"
            aria-label={label}
            aria-expanded={open && rows.length > 0}
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={activeId}
            aria-invalid={invalid || undefined}
            aria-describedby={describedBy}
            autoComplete="off"
            placeholder={placeholder}
            disabled={disabled}
            readOnly={readOnly}
            value={text}
            onFocus={() => editable && setOpen(true)}
            onClick={() => editable && setOpen(true)}
            onChange={(event) => {
              setText(event.target.value);
              setTyped(true);
              setActive(0);
              setOpen(true);
            }}
            onBlur={() => {
              close();
              if (!clearOnSelect && !text.trim() && value) onSelect(null);
              else restore();
            }}
            onKeyDown={(event) => {
              if (!editable) return;
              if (event.key === "ArrowDown") {
                event.preventDefault();
                if (!open) setOpen(true);
                else setActive((i) => Math.min(i + 1, rows.length - 1));
              } else if (event.key === "ArrowUp") {
                event.preventDefault();
                setActive((i) => Math.max(i - 1, 0));
              } else if (event.key === "Home" && open) {
                setActive(0);
              } else if (event.key === "End" && open) {
                setActive(Math.max(0, rows.length - 1));
              } else if (event.key === "Enter") {
                if (open && rows[active]) {
                  event.preventDefault();
                  pick(active);
                }
              } else if (event.key === "Escape") {
                if (open) {
                  event.preventDefault();
                  event.stopPropagation();
                  close();
                }
                restore();
              } else if (event.key === "Backspace" && !text && onBackspaceEmpty) {
                onBackspaceEmpty();
              }
            }}
          />
          {suffix}
        </span>
      </RadixPopover.Anchor>
      <RadixPopover.Portal>
        <RadixPopover.Content
          align="start"
          sideOffset={6}
          collisionPadding={8}
          className="md-glass md-glass-float md-listbox-layer"
          onOpenAutoFocus={(event) => event.preventDefault()}
          onCloseAutoFocus={(event) => event.preventDefault()}
          onInteractOutside={(event) => {
            if (input.current?.contains(event.target as Node)) event.preventDefault();
          }}
        >
          <ul className="md-listbox" id={listId} role="listbox" aria-label={label}>
            {rows.map((row, i) => {
              const isActive = i === active;
              if (row.kind === "option") {
                const { option } = row;
                return (
                  <li
                    key={`o-${option.key}`}
                    id={`${listId}-${i}`}
                    role="option"
                    aria-selected={isActive}
                    aria-disabled={option.disabled || undefined}
                    className={cx("md-option", isActive && "md-hot")}
                    onPointerDown={(event) => event.preventDefault()}
                    onPointerEnter={() => setActive(i)}
                    onClick={() => pick(i)}
                  >
                    {option.avatar ? <Avatar name={option.avatar.name} src={option.avatar.src} size={30} /> : null}
                    {option.tone !== undefined ? <span className={cx("md-option-swatch", `md-tone-${toneOf(option.tone)}`)} aria-hidden="true" /> : null}
                    <span className="md-option-text">
                      <span className="md-option-label">{highlight(option.label, query)}</span>
                      {option.description ? <span className="md-option-description">{option.description}</span> : null}
                    </span>
                  </li>
                );
              }
              const Icon = row.extra.icon;
              return (
                <li
                  key={`x-${row.extra.key}`}
                  id={`${listId}-${i}`}
                  role="option"
                  aria-selected={isActive}
                  className={cx("md-option md-option-extra", isActive && "md-hot", i === options.length && options.length > 0 && "md-option-first-extra")}
                  onPointerDown={(event) => event.preventDefault()}
                  onPointerEnter={() => setActive(i)}
                  onClick={() => pick(i)}
                >
                  {Icon ? <Icon size={18} /> : null}
                  <span className="md-option-label">{row.extra.label}</span>
                </li>
              );
            })}
            {loading && !rows.length ? (
              <li className="md-option md-option-loading" role="presentation">
                {t("Searching…")}
              </li>
            ) : null}
          </ul>
        </RadixPopover.Content>
      </RadixPopover.Portal>
    </RadixPopover.Root>
  );
});

export interface TagInputProps extends Omit<ComboboxProps, "value" | "onSelect" | "clearOnSelect" | "onBackspaceEmpty"> {
  tags: { key: string | number; label: string; tone?: Tone | number }[];
  onAdd: (option: ComboOption) => void;
  onRemove: (key: string | number) => void;
}

/** Coloured tags with a remove button each, and a combobox to add more. */
export function TagInput({ tags, onAdd, onRemove, readOnly, disabled, label, placeholder, ...rest }: TagInputProps) {
  const editable = !readOnly && !disabled;
  return (
    <div className="md-chip-input" data-readonly={!editable || undefined}>
      {tags.map((tag) => (
        <Tag key={tag.key} label={tag.label} tone={tag.tone ?? "grey"} onRemove={editable ? () => onRemove(tag.key) : undefined} />
      ))}
      {editable ? (
        <Combobox
          {...rest}
          label={label}
          value=""
          placeholder={placeholder ?? t("Add…")}
          clearOnSelect
          className="md-chip-combobox"
          onSelect={(option) => option && onAdd(option)}
          onBackspaceEmpty={() => tags.length && onRemove(tags[tags.length - 1].key)}
        />
      ) : null}
    </div>
  );
}
