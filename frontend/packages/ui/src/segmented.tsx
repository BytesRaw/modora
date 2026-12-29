// SPDX-License-Identifier: Apache-2.0
/** A choice with a sliding pill: `SegmentedControl` (one value of a few, a radio group) and
 * `Tabs` (pages of one panel). Arrow keys, Home and End move the choice; the pill follows. */

import { lineKey } from "@modora/i18n";
import {
  type ComponentType,
  type KeyboardEvent,
  type ReactNode,
  useCallback,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { IconButton } from "./button";
import { cx } from "./cx";
import type { IconProps } from "./icons";

export interface Choice<T extends string = string> {
  value: T;
  label: string;
  icon?: ComponentType<IconProps>;
  /** Shown after the label: a count. */
  count?: ReactNode;
  disabled?: boolean;
  /** Show only the icon (the label stays the accessible name). */
  iconOnly?: boolean;
}

/** Keep the pill under the chosen item: its left offset and width as CSS variables. */
function usePill(track: React.RefObject<HTMLElement | null>, selector: string, key: unknown) {
  const [ready, setReady] = useState(false);
  const place = useCallback(() => {
    const element = track.current;
    const active = element?.querySelector<HTMLElement>(selector);
    if (!element || !active) {
      element?.style.setProperty("--md-pill-w", "0px");
      return;
    }
    element.style.setProperty("--md-pill-x", `${active.offsetLeft}px`);
    element.style.setProperty("--md-pill-w", `${active.offsetWidth}px`);
    element.style.setProperty("--md-pill-y", `${active.offsetTop}px`);
    element.style.setProperty("--md-pill-h", `${active.offsetHeight}px`);
  }, [track, selector]);
  useLayoutEffect(() => {
    place();
    // the first placement jumps; later ones slide
    const frame = requestAnimationFrame(() => setReady(true));
    return () => cancelAnimationFrame(frame);
  }, [place, key]);
  useLayoutEffect(() => {
    const element = track.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(place);
    observer.observe(element);
    return () => observer.disconnect();
  }, [track, place]);
  return ready;
}

/** The next enabled index from `index` for a key, or null when the key does not move. */
export function moveIndex(key: string, index: number, items: { disabled?: boolean }[], vertical = false): number | null {
  const count = items.length;
  if (!count) return null;
  const step = (from: number, delta: number) => {
    for (let i = 1; i <= count; i++) {
      const next = (from + delta * i + count * count) % count;
      if (!items[next].disabled) return next;
    }
    return from;
  };
  const forward = vertical ? "ArrowDown" : "ArrowRight";
  const back = vertical ? "ArrowUp" : "ArrowLeft";
  if (!vertical) key = lineKey(key);
  if (key === forward) return step(index, 1);
  if (key === back) return step(index, -1);
  if (key === "Home") return step(-1, 1);
  if (key === "End") return step(count, -1);
  return null;
}

export interface SegmentedControlProps<T extends string> {
  label: string;
  value: T | null;
  options: Choice<T>[];
  onChange: (value: T) => void;
  size?: "md" | "sm";
  disabled?: boolean;
  className?: string;
}

export function SegmentedControl<T extends string>({
  label,
  value,
  options,
  onChange,
  size = "md",
  disabled = false,
  className,
}: SegmentedControlProps<T>) {
  const track = useRef<HTMLDivElement>(null);
  const ready = usePill(track, '[aria-checked="true"]', `${value}|${options.length}`);
  const index = options.findIndex((option) => option.value === value);
  const onKeyDown = (event: KeyboardEvent) => {
    const next = moveIndex(event.key, Math.max(0, index), options);
    if (next === null) return;
    event.preventDefault();
    onChange(options[next].value);
    track.current?.querySelectorAll<HTMLButtonElement>("[role=radio]")[next]?.focus();
  };
  return (
    <div
      ref={track}
      role="radiogroup"
      aria-label={label}
      aria-disabled={disabled || undefined}
      className={cx("md-segmented", size === "sm" && "md-segmented-sm", ready && "md-pill-ready", className)}
      onKeyDown={onKeyDown}
    >
      <span className="md-pill" aria-hidden="true" />
      {options.map((option, i) => {
        const checked = option.value === value;
        const Icon = option.icon;
        return (
          <button
            key={option.value}
            type="button"
            role="radio"
            aria-checked={checked}
            aria-label={option.iconOnly ? option.label : undefined}
            title={option.iconOnly ? option.label : undefined}
            tabIndex={checked || (index < 0 && i === 0) ? 0 : -1}
            disabled={disabled || option.disabled}
            className="md-segment"
            onClick={() => onChange(option.value)}
          >
            {Icon ? <Icon size={18} /> : null}
            {option.iconOnly ? null : <span>{option.label}</span>}
            {option.count !== undefined ? <span className="md-segment-count">{option.count}</span> : null}
          </button>
        );
      })}
    </div>
  );
}

export interface TabsProps<T extends string> {
  label: string;
  value: T;
  tabs: Choice<T>[];
  onChange: (value: T) => void;
  /** The content of the chosen tab. */
  children?: ReactNode;
  className?: string;
  /** Stretch the tabs over the whole width. */
  fill?: boolean;
}

export function Tabs<T extends string>({ label, value, tabs, onChange, children, className, fill = false }: TabsProps<T>) {
  const id = useId();
  const track = useRef<HTMLDivElement>(null);
  const ready = usePill(track, '[aria-selected="true"]', `${value}|${tabs.length}`);
  const index = tabs.findIndex((tab) => tab.value === value);
  const onKeyDown = (event: KeyboardEvent) => {
    const next = moveIndex(event.key, Math.max(0, index), tabs);
    if (next === null) return;
    event.preventDefault();
    onChange(tabs[next].value);
    track.current?.querySelectorAll<HTMLButtonElement>("[role=tab]")[next]?.focus();
  };
  return (
    <div className={cx("md-tablist-wrap", className)}>
      <div
        ref={track}
        role="tablist"
        aria-label={label}
        className={cx("md-tablist", fill && "md-tablist-fill", ready && "md-pill-ready")}
        onKeyDown={onKeyDown}
      >
        <span className="md-pill" aria-hidden="true" />
        {tabs.map((tab) => {
          const selected = tab.value === value;
          const Icon = tab.icon;
          return (
            <button
              key={tab.value}
              type="button"
              role="tab"
              id={`${id}-tab-${tab.value}`}
              aria-selected={selected}
              aria-controls={`${id}-panel`}
              tabIndex={selected ? 0 : -1}
              disabled={tab.disabled}
              className="md-tab"
              onClick={() => onChange(tab.value)}
            >
              {Icon ? <Icon size={18} /> : null}
              <span>{tab.label}</span>
              {tab.count !== undefined ? <span className="md-segment-count">{tab.count}</span> : null}
            </button>
          );
        })}
      </div>
      {children !== undefined ? (
        <div role="tabpanel" id={`${id}-panel`} aria-labelledby={`${id}-tab-${value}`} className="md-tabpanel">
          {children}
        </div>
      ) : null}
    </div>
  );
}

export interface ToggleBarProps<T extends string> {
  /** The accessible name of the bar (a toolbar). */
  label: string;
  items: { value: T; label: string; icon: ComponentType<IconProps>; disabled?: boolean; badge?: number }[];
  /** The pressed item, or null. */
  value: T | null;
  /** Pressing the pressed item again gives null. */
  onChange: (value: T | null) => void;
  /** `hover`: each label opens up on hover or focus, and stays open while pressed (the
   * text always shows on screens without hover); `always`: labels always show. */
  expand?: "hover" | "always";
  className?: string;
}

/** Icon toggles in a row, at most one pressed, with the pill that follows the pressed one
 * (the chatter's message, note and activity buttons). Arrow keys move between them. */
export function ToggleBar<T extends string>({ label, items, value, onChange, expand = "hover", className }: ToggleBarProps<T>) {
  const track = useRef<HTMLDivElement>(null);
  const ready = usePill(track, '[aria-pressed="true"]', `${value}|${items.length}`);
  const onKeyDown = (event: KeyboardEvent) => {
    const buttons = Array.from(track.current?.querySelectorAll<HTMLButtonElement>("button.md-icon-btn") ?? []);
    const index = buttons.indexOf(document.activeElement as HTMLButtonElement);
    if (index < 0) return;
    const next = moveIndex(event.key, index, items);
    if (next === null) return;
    event.preventDefault();
    buttons[next]?.focus();
  };
  return (
    <div
      ref={track}
      role="toolbar"
      aria-label={label}
      className={cx("md-toggle-bar", ready && "md-pill-ready", value === null && "md-toggle-none", className)}
      onKeyDown={onKeyDown}
    >
      <span className="md-pill" aria-hidden="true" />
      {items.map((item, i) => {
        const pressed = item.value === value;
        const focusable = value === null ? i === 0 : pressed;
        return (
          <IconButton
            key={item.value}
            icon={item.icon}
            label={item.label}
            expand={expand}
            pressed={pressed}
            disabled={item.disabled}
            badge={item.badge || null}
            tabIndex={focusable ? 0 : -1}
            onClick={() => onChange(pressed ? null : item.value)}
          />
        );
      })}
    </div>
  );
}
