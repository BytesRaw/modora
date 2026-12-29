// SPDX-License-Identifier: Apache-2.0
/** A day typed or picked (`DatePicker`), with a time of day for date and time values
 * (`TimeList`), in the user's language. Days are `YYYY-MM-DD` strings and times `HH:MM`, so
 * nothing here shifts with time zones; the field widget turns a date and time into the
 * server's UTC value in the user's zone.
 *
 * The calendar is a grid: the arrow keys move by a day or a week, Page Up and Page Down by a
 * month (with Shift by a year), Home and End to the start and end of the week, Enter picks. */

import { lineKey, locale as pageLocale, t } from "@modora/i18n";
import * as RadixPopover from "@radix-ui/react-popover";
import { type KeyboardEvent, useEffect, useId, useMemo, useRef, useState } from "react";
import { cx } from "./cx";
import { CalendarIcon, ChevronLeftIcon, ChevronRightIcon, ClockIcon } from "./icons";

// ------------------------------------------------------------------ days as strings

export function pad(n: number): string {
  return String(n).padStart(2, "0");
}

export function toDay(date: Date): string {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

export function fromDay(day: string): Date {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(y, m - 1, d);
}

export function addDays(day: string, n: number): string {
  const date = fromDay(day);
  date.setDate(date.getDate() + n);
  return toDay(date);
}

export function addMonths(day: string, n: number): string {
  const date = fromDay(day);
  const target = new Date(date.getFullYear(), date.getMonth() + n, 1);
  const last = new Date(target.getFullYear(), target.getMonth() + 1, 0).getDate();
  target.setDate(Math.min(date.getDate(), last));
  return toDay(target);
}

/** The first day of the week in a locale (0 Sunday … 6 Saturday). */
export function firstWeekday(locale = pageLocale()): number {
  try {
    const info = new Intl.Locale(locale) as Intl.Locale & {
      weekInfo?: { firstDay: number };
      getWeekInfo?: () => { firstDay: number };
    };
    const week = info.getWeekInfo?.() ?? info.weekInfo;
    if (week) return week.firstDay % 7;
  } catch {
    // an unknown locale: below
  }
  return /^en-(US|CA)|^ja|^ko|^zh-TW|^he|^pt-BR/.test(locale) ? 0 : 1;
}

/** Format a day for reading: "Dec 15, 2026" in English. */
export function formatDay(day: string | null, locale = pageLocale(), style: "medium" | "long" = "medium"): string {
  if (!day) return "";
  return new Intl.DateTimeFormat(locale, { dateStyle: style }).format(fromDay(day));
}

/** The order of day, month and year in the locale's short dates (`dmy`, `mdy`, `ymd`). */
function dateOrder(locale = pageLocale()): string {
  const parts = new Intl.DateTimeFormat(locale, { year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date(2026, 10, 22));
  return parts
    .filter((part) => part.type === "day" || part.type === "month" || part.type === "year")
    .map((part) => part.type[0])
    .join("");
}

/** Read a typed day in the locale's order (`22/11/2026`, `11/22/2026`, `2026-11-22`; two-digit
 * years are this century; a missing year is this year). Null when it is not a day. */
export function parseDay(text: string, locale = pageLocale(), today = new Date()): string | null {
  const value = text.trim();
  if (!value) return null;
  const iso = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(value);
  const numbers = iso ? null : value.split(/[^\d]+/).filter(Boolean).map(Number);
  let y: number;
  let m: number;
  let d: number;
  if (iso) {
    [y, m, d] = [Number(iso[1]), Number(iso[2]), Number(iso[3])];
  } else if (numbers && (numbers.length === 2 || numbers.length === 3)) {
    const order = dateOrder(locale).split("");
    const fields: Record<string, number> = { y: today.getFullYear() };
    const used = numbers.length === 2 ? order.filter((key) => key !== "y") : order;
    used.forEach((key, i) => {
      fields[key] = numbers[i];
    });
    [y, m, d] = [fields.y, fields.m, fields.d];
    if (y < 100) y += 2000;
  } else {
    return null;
  }
  const date = new Date(y, m - 1, d);
  if (date.getFullYear() !== y || date.getMonth() !== m - 1 || date.getDate() !== d) return null;
  return toDay(date);
}

/** Read a typed time (`9`, `9:30`, `0930`, `9.30 pm`) as `HH:MM`, or null. */
export function parseTime(text: string): string | null {
  const value = text.trim().toLowerCase();
  const match = /^(\d{1,2})(?:[:.h]?(\d{2}))?\s*(am|pm|a|p)?$/.exec(value);
  if (!match) return null;
  let hours = Number(match[1]);
  const minutes = Number(match[2] ?? 0);
  const half = match[3]?.[0];
  if (half === "p" && hours < 12) hours += 12;
  if (half === "a" && hours === 12) hours = 0;
  if (hours > 23 || minutes > 59) return null;
  return `${pad(hours)}:${pad(minutes)}`;
}

export function formatTime(time: string | null, locale = pageLocale()): string {
  if (!time) return "";
  const [h, m] = time.split(":").map(Number);
  return new Intl.DateTimeFormat(locale, { hour: "numeric", minute: "2-digit" }).format(new Date(2000, 0, 1, h, m));
}

// ------------------------------------------------------------------ the calendar

export interface CalendarProps {
  value: string | null;
  onPick: (day: string) => void;
  locale?: string;
  /** The day shown first when there is no value (default today). */
  today?: string;
  label?: string;
  autoFocus?: boolean;
}

/** One month as a grid of days, with the month before and after. */
export function Calendar({ value, onPick, locale = pageLocale(), today = toDay(new Date()), label = t("Choose a day"), autoFocus = false }: CalendarProps) {
  const [focus, setFocus] = useState(value ?? today);
  const grid = useRef<HTMLTableElement>(null);
  const headingId = useId();
  const first = firstWeekday(locale);
  const month = fromDay(focus);
  const start = new Date(month.getFullYear(), month.getMonth(), 1);
  const offset = (start.getDay() - first + 7) % 7;
  const days = useMemo(() => {
    const out: string[] = [];
    const cursor = new Date(start);
    cursor.setDate(1 - offset);
    for (let i = 0; i < 42; i++) {
      out.push(toDay(cursor));
      cursor.setDate(cursor.getDate() + 1);
    }
    return out;
  }, [start.getTime(), offset]);
  const weekdays = useMemo(() => {
    const format = new Intl.DateTimeFormat(locale, { weekday: "short" });
    const long = new Intl.DateTimeFormat(locale, { weekday: "long" });
    return Array.from({ length: 7 }, (_, i) => {
      const date = new Date(2026, 10, 1 + ((first + i - 0 + 7) % 7)); // 1 Nov 2026 is a Sunday
      return { short: format.format(date), long: long.format(date) };
    });
  }, [locale, first]);
  const title = new Intl.DateTimeFormat(locale, { month: "long", year: "numeric" }).format(month);
  const dayLabel = useMemo(() => new Intl.DateTimeFormat(locale, { dateStyle: "full" }), [locale]);

  const moved = useRef(false);
  useEffect(() => {
    if (!moved.current && !autoFocus) return;
    grid.current?.querySelector<HTMLButtonElement>(`[data-day="${focus}"]`)?.focus();
  }, [focus, autoFocus]);

  const move = (next: string) => {
    moved.current = true;
    setFocus(next);
  };
  const onKeyDown = (event: KeyboardEvent) => {
    const weekStart = addDays(focus, -((fromDay(focus).getDay() - first + 7) % 7));
    const keys: Record<string, () => string> = {
      ArrowLeft: () => addDays(focus, -1),
      ArrowRight: () => addDays(focus, 1),
      ArrowUp: () => addDays(focus, -7),
      ArrowDown: () => addDays(focus, 7),
      PageUp: () => addMonths(focus, event.shiftKey ? -12 : -1),
      PageDown: () => addMonths(focus, event.shiftKey ? 12 : 1),
      Home: () => weekStart,
      End: () => addDays(weekStart, 6),
    };
    const go = keys[lineKey(event.key)];
    if (go) {
      event.preventDefault();
      move(go());
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onPick(focus);
    }
  };
  const weeks = Array.from({ length: 6 }, (_, w) => days.slice(w * 7, w * 7 + 7));
  return (
    <div className="md-calendar">
      <div className="md-calendar-head">
        <h3 id={headingId} className="md-calendar-title" aria-live="polite">
          {title}
        </h3>
        <button type="button" className="md-icon-btn md-icon-btn-plain" aria-label={t("Previous month")} onClick={() => move(addMonths(focus, -1))}>
          <ChevronLeftIcon />
        </button>
        <button type="button" className="md-icon-btn md-icon-btn-plain" aria-label={t("Next month")} onClick={() => move(addMonths(focus, 1))}>
          <ChevronRightIcon />
        </button>
      </div>
      <table ref={grid} className="md-calendar-grid" role="grid" aria-labelledby={headingId} aria-label={label} onKeyDown={onKeyDown}>
        <thead>
          <tr>
            {weekdays.map((day) => (
              <th key={day.long} scope="col" abbr={day.long}>
                {day.short}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {weeks.map((week) => (
            <tr key={week[0]}>
              {week.map((day) => {
                const outside = fromDay(day).getMonth() !== month.getMonth();
                const selected = day === value;
                return (
                  <td key={day} role="gridcell" aria-selected={selected}>
                    <button
                      type="button"
                      data-day={day}
                      tabIndex={day === focus ? 0 : -1}
                      aria-label={dayLabel.format(fromDay(day))}
                      aria-current={day === today ? "date" : undefined}
                      className={cx("md-day", outside && "md-day-outside", selected && "md-day-selected", day === today && "md-day-today")}
                      onClick={() => onPick(day)}
                    >
                      {fromDay(day).getDate()}
                    </button>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <div className="md-calendar-foot">
        <button type="button" className="md-btn md-btn-link md-btn-sm" onClick={() => onPick(today)}>
          {t("Today")}
        </button>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ times

export interface TimeListProps {
  value: string | null;
  onPick: (time: string) => void;
  /** Minutes between the times offered (default 30). */
  step?: number;
  locale?: string;
  label?: string;
}

/** Times of day to pick from, a list box: arrow keys move, Enter picks. */
export function TimeList({ value, onPick, step = 30, locale = pageLocale(), label = t("Time") }: TimeListProps) {
  const times = useMemo(() => {
    const out: string[] = [];
    for (let m = 0; m < 24 * 60; m += step) out.push(`${pad(Math.floor(m / 60))}:${pad(m % 60)}`);
    if (value && !out.includes(value)) out.push(value);
    return out.sort();
  }, [step, value]);
  const list = useRef<HTMLUListElement>(null);
  const [active, setActive] = useState(() => Math.max(0, times.indexOf(value ?? "09:00")));
  useEffect(() => {
    list.current?.querySelector<HTMLElement>(`[data-index="${active}"]`)?.scrollIntoView?.({ block: "nearest" });
  }, [active]);
  useEffect(() => {
    list.current?.querySelector<HTMLElement>(`[data-index="${Math.max(0, times.indexOf(value ?? "09:00"))}"]`)?.scrollIntoView?.({ block: "center" });
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <ul
      ref={list}
      className="md-timelist"
      role="listbox"
      aria-label={label}
      tabIndex={0}
      aria-activedescendant={`md-time-${times[active]?.replace(":", "")}`}
      onKeyDown={(event) => {
        if (event.key === "ArrowDown") setActive((i) => Math.min(times.length - 1, i + 1));
        else if (event.key === "ArrowUp") setActive((i) => Math.max(0, i - 1));
        else if (event.key === "Home") setActive(0);
        else if (event.key === "End") setActive(times.length - 1);
        else if (event.key === "Enter" || event.key === " ") onPick(times[active]);
        else return;
        event.preventDefault();
      }}
    >
      {times.map((time, i) => (
        <li
          key={time}
          id={`md-time-${time.replace(":", "")}`}
          data-index={i}
          role="option"
          aria-selected={time === value}
          className={cx("md-time", i === active && "md-hot", time === value && "md-time-selected")}
          onPointerDown={(event) => event.preventDefault()}
          onClick={() => onPick(time)}
        >
          {formatTime(time, locale)}
        </li>
      ))}
    </ul>
  );
}

// ------------------------------------------------------------------ the picker

export interface DatePickerProps {
  label: string;
  /** `YYYY-MM-DD`, or null. */
  value: string | null;
  /** The day, and with `withTime` the time of day too (`HH:MM`), in one call: a typed
   * "Dec 15, 2026, 10:30 AM" changes both at once. */
  onChange: (day: string | null, time?: string | null) => void;
  /** With a time of day: `HH:MM` (null without one). */
  time?: string | null;
  withTime?: boolean;
  locale?: string;
  disabled?: boolean;
  readOnly?: boolean;
  invalid?: boolean;
  placeholder?: string;
  name?: string;
  id?: string;
  today?: string;
}

/** A field to type a day in (and a time), and a button that opens the calendar beside it. */
export function DatePicker({
  label,
  value,
  onChange,
  time = null,
  withTime = false,
  locale = pageLocale(),
  disabled = false,
  readOnly = false,
  invalid = false,
  placeholder,
  name,
  id,
  today,
}: DatePickerProps) {
  const shown = value ? formatDay(value, locale) + (withTime && time ? `, ${formatTime(time, locale)}` : "") : "";
  const [text, setText] = useState(shown);
  const [bad, setBad] = useState(false);
  const [open, setOpen] = useState(false);
  useEffect(() => setText(shown), [shown]);

  const commit = () => {
    const raw = text.trim();
    if (raw === shown) return;
    if (!raw) {
      setBad(false);
      onChange(null, withTime ? null : undefined);
      return;
    }
    // "<day>, <time>" or "<day> <time>"
    let dayPart = raw;
    let timePart: string | null = null;
    if (withTime) {
      const split = /^(.*?)(?:,\s*|\s+)(\d{1,2}(?:[:.h]\d{2})?\s*(?:am|pm|a|p)?)$/i.exec(raw);
      if (split) {
        dayPart = split[1];
        timePart = parseTime(split[2]);
      }
    }
    const day = parseDay(dayPart, locale) ?? parseDayWords(dayPart, locale);
    if (!day) {
      setBad(true);
      return;
    }
    setBad(false);
    onChange(day, withTime ? (timePart ?? time) : undefined);
  };

  const editable = !disabled && !readOnly;
  return (
    <RadixPopover.Root open={open && editable} onOpenChange={setOpen}>
      <RadixPopover.Anchor asChild>
        <span className="md-input-frame md-datepicker" data-invalid={invalid || bad || undefined} data-disabled={disabled || undefined}>
          <input
            id={id}
            name={name}
            className="md-input-control"
            aria-label={label}
            aria-invalid={invalid || bad || undefined}
            placeholder={placeholder ?? (withTime ? t("Date and time") : t("Date"))}
            disabled={disabled}
            readOnly={readOnly}
            value={text}
            onChange={(event) => setText(event.target.value)}
            onBlur={commit}
            onKeyDown={(event) => {
              if (event.key === "Enter") commit();
              else if (event.key === "ArrowDown" && event.altKey) {
                event.preventDefault();
                setOpen(true);
              }
            }}
          />
          {editable ? (
            <RadixPopover.Trigger asChild>
              <button type="button" className="md-input-button" aria-label={t("Open the calendar for {label}", { label })}>
                {withTime ? <ClockIcon size={18} /> : <CalendarIcon size={18} />}
              </button>
            </RadixPopover.Trigger>
          ) : null}
        </span>
      </RadixPopover.Anchor>
      <RadixPopover.Portal>
        <RadixPopover.Content
          align="start"
          sideOffset={6}
          collisionPadding={8}
          aria-label={label}
          className="md-glass md-glass-float md-floating md-date-popover"
        >
          <Calendar
            value={value}
            today={today}
            locale={locale}
            autoFocus
            label={label}
            onPick={(day) => {
              onChange(day, withTime ? time : undefined);
              if (!withTime) setOpen(false);
            }}
          />
          {withTime ? (
            <TimeList
              value={time}
              locale={locale}
              label={t("Time of {label}", { label })}
              onPick={(picked) => {
                onChange(value ?? today ?? toDay(new Date()), picked);
                setOpen(false);
              }}
            />
          ) : null}
        </RadixPopover.Content>
      </RadixPopover.Portal>
    </RadixPopover.Root>
  );
}

/** A day written with the month's name ("Dec 15, 2026", "15 December 2026"), as the picker
 * itself shows days; null when it is none. */
function parseDayWords(text: string, locale = pageLocale()): string | null {
  const value = text.trim().toLowerCase();
  const months = Array.from({ length: 12 }, (_, i) => {
    const date = new Date(2026, i, 1);
    return [
      new Intl.DateTimeFormat(locale, { month: "long" }).format(date).toLowerCase(),
      new Intl.DateTimeFormat(locale, { month: "short" }).format(date).toLowerCase().replace(".", ""),
    ];
  });
  const monthIndex = months.findIndex((names) => names.some((name) => name && value.includes(name)));
  if (monthIndex < 0) return null;
  const numbers = value.match(/\d+/g)?.map(Number) ?? [];
  const day = numbers.find((n) => n >= 1 && n <= 31);
  const year = numbers.find((n) => n > 31) ?? new Date().getFullYear();
  if (!day) return null;
  const date = new Date(year, monthIndex, day);
  return date.getMonth() === monthIndex ? toDay(date) : null;
}
