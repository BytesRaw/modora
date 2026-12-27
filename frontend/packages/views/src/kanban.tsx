// SPDX-License-Identifier: Apache-2.0
/** The kanban view interpreter: cards from the view's nodes, in columns when grouped. A card
 * moves to another column by mouse (drag), by touch (press and hold, then drag) and by
 * keyboard (Space lifts it, the arrow keys choose the column, Space drops, Escape cancels);
 * the lifted card follows the pointer and the target column is marked. A phone shows one column at
 * a time, the names of all above it, and moves cards from their menu too. */

import { type Access, type ArchNode, call, type Fields, today, useKeptScroll, useSession, useUserSetting } from "@modora/core";
import { evalFlag, type Scope } from "@modora/expr";
import { formatNumber, normalize } from "@modora/fields";
import { Button, ChevronLeftIcon, ChevronRightIcon, cx, Menu, MoreIcon, PlusIcon, SkeletonCards, toneForState, usePhone, useToast } from "@modora/ui";
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createContext,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { readSpec } from "./arch";
import { Field } from "./field";
import { boardColumns, type BoardColumn, columnKey } from "./kanban-data";
import { QuickCreate } from "./quick-create";
import { useRunning } from "./running";

type Values = Record<string, any>;

export interface KanbanViewProps {
  model: string;
  arch: ArchNode;
  fields: Fields;
  models: Record<string, Fields>;
  domain: unknown[];
  context: Record<string, unknown>;
  /** What the user may do with the model's records: without it, everything. */
  access?: Access;
  groupBy: string[];
  /** The view's id: the columns the user folded are kept for it. */
  viewId?: number | null;
  /** The field a typed name goes to: cards are made in place. */
  recName?: string | null;
  onOpen: (id: number, ids: number[]) => void;
  /** Opens the form of a new record with these values. */
  onNew?: (values: Values) => void;
  /** Phones: what a new record of the column on the screen starts with. */
  onColumn?: (values: Values | null) => void;
}

/** A button of a card: it calls its method on the card's record, once at a time. */
function CardButton({ node, record, props }: { node: ArchNode; record: Values; props: KanbanViewProps }) {
  const client = useQueryClient();
  const toast = useToast();
  const { running, run } = useRunning<ArchNode>();
  const press = async () => {
    if (node.attrs.type === "action") return;
    try {
      await call(props.model, node.attrs.name, { ids: [record.id], context: props.context });
      await client.invalidateQueries({ queryKey: ["records", props.model] });
    } catch (err) {
      toast.show({ message: err instanceof Error ? err.message : String(err), tone: "danger" });
    }
  };
  return (
    <Button
      size="sm"
      variant={/\bbtn-primary\b|\bmd-primary\b/.test(node.attrs.class ?? "") ? "primary" : "plain"}
      className={node.attrs.class}
      loading={running !== null}
      onPointerDown={(event) => event.stopPropagation()}
      onClick={(event) => {
        event.stopPropagation();
        void run(node, press);
      }}
    >
      {node.attrs.string ?? node.attrs.name}
    </Button>
  );
}

function Card({ record, props, scope }: { record: Values; props: KanbanViewProps; scope: Scope }) {
  return <CardLayout {...props} record={record} scope={scope} button={(node, key) => <CardButton key={key} node={node} record={record} props={props} />} />;
}

/** What a card shows of a record: the layout of a kanban view. */
export function CardLayout(props: { model: string; arch: ArchNode; fields: Fields; models: Record<string, Fields>; record: Values; scope: Scope; button: (node: ArchNode, key: number) => ReactNode }) {
  const { record, scope } = props;
  const render = (node: ArchNode, key: number): ReactNode => {
    if (evalFlag(node.attrs.invisible, scope)) return null;
    if (node.tag === "field") {
      if (node.attrs.widget === "handle") return null; // it makes the lines movable
      return (
        <div key={key} className="md-card-field" data-name={node.attrs.name}>
          <Field node={node} model={props.model} id={record.id} values={record} fields={props.fields} models={props.models} scope={scope} mode="kanban" readonly />
        </div>
      );
    }
    if (node.tag === "button") {
      return props.button(node, key);
    }
    if (node.tag === "separator") return <hr key={key} />;
    return (
      <div key={key} className={node.attrs.class}>
        {node.children.map(render)}
      </div>
    );
  };
  return <>{props.arch.children.map(render)}</>;
}

// ------------------------------------------------------------------ moving cards

interface Lifted {
  record: Values;
  scope: Scope;
  from: number;
  over: number | null;
  by: "pointer" | "keyboard";
  /** Where the lifted card is drawn (pointer), and where it was taken. */
  x: number;
  y: number;
  dx: number;
  dy: number;
  width: number;
}

interface Board {
  movable: boolean;
  lifted: Lifted | null;
  lift: (lifted: Lifted) => void;
  /** Pointer moves: the card follows, the column under it is marked. */
  follow: (x: number, y: number) => void;
  /** Keyboard: one column to the left (-1) or right (+1). */
  step: (delta: number) => void;
  drop: () => void;
  cancel: () => void;
  /** The names of the columns, and moving a card straight to one of them. */
  names: string[];
  move: (record: Values, from: number, to: number) => void;
}

const BoardContext = createContext<Board | null>(null);

/** The column under a point (the lifted card itself lets the pointer through). */
function columnAt(x: number, y: number): number | null {
  for (const element of document.elementsFromPoint(x, y)) {
    const column = (element as HTMLElement).closest?.("[data-column]");
    if (column) return Number((column as HTMLElement).dataset.column);
  }
  return null;
}

const nameOf = (record: Values) => String(record.display_name ?? record.name ?? `#${record.id}`);

/** How near the edge of the board a held card scrolls it, in pixels. */
const EDGE = 56;
/** The speed at the very edge, in pixels a second. */
const SCROLL_SPEED = 1100;

/** Long enough that a swipe still scrolls the board on a touch screen. */
const HOLD_MS = 350;
const SLOP = 6;

function useCardMoves(record: Values, scope: Scope, column: number | undefined, onOpen: () => void) {
  const board = useContext(BoardContext);
  const element = useRef<HTMLElement>(null);
  const moved = useRef(false);
  const enabled = Boolean(board?.movable) && column !== undefined;
  const lifted = board?.lifted?.record.id === record.id ? (board?.lifted ?? null) : null;
  const boardRef = useRef(board);
  boardRef.current = board;

  const liftAt = useCallback(
    (x: number, y: number) => {
      const card = element.current;
      if (!card || column === undefined) return;
      const rect = card.getBoundingClientRect();
      moved.current = true;
      boardRef.current?.lift({
        record,
        scope,
        from: column,
        over: column,
        by: "pointer",
        x,
        y,
        dx: x - rect.left,
        dy: y - rect.top,
        width: rect.width,
      });
    },
    [record, scope, column],
  );
  // the touch listeners live as long as the card: they read the latest liftAt from here
  const liftRef = useRef(liftAt);
  liftRef.current = liftAt;

  // the mouse (and pen): drag once the pointer has moved a few pixels
  const onPointerDown = (event: PointerEvent<HTMLElement>) => {
    if (!enabled || event.button !== 0 || event.pointerType === "touch") return;
    moved.current = false;
    const startX = event.clientX;
    const startY = event.clientY;
    let started = false;
    const move = (e: globalThis.PointerEvent) => {
      if (!started) {
        if (Math.hypot(e.clientX - startX, e.clientY - startY) < SLOP) return;
        started = true;
        liftAt(startX, startY);
      }
      e.preventDefault();
      boardRef.current?.follow(e.clientX, e.clientY);
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", cancel);
      if (started) boardRef.current?.drop();
    };
    const cancel = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", cancel);
      if (started) boardRef.current?.cancel();
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", cancel);
  };

  // touch: press and hold lifts the card; moving before that scrolls as usual
  useEffect(() => {
    const card = element.current;
    if (!card || !enabled) return;
    let timer = 0;
    let holding = false;
    let start: { x: number; y: number } | null = null;
    const onStart = (event: TouchEvent) => {
      if (event.touches.length !== 1 || (event.target as Element).closest("button, a")) return;
      const touch = event.touches[0];
      start = { x: touch.clientX, y: touch.clientY };
      holding = false;
      moved.current = false;
      timer = window.setTimeout(() => {
        if (!start) return;
        holding = true;
        liftRef.current(start.x, start.y);
        navigator.vibrate?.(10);
      }, HOLD_MS);
    };
    const onMove = (event: TouchEvent) => {
      const touch = event.touches[0];
      if (!touch || !start) return;
      if (!holding) {
        if (Math.hypot(touch.clientX - start.x, touch.clientY - start.y) > SLOP) {
          window.clearTimeout(timer);
          start = null;
        }
        return;
      }
      event.preventDefault(); // the board does not scroll under a lifted card
      boardRef.current?.follow(touch.clientX, touch.clientY);
    };
    const onEnd = (event: TouchEvent) => {
      window.clearTimeout(timer);
      start = null;
      if (holding) {
        holding = false;
        event.preventDefault(); // no click: the card was moved, not opened
        if (event.type === "touchcancel") boardRef.current?.cancel();
        else boardRef.current?.drop();
      }
    };
    card.addEventListener("touchstart", onStart, { passive: true });
    card.addEventListener("touchmove", onMove, { passive: false });
    card.addEventListener("touchend", onEnd);
    card.addEventListener("touchcancel", onEnd);
    return () => {
      window.clearTimeout(timer);
      card.removeEventListener("touchstart", onStart);
      card.removeEventListener("touchmove", onMove);
      card.removeEventListener("touchend", onEnd);
      card.removeEventListener("touchcancel", onEnd);
    };
  }, [enabled]);

  // the keyboard: Space lifts, arrows choose the column, Space or Enter drops, Escape cancels
  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.target !== event.currentTarget) return;
    if (lifted?.by === "keyboard") {
      const keys: Record<string, () => void> = {
        ArrowLeft: () => board?.step(-1),
        ArrowRight: () => board?.step(1),
        ArrowUp: () => board?.step(-1),
        ArrowDown: () => board?.step(1),
        " ": () => board?.drop(),
        Enter: () => board?.drop(),
        Escape: () => board?.cancel(),
        Tab: () => board?.cancel(),
      };
      const action = keys[event.key];
      if (action) {
        if (event.key !== "Tab") event.preventDefault();
        action();
      }
      return;
    }
    if (event.key === "Enter") {
      event.preventDefault();
      onOpen();
    } else if (event.key === " " && enabled && column !== undefined) {
      event.preventDefault();
      const rect = event.currentTarget.getBoundingClientRect();
      board?.lift({ record, scope, from: column, over: column, by: "keyboard", x: rect.left, y: rect.top, dx: 0, dy: 0, width: rect.width });
    }
  };

  const onClick = () => {
    if (moved.current) {
      moved.current = false;
      return;
    }
    onOpen();
  };
  return { element, lifted, enabled, onPointerDown, onKeyDown, onClick };
}

function CardShell({
  record,
  props,
  scope,
  column,
  onOpen,
}: {
  record: Values;
  props: KanbanViewProps;
  scope: Scope;
  column?: number;
  onOpen: () => void;
}) {
  const moves = useCardMoves(record, scope, column, onOpen);
  const board = useContext(BoardContext);
  const phone = usePhone();
  const menu =
    phone && board && moves.enabled && column !== undefined ? (
      // what is pressed in it is not a press on the card
      <span className="md-card-menu" onClick={(event) => event.stopPropagation()} onPointerDown={(event) => event.stopPropagation()}>
        <Menu
          label={nameOf(record)}
          trigger={
            <button type="button" className="md-icon-button" aria-label={`Actions of ${nameOf(record)}`}>
              <MoreIcon />
            </button>
          }
          entries={[
            { label: "Open", onSelect: onOpen },
            {
              type: "radio",
              label: "Move to",
              value: String(column),
              options: board.names.map((label, i) => ({ value: String(i), label })),
              onChange: (to) => board.move(record, column, Number(to)),
            },
          ]}
        />
      </span>
    ) : null;
  return (
    <article
      ref={moves.element}
      className={cx("md-card", moves.lifted?.by === "pointer" && "md-card-placeholder", moves.lifted?.by === "keyboard" && "md-card-lifted")}
      data-id={record.id}
      tabIndex={0}
      aria-roledescription={moves.enabled ? "movable card" : "card"}
      aria-label={nameOf(record)}
      aria-describedby={moves.enabled ? "md-kanban-help" : undefined}
      onPointerDown={moves.onPointerDown}
      onKeyDown={moves.onKeyDown}
      onClick={moves.onClick}
    >
      <Card record={record} props={props} scope={scope} />
      {menu}
    </article>
  );
}

const NONE: Values[] = [];

/** What a card shows, and how many come at a time. */
function useCardSpec({ arch, fields, models }: KanbanViewProps) {
  const spec = useMemo(() => {
    const read = readSpec(arch, fields, models);
    // the card's name, for screen readers
    return "display_name" in read || !fields.display_name ? read : { ...read, display_name: {} };
  }, [arch, fields, models]);
  return { spec, limit: Number(arch.attrs.limit ?? 40) };
}

/** The cards of a column (or of the whole board), a page at a time. `count`: how many there
 * are, when the caller knows: no page asks again. `first`: the first page, when it came with
 * the board. */
function Cards({ props, domain, column, count, first }: { props: KanbanViewProps; domain: unknown[]; column?: number; count?: number; first?: Values[] }) {
  const { model, arch, context, onOpen } = props;
  const session = useSession();
  const { spec, limit } = useCardSpec(props);
  const [more, setMore] = useState(false);
  const before = first ? 1 : 0;
  const query = useInfiniteQuery({
    enabled: !first || more,
    queryKey: ["records", model, "kanban", domain, spec, context, limit, before],
    initialPageParam: before * limit,
    queryFn: ({ pageParam: offset }) =>
      call<{ length: number; records: Values[] }>(model, "search_read_spec", {
        args: [spec],
        kwargs: { domain, limit, offset, order: arch.attrs.default_order ?? null, count_limit: count === undefined ? 10000 : 0 },
        context,
      }),
    getNextPageParam: (_last, pages) => (before + pages.length) * limit,
  });
  // a card that moved between two pages while they loaded is shown once
  const records = useMemo(() => {
    const seen = new Map<number, Values>();
    for (const record of first ?? []) seen.set(record.id, record);
    for (const page of query.data?.pages ?? []) for (const record of page.records) seen.set(record.id, record);
    return [...seen.values()];
  }, [first, query.data]);
  const total = count ?? query.data?.pages[0]?.length ?? 0;
  const full = (query.data?.pages.at(-1)?.records ?? first ?? []).length < limit;
  const rest = full ? 0 : Math.max(0, total - records.length);
  return (
    <div className="md-cards">
      {records.map((record) => (
        <CardShell
          key={record.id}
          record={record}
          props={props}
          column={column}
          scope={{ values: normalize(record), context, uid: session.uid, today: today(session.tz) }}
          onOpen={() => onOpen(record.id, records.map((r) => r.id))}
        />
      ))}
      {query.isLoading && !first ? <SkeletonCards count={column === undefined ? 8 : 3} /> : null}
      {!query.isLoading && records.length === 0 ? <p className="md-empty">No records</p> : null}
      {rest > 0 ? (
        <Button variant="quiet" className="md-more" loading={query.isFetchingNextPage || (more && query.isLoading)} onClick={() => (first && !more ? setMore(true) : query.fetchNextPage())}>
          Show {Math.min(rest, limit)} more of {rest.toLocaleString()}
        </Button>
      ) : null}
    </div>
  );
}

export function KanbanView(props: KanbanViewProps) {
  const { model, fields, domain, context } = props;
  const groupBy = props.groupBy[0] ?? (props.arch.attrs.default_group_by as string | undefined);
  const client = useQueryClient();
  const toast = useToast();
  const [lifted, setLifted] = useState<Lifted | null>(null);
  const [said, setSaid] = useState("");
  const liftedRef = useRef(lifted);
  liftedRef.current = lifted;
  const name = groupBy?.split(":")[0] ?? "";
  const field = fields[name];
  const progress = (props.arch.attrs.progress as string | undefined) === name ? undefined : (props.arch.attrs.progress as string | undefined);
  const totals = props.arch.attrs.sum as string | string[] | undefined;
  const sums = useMemo(() => (Array.isArray(totals) ? totals : totals ? [totals] : []), [totals]);
  // the whole board in one request: counts, totals, progress and the first cards
  const levels = progress ? [groupBy, progress] : [groupBy];
  const [folded, setFolded] = useUserSetting<string[]>(`folded:${model}:${props.viewId ?? 0}:${groupBy ?? ""}`, []);
  const { spec, limit } = useCardSpec(props);
  const groups = useQuery({
    enabled: Boolean(groupBy),
    queryKey: ["records", model, "kanban-groups", domain, levels, sums, spec, limit, context],
    queryFn: () =>
      call<{ groups: Values[]; columns: { value: unknown; records: Values[] }[] }>(model, "read_board", {
        args: [spec, domain, levels, ["__count", ...sums.map((name) => `${name}:sum`)]],
        kwargs: { limit, order: props.arch.attrs.default_order ?? null, folded: folded.map((key) => JSON.parse(key)) },
        context,
      }),
  });
  const movable =
    props.access?.write !== false &&
    Boolean(groupBy) && !groupBy?.includes(":") && (field?.type === "many2one" || field?.type === "selection");
  const columns = useMemo(
    () => (groups.data && groupBy ? boardColumns(groups.data.groups, { domain, groupBy, progress, sums, fields }) : []),
    [groups.data, groupBy, fields, domain, progress, sums],
  );
  // the first cards by column; a column unfolded since then reads its own
  const cards = useMemo(() => new Map((groups.data?.columns ?? []).map(({ value, records }) => [columnKey(value), records])), [groups.data]);
  // a card made in a column gets the column's value
  const creatable = props.access?.create !== false && props.arch.attrs.create !== false && props.arch.attrs.quick_create !== false && !field?.readonly && !groupBy?.includes(":") && (field?.type === "many2one" || field?.type === "selection");
  const [making, setMaking] = useState<string | null>(null);
  const valueOf = (column: BoardColumn) => (field?.type === "many2one" ? ((column.value as { id: number } | null)?.id ?? false) : (column.value ?? false));
  const create = async (column: BoardColumn, text: string) => {
    await call(model, "name_create", { args: [text], context: { ...context, [`default_${name}`]: valueOf(column) } });
    setSaid(`Created ${text} in ${column.label}.`);
    await client.invalidateQueries({ queryKey: ["records", model] });
  };
  const columnsRef = useRef(columns);
  columnsRef.current = columns;

  const board = useMemo<Board>(() => {
    const labelOf = (index: number | null) => (index === null ? "" : (columnsRef.current[index]?.label ?? ""));
    const move = async (record: Values, from: number, target: number) => {
      if (target === from || !columnsRef.current[target]) return setSaid(`${nameOf(record)} stays in ${labelOf(from)}.`);
      const value = columnsRef.current[target].value;
      const written = field?.type === "many2one" ? ((value as { id: number } | null)?.id ?? false) : (value ?? false);
      try {
        await call(model, "write", { ids: [record.id], args: [{ [name]: written }], context });
        setSaid(`Moved ${nameOf(record)} to ${labelOf(target)}.`);
      } catch (err) {
        // a record rule, or the model, refuses this card: it goes back and says why
        toast.show({ message: err instanceof Error ? err.message : String(err), tone: "danger" });
        setSaid(`${nameOf(record)} stays in ${labelOf(from)}.`);
      } finally {
        await client.invalidateQueries({ queryKey: ["records", model] });
      }
    };
    return {
      names: columnsRef.current.map((column) => column.label),
      move: async (record, from, to) => {
        await move(record, from, to);
        if (to !== from && columnsRef.current[to]) toast.show({ message: `Moved to ${labelOf(to)}`, tone: "success" });
      },
      movable,
      lifted,
      lift: (next) => {
        setLifted(next);
        setSaid(
          next.by === "keyboard"
            ? `Lifted ${nameOf(next.record)} in ${labelOf(next.from)}. Arrow keys choose the column, Space drops it, Escape cancels.`
            : `Lifted ${nameOf(next.record)}.`,
        );
      },
      follow: (x, y) =>
        setLifted((current) => {
          if (!current) return current;
          const over = columnAt(x, y);
          return { ...current, x, y, over };
        }),
      step: (delta) => {
        const current = liftedRef.current;
        if (!current) return;
        const count = columnsRef.current.length;
        const over = Math.min(count - 1, Math.max(0, (current.over ?? current.from) + delta));
        setLifted({ ...current, over });
        setSaid(`${labelOf(over)}${over === current.from ? " (where it is)" : ""}`);
      },
      cancel: () => {
        const current = liftedRef.current;
        setLifted(null);
        if (current) {
          setSaid(`${nameOf(current.record)} stays in ${labelOf(current.from)}.`);
          if (current.by === "keyboard") focusCard(current.record.id);
        }
      },
      drop: async () => {
        const current = liftedRef.current;
        setLifted(null);
        if (!current) return;
        await move(current.record, current.from, current.over ?? current.from);
        if (current.by === "keyboard") focusCard(current.record.id);
      },
    };
  }, [movable, lifted, client, toast, model, name, field, context, columns]);

  // the keyboard's target column comes into view (phones show one column at a time)
  const keyboardOver = lifted?.by === "keyboard" ? lifted.over : null;
  useEffect(() => {
    if (keyboardOver === null) return;
    const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    document
      .querySelector(`[data-column="${keyboardOver}"]`)
      ?.scrollIntoView({ block: "nearest", inline: "nearest", behavior: reduce ? "auto" : "smooth" });
  }, [keyboardOver]);

  // the page does not select text while a card is dragged
  useEffect(() => {
    if (lifted?.by !== "pointer") return;
    document.documentElement.classList.add("md-dragging");
    return () => document.documentElement.classList.remove("md-dragging");
  }, [lifted?.by]);

  // the place on the board: the stage scrolls down, the columns sideways
  const frame = useRef<HTMLDivElement>(null);

  // a card held near an edge of the board brings the columns beyond it into view
  const dragging = lifted?.by === "pointer";
  useEffect(() => {
    if (!dragging) return;
    let tick = 0;
    let last = performance.now();
    const scroll = (now: number) => {
      // by the time passed, so slow frames do not scroll slowly
      const passed = Math.min(200, Math.max(0, now - last)) / 1000;
      last = now;
      const board = frame.current;
      const card = liftedRef.current;
      if (board && card) {
        const { left, right } = board.getBoundingClientRect();
        const into = card.x > right - EDGE ? card.x - (right - EDGE) : card.x < left + EDGE ? card.x - (left + EDGE) : 0;
        const before = board.scrollLeft;
        if (into) board.scrollLeft += Math.max(-1, Math.min(1, into / EDGE)) * SCROLL_SPEED * passed;
        if (board.scrollLeft !== before) {
          const over = columnAt(card.x, card.y);
          if (over !== card.over) setLifted((current) => current && { ...current, over });
        }
      }
      tick = requestAnimationFrame(scroll);
    };
    tick = requestAnimationFrame(scroll);
    return () => cancelAnimationFrame(tick);
  }, [dragging]);
  // a phone shows one column; swiping, or its name above, goes to another
  const phone = usePhone();
  const [shown, setShown] = useState(0);
  const at = Math.min(shown, Math.max(0, columns.length - 1));
  const tabs = useRef<HTMLDivElement>(null);
  const showColumn = (index: number) => {
    const board = frame.current;
    const column = board?.querySelector<HTMLElement>(`[data-column="${index}"]`);
    if (!board || !column) return;
    const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    board.scrollTo({ left: column.offsetLeft - (board.firstElementChild as HTMLElement).offsetLeft, behavior: reduce ? "auto" : "smooth" });
  };
  const follow = () => {
    const board = frame.current;
    if (phone && board?.clientWidth) setShown(Math.round(board.scrollLeft / board.clientWidth));
  };
  const label = columns[at]?.label;
  useEffect(() => {
    if (!phone || label === undefined) return;
    const tab = tabs.current?.querySelector<HTMLElement>('[aria-current="true"]');
    if (tab && tabs.current) tabs.current.scrollTo({ left: tab.offsetLeft - (tabs.current.clientWidth - tab.clientWidth) / 2, behavior: "smooth" });
  }, [phone, label]);
  const { onColumn } = props;
  const starts = phone && columns[at] && creatable ? valueOf(columns[at]) : undefined;
  useEffect(() => {
    onColumn?.(starts === undefined ? null : { [name]: starts });
    return () => onColumn?.(null);
  }, [onColumn, starts, name]);
  const searched = JSON.stringify([domain, groupBy ?? null]);
  const ready = !groupBy || Boolean(groups.data);
  useKeptScroll("board-down", ready, () => frame.current?.closest<HTMLElement>(".md-main") ?? null, searched);
  useKeptScroll("board-across", ready, () => frame.current, searched);

  const help = (
    <>
      <p id="md-kanban-help" className="md-visually-hidden">
        Press Space to move the card to another column; Enter opens it.
      </p>
      <p className="md-visually-hidden" aria-live="assertive">
        {said}
      </p>
    </>
  );

  if (!groupBy) {
    return (
      <div className="md-kanban" ref={frame}>
        <Cards props={props} domain={domain} />
      </div>
    );
  }
  return (
    <BoardContext.Provider value={board}>
      {phone && columns.length ? (
        <>
          <div ref={tabs} className="md-board-tabs" role="group" aria-label="Columns">
            {columns.map((column, index) => (
              <button key={column.key} type="button" aria-current={index === at} className={lifted && lifted.over === index && lifted.over !== lifted.from ? "md-drop" : undefined} onClick={() => showColumn(index)}>
                {column.label} <b>{column.count}</b>
              </button>
            ))}
          </div>
          <p className="md-visually-hidden" role="status">
            {label}: {columns[at]?.count} records
          </p>
        </>
      ) : null}
      <div ref={frame} className={cx("md-kanban md-kanban-grouped", lifted && "md-kanban-moving")} onScroll={phone ? follow : undefined}>
        {columns.map((column, index) => !phone && folded.includes(column.key) ? (
          <section
            key={column.key}
            className={cx("md-column md-column-folded", lifted && lifted.over === index && lifted.over !== lifted.from && "md-drop")}
            aria-label={column.label}
            data-column={index}
          >
            <button type="button" className="md-column-unfold" aria-expanded={false} title={`Unfold ${column.label}`} onClick={() => setFolded(folded.filter((key) => key !== column.key))}>
              <ChevronRightIcon size={16} />
              <span className="md-group-count">{column.count}</span>
              <span className="md-column-side">{column.label}</span>
            </button>
          </section>
        ) : (
          <section
            key={column.key}
            className={cx("md-column", lifted && lifted.over === index && lifted.over !== lifted.from && "md-drop")}
            aria-label={column.label}
            data-column={index}
          >
            <header className="md-column-head">
              <h3 className="md-column-title">
                <span className="md-column-name">{column.label}</span> <span className="md-group-count">{column.count}</span>
              </h3>
              <button type="button" className="md-icon-button" aria-label={`Fold ${column.label}`} title="Fold" onClick={() => setFolded([...folded, column.key])}>
                <ChevronLeftIcon size={16} />
              </button>
              {creatable && (props.recName || props.onNew) ? (
                <button
                  type="button"
                  className="md-icon-button"
                  aria-label={`New in ${column.label}`}
                  title="New"
                  onClick={() => (props.recName ? setMaking(making === column.key ? null : column.key) : props.onNew?.({ [name]: valueOf(column) }))}
                >
                  <PlusIcon size={18} />
                </button>
              ) : null}
            </header>
            {sums.length ? (
              <p className="md-column-sum">
                {sums.map((name, index) => (
                  <span key={name} title={`Total ${fields[name]?.string ?? name}`}>
                    {index ? <small>{fields[name]?.string ?? name} </small> : null}
                    {formatNumber(column.sums[index], fields[name]?.type === "integer" || sums.length > 1 ? 0 : (fields[name]?.digits?.[1] ?? 2))}
                  </span>
                ))}
              </p>
            ) : null}
            {column.parts.length ? (
              <div className="md-column-bar" role="img" aria-label={`${fields[progress ?? ""]?.string}: ${column.parts.map((part) => `${part.label} ${part.count}`).join(", ")}`}>
                {column.parts.map((part) => (
                  <span key={part.key} className={`md-tone-${toneForState(part.key)}`} style={{ flexGrow: part.count }} title={`${part.label}: ${part.count}`} />
                ))}
              </div>
            ) : null}
            {making === column.key ? (
              <div className="md-card md-quick-card" onKeyDown={(event) => event.key === "Escape" && setMaking(null)}>
                <QuickCreate
                  label={fields[props.recName ?? ""]?.string ?? "Name"}
                  onCreate={(text) => create(column, text)}
                  onForm={(text) => props.onNew?.({ [name]: valueOf(column), ...(text && props.recName ? { [props.recName]: text } : {}) })}
                />
              </div>
            ) : null}
            <Cards props={props} domain={column.domain} column={index} count={column.count} first={column.count ? cards.get(column.key) : NONE} />
          </section>
        ))}
        {help}
      </div>
      {lifted?.by === "pointer" ? (
        <div
          className="md-card md-card-floating"
          aria-hidden="true"
          style={{ left: lifted.x - lifted.dx, top: lifted.y - lifted.dy, width: lifted.width }}
        >
          <Card record={lifted.record} props={props} scope={lifted.scope} />
        </div>
      ) : null}
    </BoardContext.Provider>
  );
}

/** Focus the card for a while: the board may draw it again in its new column a few frames
 * later, and the copy focused first goes away with the focus. Stops when the user moves on. */
function focusCard(id: number, frames = 30) {
  requestAnimationFrame(() => {
    const card = document.querySelector<HTMLElement>(`.md-card[data-id="${id}"]`);
    const active = document.activeElement;
    if (active && active !== document.body && active !== card && !(active as HTMLElement).matches?.(`.md-card[data-id="${id}"]`)) return;
    if (card && active !== card) card.focus();
    if (frames > 1) focusCard(id, frames - 1);
  });
}
