// SPDX-License-Identifier: Apache-2.0
/** The parts of views on a phone (ARCHITECTURE §10.2): what a card shows, choosing by holding,
 * swiping sideways and the days of an agenda. */
import type { ArchNode, Fields } from "@modora/core";
import { useSwipeSideways } from "@modora/ui";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AHEAD, shownDays, turn } from "../src/calendar-data";
import { cardParts, useHold } from "../src/cards";

afterEach(cleanup);

const column = (name: string, widget?: string): ArchNode => ({ tag: "field", attrs: { name, widget }, children: [] });

describe("the card of a record", () => {
  const fields = Object.fromEntries(
    Object.entries({ order: "integer", name: "char", photo: "binary", state: "selection", active: "boolean", a: "char", b: "float", c: "char", d: "char", e: "char" }).map(([name, type]) => [name, { type, string: name }]),
  ) as unknown as Fields;
  const columns = [column("order", "handle"), column("photo"), column("name"), ...["a", "b", "state", "c", "d", "e"].map((name) => column(name))];

  it("starts with the first column, its state, and four columns with a value", () => {
    const parts = cardParts({ name: "x", state: "draft", a: "1", b: 0, c: "", d: "4", e: "5" }, columns, fields);
    expect([...parts]).toEqual([["name", "title"], ["state", "state"], ["a", "line"], ["b", "line"], ["d", "line"], ["e", "line"]]);
  });

  it("leaves out what is empty, a missing title included", () => {
    expect([...cardParts({ name: false, state: false, a: null }, columns, fields)]).toEqual([["name", "title"]]);
    expect(cardParts({}, [], fields).size).toBe(0);
  });
});

describe("holding a card", () => {
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  function Card({ onHold, onOpen }: { onHold: (id: number) => void; onOpen: () => void }) {
    const hold = useHold(true, onHold);
    return (
      <button type="button" {...hold.handlers(7)} onClick={() => !hold.held() && onOpen()}>
        card
      </button>
    );
  }

  it("chooses it, and letting go does not open it", () => {
    const [onHold, onOpen] = [vi.fn(), vi.fn()];
    render(<Card onHold={onHold} onOpen={onOpen} />);
    const card = screen.getByRole("button");
    fireEvent.pointerDown(card, { pointerType: "touch", clientX: 50, clientY: 50 });
    vi.advanceTimersByTime(600);
    expect(onHold).toHaveBeenCalledExactlyOnceWith(7);
    fireEvent.pointerUp(card, { pointerType: "touch" });
    fireEvent.click(card);
    expect(onOpen).not.toHaveBeenCalled();
    fireEvent.click(card);
    expect(onOpen).toHaveBeenCalledOnce();
  });

  it("is not a tap", () => {
    const [onHold, onOpen] = [vi.fn(), vi.fn()];
    render(<Card onHold={onHold} onOpen={onOpen} />);
    const card = screen.getByRole("button");
    fireEvent.pointerDown(card, { pointerType: "touch", clientX: 50, clientY: 50 });
    vi.advanceTimersByTime(100);
    fireEvent.pointerUp(card, { pointerType: "touch" });
    vi.advanceTimersByTime(600);
    fireEvent.click(card);
    expect(onHold).not.toHaveBeenCalled();
    expect(onOpen).toHaveBeenCalledOnce();
  });
});

describe("swiping sideways", () => {
  function Pages({ go }: { go: (by: 1 | -1) => void }) {
    return <div data-testid="pages" {...useSwipeSideways(go)} />;
  }
  const swipe = (from: [number, number], to: [number, number]) => {
    const go = vi.fn();
    render(<Pages go={go} />);
    const pages = screen.getByTestId("pages");
    fireEvent.touchStart(pages, { touches: [{ clientX: from[0], clientY: from[1] }] });
    fireEvent.touchEnd(pages, { changedTouches: [{ clientX: to[0], clientY: to[1] }] });
    return go.mock.calls.flat();
  };

  it("goes on to the left and back to the right", () => {
    expect(swipe([300, 200], [120, 210])).toEqual([1]);
    cleanup();
    expect(swipe([120, 200], [300, 190])).toEqual([-1]);
  });

  it("is not scrolling, a short move, or the browser's own swipe from the edge", () => {
    expect(swipe([300, 200], [180, 320])).toEqual([]);
    cleanup();
    expect(swipe([300, 200], [285, 200])).toEqual([]);
    cleanup();
    expect(swipe([4, 200], [300, 200])).toEqual([]);
  });
});

describe("an agenda", () => {
  it("looks four weeks ahead and turns by as much", () => {
    const days = shownDays("agenda", "2026-12-22");
    expect([days.length, days[0], days.at(-1)]).toEqual([AHEAD, "2026-12-22", "2027-01-18"]);
    expect(turn("agenda", "2026-12-22", 1)).toBe("2027-01-19");
    expect(turn("agenda", "2027-01-19", -1)).toBe("2026-12-22");
  });
});
