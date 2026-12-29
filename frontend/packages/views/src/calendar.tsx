// SPDX-License-Identifier: Apache-2.0
/** The calendar view interpreter: records on the days of a month, or on the hours of a week
 * or a day. A record moves by mouse (drag), by touch (press and hold, then drag) and by
 * keyboard (Space lifts it, the arrow keys move it, with Shift they change its length, Space
 * drops, Escape cancels); its end edge changes its length. A click or a drag on free room
 * makes a new record, for which a name is enough. */

import { lineKey, locale, plural, t } from "@modora/i18n";
import { type Access, type ArchNode, call, type Fields, today as todayIn, useKept, useSession } from "@modora/core";
import { evalFlag } from "@modora/expr";
import { normalize } from "@modora/fields";
import {
  Button,
  ChevronDownIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  CloseIcon,
  cx,
  Dialog,
  FilterIcon,
  formatTime,
  fromDay,
  IconButton,
  Menu,
  PlusIcon,
  SegmentedControl,
  readSetting,
  useConfirm,
  usePhone,
  useSwipeSideways,
  useToast,
  ViewSkeleton,
  writeSetting,
} from "@modora/ui";
import * as Popover from "@radix-ui/react-popover";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { type CSSProperties, type KeyboardEvent, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { andDomains, fieldNodes, readSpec } from "./arch";
import {
  between,
  type CalendarEvent,
  choicesOf,
  clock,
  DAY,
  type Bar,
  dayBlocks,
  daysBetween,
  fitBars,
  lastDay,
  type Mode,
  type Moment,
  moveSpan,
  rangeDomain,
  resizeSpan,
  setupOf,
  shownDays,
  type Span,
  spanOf,
  spanValues,
  STEP,
  toneFor,
  turn,
  weekBars,
} from "./calendar-data";
import { Field } from "./field";
import { QuickCreate } from "./quick-create";

export interface CalendarViewProps {
  model: string;
  arch: ArchNode;
  fields: Fields;
  models: Record<string, Fields>;
  domain: unknown[];
  context: Record<string, unknown>;
  access?: Access;
  /** The field a typed name goes to; without one a new record opens the form. */
  recName?: string | null;
  onOpen: (id: number, ids: number[]) => void;
  /** Open the form of a new record with these values. */
  onNew: (values: Record<string, unknown>) => void;
  /** Phones: what a new record at the day on the screen starts with. */
  onStart?: (values: Record<string, unknown> | null) => void;
}

/** Where a phone keeps how its user reads calendars. */
const PHONE_MODE = "modora.calendar";
const PHONE_MODES: { value: Mode; label: string }[] = [
  { value: "day", label: t("Day") },
  { value: "agenda", label: t("Agenda") },
  { value: "week", label: t("Week") },
  { value: "month", label: t("Month") },
];
const MODES: { value: Mode; label: string }[] = [
  { value: "month", label: t("Month") },
  { value: "week", label: t("Week") },
  { value: "day", label: t("Day") },
];
/** Records one calendar shows at once; past it a note says that some are missing. */
const MOST = 2000;
const HOUR = 48;
const HOLD_MS = 350;
const SLOP = 6;

const format = (options: Intl.DateTimeFormatOptions) => {
  const formatter = new Intl.DateTimeFormat(locale(), options);
  return (day: string) => formatter.format(fromDay(day));
};

/** "Tue, Dec 22, 10:00 – 11:00 AM", "Dec 22 – 24". */
function spanText(span: Span): string {
  const day = format({ weekday: "short", month: "short", day: "numeric" });
  const last = lastDay(span);
  if (span.allDay) return last === span.from.day ? day(last) : `${day(span.from.day)} – ${day(last)}`;
  const time = (moment: Moment) => formatTime(clock(moment.minute));
  if (last === span.from.day) return `${day(last)}, ${time(span.from)} – ${time(span.to)}`;
  return `${day(span.from.day)}, ${time(span.from)} – ${day(span.to.day)}, ${time(span.to)}`;
}

function titleOf(mode: Mode, days: string[], day: string): string {
  if (mode === "month") return format({ month: "long", year: "numeric" })(day);
  if (mode === "day") return format({ weekday: "long", month: "long", day: "numeric", year: "numeric" })(day);
  if (!days.length) return "";
  const formatter = new Intl.DateTimeFormat(locale(), { month: "short", day: "numeric", year: "numeric" });
  return formatter.formatRange(fromDay(days[0]), fromDay(days[days.length - 1]));
}

// ------------------------------------------------------------------ moving, resizing, drawing

interface Held {
  kind: "move" | "resize" | "draw";
  by: "pointer" | "keyboard";
  /** The record held; none while a new one is drawn. */
  event: CalendarEvent | null;
  span: Span;
}

/** The day, and in the hours the minute, under a point. */
function placeAt(x: number, y: number): { day: string; minute: number | null } | null {
  for (const element of document.elementsFromPoint(x, y)) {
    const cell = (element as HTMLElement).closest?.<HTMLElement>("[data-day]");
    if (!cell) continue;
    const rect = cell.getBoundingClientRect();
    const minute = cell.dataset.hours === undefined ? null : Math.min(DAY - STEP, Math.max(0, Math.floor((((y - rect.top) / rect.height) * DAY) / STEP) * STEP));
    return { day: cell.dataset.day as string, minute };
  }
  return null;
}

interface Drag {
  lift: (target: HTMLElement, x: number, y: number, touch: boolean) => boolean;
  follow: (x: number, y: number) => void;
  drop: () => void;
  cancel: () => void;
}

/** Mouse and touch over the whole calendar, told what they lifted by `drag`. */
function usePointers(element: HTMLElement | null, drag: Drag) {
  const latest = useRef(drag);
  latest.current = drag;
  /** A drag just ended: the click that follows it is not one. */
  const dragged = useRef(false);
  useEffect(() => {
    if (!element) return;
    let stop: (() => void) | null = null;

    const onDown = (event: globalThis.PointerEvent) => {
      dragged.current = false;
      if (event.button !== 0 || event.pointerType === "touch") return;
      const target = event.target as HTMLElement;
      const [x, y] = [event.clientX, event.clientY];
      let started = false;
      const move = (e: globalThis.PointerEvent) => {
        if (!started) {
          if (Math.hypot(e.clientX - x, e.clientY - y) < SLOP) return;
          if (!latest.current.lift(target, x, y, false)) return finish();
          started = true;
          dragged.current = true;
        }
        e.preventDefault();
        latest.current.follow(e.clientX, e.clientY);
      };
      const up = () => {
        finish();
        if (started) latest.current.drop();
      };
      const cancel = () => {
        finish();
        if (started) latest.current.cancel();
      };
      const escape = (e: globalThis.KeyboardEvent) => e.key === "Escape" && cancel();
      const finish = () => {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
        window.removeEventListener("pointercancel", cancel);
        window.removeEventListener("keydown", escape);
        stop = null;
      };
      stop = finish;
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", up);
      window.addEventListener("pointercancel", cancel);
      window.addEventListener("keydown", escape);
    };

    // touch: press and hold lifts; moving before that scrolls as usual
    let timer = 0;
    let holding = false;
    let start: { x: number; y: number; target: HTMLElement } | null = null;
    const onStart = (event: TouchEvent) => {
      window.clearTimeout(timer);
      holding = false;
      dragged.current = false;
      if (event.touches.length !== 1) return;
      const touch = event.touches[0];
      start = { x: touch.clientX, y: touch.clientY, target: event.target as HTMLElement };
      timer = window.setTimeout(() => {
        if (!start || !latest.current.lift(start.target, start.x, start.y, true)) return;
        holding = true;
        dragged.current = true;
        navigator.vibrate?.(10);
      }, HOLD_MS);
    };
    const onMove = (event: TouchEvent) => {
      const touch = event.touches[0];
      if (!touch || !start) return;
      if (holding) {
        event.preventDefault();
        latest.current.follow(touch.clientX, touch.clientY);
      } else if (Math.hypot(touch.clientX - start.x, touch.clientY - start.y) > SLOP) {
        window.clearTimeout(timer);
        start = null;
      }
    };
    const onEnd = (event: TouchEvent) => {
      window.clearTimeout(timer);
      start = null;
      if (!holding) return;
      holding = false;
      event.preventDefault();
      if (event.type === "touchcancel") latest.current.cancel();
      else latest.current.drop();
    };
    element.addEventListener("pointerdown", onDown);
    element.addEventListener("touchstart", onStart, { passive: true });
    element.addEventListener("touchmove", onMove, { passive: false });
    element.addEventListener("touchend", onEnd);
    element.addEventListener("touchcancel", onEnd);
    return () => {
      stop?.();
      window.clearTimeout(timer);
      element.removeEventListener("pointerdown", onDown);
      element.removeEventListener("touchstart", onStart);
      element.removeEventListener("touchmove", onMove);
      element.removeEventListener("touchend", onEnd);
      element.removeEventListener("touchcancel", onEnd);
    };
  }, [element]);
  return dragged;
}

// ------------------------------------------------------------------ the view

export function CalendarView(props: CalendarViewProps) {
  const { model, arch, fields, models, domain, context, onOpen, onNew } = props;
  const session = useSession();
  const client = useQueryClient();
  const toast = useToast();
  const confirm = useConfirm();
  const setup = useMemo(() => setupOf(arch, fields), [arch, fields]);
  const today = todayIn(session.tz);
  const phone = usePhone();
  const [wideMode, setWideMode] = useKept<Mode>("calendar-mode", (arch.attrs.mode as Mode) ?? "month");
  // a phone opens on the day or the agenda, as its user left it
  const [phoneMode, setPhoneMode] = useState<Mode>(() => (readSetting(PHONE_MODE) as Mode | null) ?? "day");
  const mode: Mode = !phone ? wideMode : phoneMode === "day" && setup && !setup.timed ? "agenda" : phoneMode;
  const setMode = (next: Mode) => {
    if (!phone) return setWideMode(next);
    setPhoneMode(next);
    writeSetting(PHONE_MODE, next === "day" || next === "agenda" ? next : (readSetting(PHONE_MODE) ?? "day"));
  };
  const [day, setDay] = useKept("calendar-day", today);
  const [hidden, setHidden] = useKept<string[]>("calendar-hidden", []);
  const [held, setHeld] = useState<Held | null>(null);
  const [said, setSaid] = useState("");
  /** What was just dropped, until the records are read again. */
  const [placed, setPlaced] = useState<{ id: number; span: Span } | null>(null);
  const [card, setCard] = useState<{ event: CalendarEvent; anchor: DOMRect } | null>(null);
  const [draft, setDraft] = useState<{ span: Span; anchor: DOMRect } | null>(null);
  // the element once it is there: the view starts as a skeleton
  const [root, setRoot] = useState<HTMLDivElement | null>(null);
  const days = useMemo(() => shownDays(mode, day, locale()), [mode, day]);
  // the week above a phone's day says which days have something
  const week = useMemo(() => (phone && mode === "day" ? shownDays("week", day, locale()) : null), [phone, mode, day]);
  const read = week ?? days;
  const swipe = useSwipeSideways((by) => setDay(turn(mode, day, by)), phone && (mode === "day" || mode === "month")); // a week scrolls sideways itself

  const spec = useMemo(() => {
    const read = readSpec(arch, fields, models);
    for (const name of [setup?.start, setup?.stop, setup?.allDay, setup?.color]) {
      if (name && !(name in read)) read[name] = fields[name].type === "many2one" ? { fields: { display_name: {} } } : {};
    }
    return read;
  }, [arch, fields, models, setup]);
  const within = useMemo(() => (setup ? andDomains(domain, rangeDomain(setup, read)) : []), [domain, setup, read]);
  const limit = Number(arch.attrs.limit ?? MOST);
  const query = useQuery({
    enabled: Boolean(setup),
    queryKey: ["records", model, "calendar", within, spec, context],
    queryFn: () =>
      call<{ length: number; records: Record<string, any>[] }>(model, "search_read_spec", {
        args: [spec],
        kwargs: { domain: within, limit, order: setup?.start },
        context,
      }),
    placeholderData: keepPreviousData,
  });

  const all = useMemo<CalendarEvent[]>(() => {
    if (!setup) return [];
    return (query.data?.records ?? []).flatMap((record) => {
      const span = placed && placed.id === record.id ? placed.span : spanOf(setup, record);
      return span ? [{ id: record.id, title: String(record.display_name ?? `#${record.id}`), record, ...span }] : [];
    });
  }, [query.data, setup, placed]);
  const filters = useMemo(() => fieldNodes(arch).filter((node) => node.attrs.filter && fields[node.attrs.name]), [arch, fields]);
  const events = useMemo(() => {
    const away = new Set(hidden);
    const shown = all.filter((event) =>
      filters.every(({ attrs: { name } }) => choicesOf(fields, name, event.record[name]).some(({ key }) => !away.has(`${name}:${key}`))),
    );
    // the one held stands where it would go
    if (!held?.event) return shown;
    return shown.map((event) => (event.id === held.event?.id ? { ...event, ...held.span } : event));
  }, [all, filters, fields, hidden, held]);

  const access = props.access;
  const writable = (name: string | null) => !name || !fields[name].readonly;
  const movable = Boolean(setup && access?.write !== false && arch.attrs.edit !== false && writable(setup.start) && writable(setup.stop));
  const resizable = movable && Boolean(setup?.stop);
  const creatable = Boolean(setup && access?.create !== false && arch.attrs.create !== false);

  const save = async (event: CalendarEvent, span: Span) => {
    if (!setup) return;
    setPlaced({ id: event.id, span });
    try {
      await call(model, "write", { ids: [event.id], args: [spanValues(setup, span)], context });
      setSaid(`${event.title}: ${spanText(span)}.`);
    } catch (err) {
      toast.show({ message: err instanceof Error ? err.message : String(err), tone: "danger" });
      setSaid(t("{title} stays at {event}.", { title: event.title, event: spanText(event) }));
    } finally {
      await client.invalidateQueries({ queryKey: ["records", model] });
      setPlaced(null);
    }
  };
  const drop = (current: Held | null) => {
    setHeld(null);
    if (!current) return;
    if (!current.event) {
      const mark = root?.querySelector(".md-cal-draft")?.getBoundingClientRect();
      setDraft({ span: current.span, anchor: mark ?? new DOMRect(innerWidth / 2, innerHeight / 3, 0, 0) });
      return;
    }
    const original = all.find((event) => event.id === current.event?.id);
    if (!original || (between(original.from, current.span.from) === 0 && between(original.to, current.span.to) === 0)) return;
    void save(original, current.span);
  };

  // ---- by pointer
  const grab = useRef<{ day: string; minute: number | null } | null>(null);
  const heldRef = useRef<Held | null>(null);
  heldRef.current = held;
  const dragged = usePointers(root, {
    lift: (target, x, y, touch) => {
      const place = placeAt(x, y);
      const mark = target.closest<HTMLElement>("[data-event]");
      if (!place || (target.closest("button") && !mark)) return false;
      grab.current = place;
      if (mark) {
        const event = all.find((one) => one.id === Number(mark.dataset.event));
        const resize = Boolean(target.closest("[data-resize]"));
        if (!event || !(resize ? resizable : movable)) return false;
        setHeld({ kind: resize ? "resize" : "move", by: "pointer", event, span: event });
      } else {
        if (!creatable || touch) return false; // a finger scrolls here; a tap makes a record
        setHeld({ kind: "draw", by: "pointer", event: null, span: spanAt(place) });
      }
      return true;
    },
    follow: (x, y) => {
      const place = placeAt(x, y);
      const from = grab.current;
      if (!place || !from) return;
      const by = daysBetween(from.day, place.day);
      const minutes = place.minute !== null && from.minute !== null ? place.minute - from.minute : 0;
      setHeld((current) => {
        if (!current) return current;
        if (current.kind === "draw") {
          const [first, last] = [spanAt(from), spanAt(place)];
          const [a, b] = between(first.from, last.from) < 0 ? [last, first] : [first, last];
          const to = a.allDay || place.minute === null ? b.to : { day: b.from.day, minute: b.from.minute + STEP };
          return { ...current, span: { ...a, to } };
        }
        const original = current.event as CalendarEvent;
        return { ...current, span: current.kind === "resize" ? resizeSpan(original, by, minutes) : moveSpan(original, by, minutes) };
      });
    },
    drop: () => drop(heldRef.current),
    cancel: () => setHeld(null),
  });
  /** What a new record at a place takes: that day, or an hour of it. */
  function spanAt(place: { day: string; minute: number | null }): Span {
    if (place.minute === null) {
      if (!setup?.timed || setup.allDay) return { allDay: true, from: { day: place.day, minute: 0 }, to: { day: place.day, minute: DAY } };
      return { allDay: false, from: { day: place.day, minute: 9 * 60 }, to: { day: place.day, minute: 10 * 60 } };
    }
    return { allDay: false, from: { day: place.day, minute: place.minute }, to: { day: place.day, minute: Math.min(DAY, place.minute + 60) } };
  }
  const onFree = (event: React.MouseEvent) => {
    if (dragged.current || !creatable) return;
    const target = event.target as HTMLElement;
    if (target.closest("[data-event], button")) return;
    const place = placeAt(event.clientX, event.clientY);
    if (place) setDraft({ span: spanAt(place), anchor: new DOMRect(event.clientX, event.clientY, 0, 0) });
  };

  // what "New" makes on a phone: a record on the day shown, at the next full hour
  const { onStart } = props;
  useEffect(() => {
    if (!onStart || !phone || !setup) return;
    const hour = day === today ? Math.min(23, new Date().getHours() + 1) : 9;
    onStart(spanValues(setup, spanAt({ day, minute: setup.timed ? hour * 60 : null })));
    return () => onStart(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- spanAt only reads the setup
  }, [onStart, phone, setup, day, today]);

  // ---- by keyboard
  const onKeyDown = (event: KeyboardEvent, item: CalendarEvent) => {
    if (held?.by === "keyboard") {
      const hours = mode !== "month" && !held.span.allDay;
      const steps: Record<string, [number, number]> = {
        ArrowLeft: [-1, 0],
        ArrowRight: [1, 0],
        ArrowUp: hours ? [0, -STEP] : [mode === "month" ? -7 : 0, 0],
        ArrowDown: hours ? [0, STEP] : [mode === "month" ? 7 : 0, 0],
      };
      const step = steps[lineKey(event.key)];
      if (step) {
        event.preventDefault();
        const span = event.shiftKey ? (resizable ? resizeSpan(held.span, ...step) : held.span) : moveSpan(held.span, ...step);
        if (!days.includes(span.from.day)) setDay(span.from.day);
        setHeld({ ...held, span });
        setSaid(spanText(span));
      } else if (event.key === " " || event.key === "Enter") {
        event.preventDefault();
        drop(held);
      } else if (event.key === "Escape" || event.key === "Tab") {
        if (event.key === "Escape") event.preventDefault();
        setHeld(null);
        setSaid(t("{title} stays where it was.", { title: item.title }));
      }
      return;
    }
    if (event.key === "Enter") {
      event.preventDefault();
      setCard({ event: item, anchor: event.currentTarget.getBoundingClientRect() });
    } else if (event.key === " ") {
      event.preventDefault();
      if (!movable) return;
      setHeld({ kind: "move", by: "keyboard", event: item, span: item });
      setSaid(`Lifted ${item.title}. Arrow keys move it${resizable ? t(", with Shift they change its length") : ""}; Space drops it, Escape cancels.`);
    }
  };
  // a move may draw the record elsewhere: the focus goes along
  const lifted = held?.by === "keyboard" ? held.event?.id : undefined;
  useLayoutEffect(() => {
    if (lifted !== undefined) root?.querySelector<HTMLElement>(`[data-event="${lifted}"]`)?.focus();
  });

  useEffect(() => {
    if (held?.by !== "pointer") return;
    document.documentElement.classList.add("md-dragging");
    return () => document.documentElement.classList.remove("md-dragging");
  }, [held?.by]);

  if (!setup) return <div className="md-error" role="alert">{t("You may not read the date this calendar is about.")}</div>;
  if (query.error) return <div className="md-error" role="alert">{(query.error as Error).message}</div>;
  if (!query.data) return <ViewSkeleton kind="calendar" />;

  const tone = (event: CalendarEvent) => toneFor(fields, setup.color, setup.color ? event.record[setup.color] : null);
  const mark = (event: CalendarEvent, hours = false) => ({
    "data-event": event.id,
    role: "button",
    tabIndex: 0,
    "aria-roledescription": movable ? t("movable record") : undefined,
    "aria-describedby": movable ? "md-calendar-help" : undefined,
    "aria-label": `${event.title}, ${spanText(event)}`,
    className: cx("md-cal-event", tone(event), (event.allDay || lastDay(event) !== event.from.day || hours) && "md-cal-filled", held?.event?.id === event.id && "md-cal-held"),
    onKeyDown: (e: KeyboardEvent) => onKeyDown(e, event),
    onClick: (e: React.MouseEvent) => {
      if (!dragged.current) setCard({ event, anchor: e.currentTarget.getBoundingClientRect() });
    },
  });
  const showDay = (of: string) => {
    setDay(of);
    setMode("day");
  };
  const drawn = held && !held.event ? held.span : draft?.span;
  const shared = { days, day, today, events, mark, showDay, resizable, draft: drawn, timed: setup.timed };
  const more = query.data.length > query.data.records.length;
  const create = async (values: Record<string, unknown>, name: string) => {
    await call(model, "create", { args: [{ ...values, [props.recName as string]: name }], context });
    await client.invalidateQueries({ queryKey: ["records", model] });
    setDraft(null);
    setSaid(t("Created {name}.", { name }));
  };
  const quick = props.recName && fields[props.recName] && arch.attrs.quick_create !== false;
  const picks = filters.length ? <Filters names={filters.map((node) => node.attrs.name as string)} color={setup.color} fields={fields} events={all} hidden={hidden} onChange={setHidden} /> : null;
  const modes = phone ? PHONE_MODES.filter((one) => setup.timed || one.value !== "day") : setup.timed ? MODES : MODES.slice(0, 2);

  return (
    <div className={cx("md-cal", `md-cal-in-${mode}`)} ref={setRoot} aria-busy={query.isFetching}>
      <div className="md-cal-head">
        <h2 aria-live="polite">{phone && mode === "day" ? format({ weekday: "long", month: "long", day: "numeric" })(day) : titleOf(mode, days, day)}</h2>
        {phone && picks ? (
          <Dialog
            variant="bottom"
            title={t("Shown on the calendar")}
            trigger={
              <button type="button" className="md-icon-button" aria-label={t("Who and what is shown")}>
                <FilterIcon />
              </button>
            }
          >
            {picks}
          </Dialog>
        ) : null}
        <span className="md-cal-turn">
          <IconButton label={mode === "agenda" ? t("Earlier") : t("Previous {mode}", { mode })} icon={ChevronLeftIcon} onClick={() => setDay(turn(mode, day, -1))} />
          <Button onClick={() => setDay(today)}>{t("Today")}</Button>
          <IconButton label={mode === "agenda" ? t("Later") : t("Next {mode}", { mode })} icon={ChevronRightIcon} onClick={() => setDay(turn(mode, day, 1))} />
        </span>
        {phone ? (
          <Menu
            label={t("Show")}
            trigger={
              <button type="button" className="md-view-pick" aria-label={`Show: ${modes.find((one) => one.value === mode)?.label}`}>
                {modes.find((one) => one.value === mode)?.label}
                <ChevronDownIcon size={18} />
              </button>
            }
            entries={[{ type: "radio", value: mode, options: modes, onChange: (next) => setMode(next as Mode) }]}
          />
        ) : (
          <SegmentedControl label={t("Show")} value={mode} options={modes} onChange={setMode} />
        )}
      </div>
      {phone ? null : picks}
      {week ? <WeekStrip days={week} day={day} today={today} events={events} onDay={setDay} /> : null}
      {more ? <p className="md-cal-note" role="status">{t("Only the first {count} of {total} records show. Filter them to see the others.", { count: query.data.records.length, total: query.data.length })}</p> : null}
      {/* eslint-disable-next-line jsx-a11y/click-events-have-key-events -- each day has a button for the keyboard */}
      <div onClick={onFree} {...swipe}>
        {mode === "agenda" ? (
          <Agenda days={days} today={today} events={events} mark={mark} showDay={setup.timed ? showDay : undefined} />
        ) : mode === "month" || !setup.timed ? (
          <Month {...shared} onAdd={creatable ? (of, anchor) => setDraft({ span: spanAt({ day: of, minute: null }), anchor }) : undefined} />
        ) : (
          <Hours {...shared} />
        )}
      </div>
      <p id="md-calendar-help" className="md-visually-hidden">
        {t("Enter shows the record; Space lifts it to move it with the arrow keys.")}
      </p>
      <p className="md-visually-hidden" aria-live="assertive">
        {said}
      </p>
      {card ? (
        <Card anchor={card.anchor} onClose={() => setCard(null)} title={card.event.title} when={spanText(card.event)}>
          <dl className="md-cal-fields">
            {arch.children.map((node, i) => {
              const { record } = card.event;
              const scope = { values: normalize(record), context, uid: session.uid, today };
              const value = record[node.attrs.name];
              const info = fields[node.attrs.name];
              if (!info || evalFlag(node.attrs.invisible, scope) || value === null || value === false || value === "" || (Array.isArray(value) && !value.length)) return null;
              return (
                <div key={i} data-name={node.attrs.name}>
                  <dt>{node.attrs.string ?? info.string}</dt>
                  <dd>
                    <Field node={node} model={model} id={record.id} values={record} fields={fields} models={models} scope={scope} mode="kanban" readonly />
                  </dd>
                </div>
              );
            })}
          </dl>
          <div className="md-cal-actions">
            <Button variant="primary" onClick={() => onOpen(card.event.id, events.map((one) => one.id))}>
              {t("Open")}
            </Button>
            {access?.unlink !== false && arch.attrs.delete !== false ? (
              <Button
                variant="quiet"
                onClick={async () => {
                  const { event } = card;
                  setCard(null);
                  await confirm({
                    title: t("Delete {title}?", { title: event.title }),
                    confirmLabel: t("Delete"),
                    tone: "danger",
                    action: async () => {
                      await call(model, "unlink", { ids: [event.id], context });
                      await client.invalidateQueries({ queryKey: ["records", model] });
                    },
                  });
                }}
              >
                {t("Delete")}
              </Button>
            ) : null}
          </div>
        </Card>
      ) : null}
      {draft ? (
        quick ? (
          <Card anchor={draft.anchor} onClose={() => setDraft(null)} title={t("New")} when={spanText(draft.span)}>
            <QuickCreate
              label={fields[props.recName as string].string}
              onCreate={(name) => create(spanValues(setup, draft.span), name)}
              onForm={(name) => onNew({ ...spanValues(setup, draft.span), ...(name ? { [props.recName as string]: name } : {}) })}
            />
          </Card>
        ) : (
          <OpenForm open={() => onNew(spanValues(setup, draft.span))} />
        )
      ) : null}
    </div>
  );
}

/** Without quick create, a place chosen opens the form at once. */
function OpenForm({ open }: { open: () => void }) {
  useEffect(() => {
    open();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return null;
}

/** The week above a phone's day: the day shown, and which others have records. */
function WeekStrip({ days, day, today, events, onDay }: { days: string[]; day: string; today: string; events: CalendarEvent[]; onDay: (day: string) => void }) {
  const weekday = format({ weekday: "narrow" });
  const full = format({ weekday: "long", month: "long", day: "numeric" });
  return (
    <div className="md-cal-strip" role="group" aria-label={t("Days")}>
      {days.map((one) => {
        const count = events.filter((event) => event.from.day <= one && lastDay(event) >= one).length;
        return (
          <button key={one} type="button" aria-label={`${full(one)}: ${plural(count, "1 record", "{count} records")}`} aria-current={one === day ? "date" : undefined} data-today={one === today || undefined} onClick={() => onDay(one)}>
            <span aria-hidden="true">{weekday(one)}</span>
            <b>{fromDay(one).getDate()}</b>
            <i data-none={!count || undefined} />
          </button>
        );
      })}
    </div>
  );
}

/** The days that have records, one under the other. */
function Agenda({ days, today, events, mark, showDay }: Pick<Grid, "days" | "today" | "events" | "mark"> & { showDay?: (day: string) => void }) {
  const full = format({ weekday: "long", month: "long", day: "numeric" });
  const groups = days.flatMap((day) => {
    const own = events.filter((event) => event.from.day <= day && lastDay(event) >= day).sort((a, b) => Number(b.allDay) - Number(a.allDay) || between(b.from, a.from) || a.id - b.id);
    return own.length ? [{ day, own }] : [];
  });
  if (!groups.length) return <p className="md-cal-none">{t("Nothing in these four weeks.")}</p>;
  return (
    <div className="md-cal-agenda">
      {groups.map(({ day, own }) => (
        <section key={day} aria-label={full(day)}>
          <h3>{showDay ? <button type="button" onClick={() => showDay(day)}>{day === today ? t("Today, {day}", { day: full(day) }) : full(day)}</button> : day === today ? t("Today, {day}", { day: full(day) }) : full(day)}</h3>
          {own.map((event) => {
            const { className, ...rest } = mark(event);
            return (
              <div key={event.id} {...rest} className={cx(className, "md-cal-entry")}>
                <span className="md-cal-time">{event.allDay || event.from.day < day ? t("All day") : formatTime(clock(event.from.minute))}</span>
                <span className="md-cal-title">{event.title}</span>
              </div>
            );
          })}
        </section>
      ))}
    </div>
  );
}

/** A small card beside a record, or beside the place of a new one. */
function Card({ anchor, onClose, title, when, children }: { anchor: DOMRect; onClose: () => void; title: string; when: string; children: React.ReactNode }) {
  const at = useRef({ getBoundingClientRect: () => anchor });
  at.current = { getBoundingClientRect: () => anchor };
  if (usePhone())
    return (
      <Dialog open onOpenChange={(open) => !open && onClose()} variant="bottom" title={title} description={when}>
        {children}
      </Dialog>
    );
  return (
    <Popover.Root open onOpenChange={(open) => !open && onClose()}>
      <Popover.Anchor virtualRef={at} />
      <Popover.Portal>
        <Popover.Content className="md-glass md-glass-float md-floating md-cal-card" side="bottom" align="start" sideOffset={6} collisionPadding={10} aria-label={title}>
          <header>
            <h3>{title}</h3>
            <Popover.Close asChild>
              <IconButton label={t("Close")} icon={CloseIcon} />
            </Popover.Close>
          </header>
          <p className="md-cal-when">{when}</p>
          {children}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

/** The people, kinds … of the records shown, to hide some: those of the colour carry it. */
function Filters({ names, color, fields, events, hidden, onChange }: { names: string[]; color: string | null; fields: Fields; events: CalendarEvent[]; hidden: string[]; onChange: (hidden: string[]) => void }) {
  return (
    <div className="md-cal-filters">
      {names.map((name) => {
        const found = new Map<string, { label: string; value: unknown }>();
        for (const event of events) {
          const value = event.record[name];
          for (const { key, label } of choicesOf(fields, name, value)) {
            if (!found.has(key)) found.set(key, { label, value: Array.isArray(value) ? value.find((one) => String(one?.id) === key) : value });
          }
        }
        const place = (key: string) => fields[name].selection?.findIndex(([one]) => one === key) ?? 0;
        const choices = [...found].sort(([x, a], [y, b]) => place(x) - place(y) || a.label.localeCompare(b.label));
        if (!choices.length) return null;
        const own = choices.map(([key]) => `${name}:${key}`);
        const away = own.filter((key) => hidden.includes(key));
        const others = hidden.filter((key) => !own.includes(key));
        const toggle = (key: string) => onChange(hidden.includes(key) ? hidden.filter((one) => one !== key) : [...hidden, key]);
        return (
          <div key={name} className="md-axis" role="group" aria-label={fields[name].string}>
            <span className="md-axis-label">{fields[name].string}</span>
            {choices.slice(0, 8).map(([key, { label, value }]) => (
              <button key={key} type="button" className={cx("md-axis-chip", name === color && toneFor(fields, name, value))} aria-pressed={!hidden.includes(`${name}:${key}`)} onClick={() => toggle(`${name}:${key}`)}>
                {name === color ? <span className="md-chart-key" aria-hidden="true" /> : null}
                {label}
              </button>
            ))}
            {choices.length > 8 ? (
              <Menu
                align="start"
                label={fields[name].string}
                className="md-axis-fields"
                entries={choices.slice(8).map(([key, { label }]) => ({ type: "check", label, checked: !hidden.includes(`${name}:${key}`), onChange: () => toggle(`${name}:${key}`) }))}
                trigger={
                  <button type="button" className="md-axis-chip" aria-haspopup="menu">
                    {choices.length - 8} {t("more")} <ChevronDownIcon size={14} />
                  </button>
                }
              />
            ) : null}
            {choices.length > 1 ? (
              <Button variant="link" size="sm" onClick={() => onChange(away.length ? others : [...others, ...own])}>
                {away.length ? t("All") : t("None")}
              </Button>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}

interface Grid {
  days: string[];
  day: string;
  today: string;
  events: CalendarEvent[];
  mark: (event: CalendarEvent, hours?: boolean) => Record<string, any>;
  showDay: (day: string) => void;
  resizable: boolean;
  /** Where a new record is being made. */
  draft?: Span;
  timed: boolean;
}

const asEvent = (span: Span): CalendarEvent => ({ ...span, id: 0, title: t("New"), record: {} });

/** Rows of days with bars over them. */
function Bars({ days, bars, mark, resizable }: Pick<Grid, "days" | "mark" | "resizable"> & { bars: Bar[] }) {
  return (
    <div className="md-cal-bars" style={{ "--md-columns": days.length } as CSSProperties}>
      {bars.map(({ event, column, span, lane, before, after }) => {
        const place = { gridColumn: `${column + 1} / span ${span}`, gridRow: lane + 1 };
        if (event.id === 0) return <div key="draft" className="md-cal-event md-cal-filled md-cal-draft md-tone-1" style={place}><span className="md-cal-title">{t("New")}</span></div>;
        const single = !event.allDay && span === 1 && !before && !after;
        return (
          <div key={event.id} {...mark(event)} style={place} data-before={before || undefined} data-after={after || undefined}>
            {single ? <span className="md-cal-dot" aria-hidden="true" /> : null}
            {single ? <span className="md-cal-time">{formatTime(clock(event.from.minute))}</span> : null}
            <span className="md-cal-title">{event.title}</span>
            {resizable && event.allDay && !after ? <span className="md-cal-end" data-resize="" aria-hidden="true" /> : null}
          </div>
        );
      })}
    </div>
  );
}

function Month(props: Grid & { onAdd?: (day: string, anchor: DOMRect) => void }) {
  const { days, day, today, events, showDay, onAdd, draft } = props;
  const frame = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState(3);
  const count = days.length / 7;
  useLayoutEffect(() => {
    const element = frame.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const measure = () => {
      const week = element.querySelector<HTMLElement>(".md-cal-week");
      if (week?.clientHeight) setRoom(Math.max(2, Math.floor((week.clientHeight - 34) / 26)));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [count]);
  const weekday = format({ weekday: "short" });
  const full = format({ weekday: "long", month: "long", day: "numeric" });
  const month = day.slice(0, 7);
  const weeks = Array.from({ length: count }, (_, i) => days.slice(i * 7, i * 7 + 7));
  return (
    <div className="md-cal-grid" ref={frame}>
      <div className="md-cal-weekdays" aria-hidden="true">
        {days.slice(0, 7).map((one) => (
          <span key={one}>{weekday(one)}</span>
        ))}
      </div>
      {weeks.map((week) => {
        const counts = week.map((one) => events.filter((event) => event.from.day <= one && lastDay(event) >= one).length);
        const { shown, under } = fitBars(weekBars(draft ? [...events, asEvent(draft)] : events, week), 7, room);
        return (
          <div key={week[0]} className="md-cal-week">
            {week.map((one, i) => {
              return (
                <div key={one} className="md-cal-day" data-day={one} data-outside={(count > 1 && !one.startsWith(month)) || undefined} data-today={one === today || undefined} role="group" aria-label={full(one)}>
                  <button type="button" className="md-cal-number" aria-label={`${full(one)}: ${plural(counts[i], "1 record", "{count} records")}`} aria-current={one === today ? "date" : undefined} disabled={!props.timed} onClick={() => showDay(one)}>
                    {fromDay(one).getDate()}
                  </button>
                  {onAdd ? (
                    <button type="button" className="md-cal-add" aria-label={t("New on {day}", { day: full(one) })} onClick={(event) => onAdd(one, event.currentTarget.getBoundingClientRect())}>
                      <PlusIcon size={15} />
                    </button>
                  ) : null}
                  {under[i] ? (
                    <button type="button" className="md-cal-more" disabled={!props.timed} onClick={() => showDay(one)}>
                      {t("{count} more", { count: under[i] })}</button>
                  ) : null}
                </div>
              );
            })}
            <Bars {...props} days={week} bars={shown} />
          </div>
        );
      })}
    </div>
  );
}

function Hours(props: Grid) {
  const { days, today, events, mark, showDay, resizable, draft } = props;
  const scroller = useRef<HTMLDivElement>(null);
  const whole = events.filter((event) => event.allDay);
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 60_000);
    return () => window.clearInterval(timer);
  }, []);
  // the working hours show first
  useLayoutEffect(() => {
    if (scroller.current) scroller.current.scrollTop = 7 * HOUR;
  }, []);
  const weekday = format({ weekday: "short" });
  const full = format({ weekday: "long", month: "long", day: "numeric" });
  const bars = weekBars(draft?.allDay ? [...whole, asEvent(draft)] : whole, days);
  const lanes = Math.max(1, ...bars.map((bar) => bar.lane + 1));
  const style = { "--md-columns": days.length, "--md-hour": `${HOUR}px`, "--md-lanes": lanes } as CSSProperties;
  return (
    <div className="md-cal-hours" ref={scroller} style={style}>
      <div className="md-cal-top">
        <span />
        {days.map((one) => (
          <button key={one} type="button" className="md-cal-column" data-today={one === today || undefined} aria-label={full(one)} aria-current={one === today ? "date" : undefined} onClick={() => showDay(one)}>
            {weekday(one)} <b>{fromDay(one).getDate()}</b>
          </button>
        ))}
        <span className="md-cal-gutter">{t("All day")}</span>
        <div className="md-cal-whole">
          {days.map((one) => (
            <div key={one} data-day={one} role="group" aria-label={t("{day}, all day", { day: full(one) })} />
          ))}
          <Bars {...props} bars={bars} />
        </div>
      </div>
      <div className="md-cal-body">
        <div className="md-cal-clock" aria-hidden="true">
          {Array.from({ length: 23 }, (_, i) => (
            <span key={i} style={{ top: (i + 1) * HOUR }}>
              {formatTime(clock((i + 1) * 60))}
            </span>
          ))}
        </div>
        {days.map((one) => (
          <div key={one} className="md-cal-lane" data-day={one} data-hours="" data-today={one === today || undefined} role="group" aria-label={full(one)}>
            {dayBlocks(draft && !draft.allDay ? [...events, asEvent(draft)] : events, one).map(({ event, top, bottom, left, width }) => {
              const place = {
                top: `${(top / DAY) * 100}%`,
                height: `calc(${((bottom - top) / DAY) * 100}% - 2px)`,
                insetInlineStart: `calc(${left * 100}% + 1px)`,
                width: `calc(${width * 100}% - 3px)`,
              };
              const short = bottom - top < 45;
              if (event.id === 0) return <div key="draft" className="md-cal-event md-cal-filled md-cal-draft md-tone-1" style={place}><span className="md-cal-title">{t("New")}</span></div>;
              return (
                <div key={event.id} {...mark(event, true)} style={place} data-short={short || undefined}>
                  <span className="md-cal-title">{event.title}</span>
                  <span className="md-cal-time">{formatTime(clock(event.from.minute))}</span>
                  {resizable && event.to.day <= one ? <span className="md-cal-end" data-resize="" aria-hidden="true" /> : null}
                </div>
              );
            })}
            {one === today ? <span className="md-cal-now" style={{ top: `${((now.getHours() * 60 + now.getMinutes()) / DAY) * 100}%` }} aria-hidden="true" /> : null}
          </div>
        ))}
      </div>
    </div>
  );
}
