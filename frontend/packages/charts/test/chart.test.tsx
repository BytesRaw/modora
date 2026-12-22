// SPDX-License-Identifier: Apache-2.0
/** The charts: what they draw and how a mark is picked. */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { Chart, type ChartData } from "../src";

beforeAll(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});
afterEach(cleanup);

const DATA: ChartData = {
  labels: ["Jan", "Feb"],
  series: [
    { name: "Draft", values: [1, 3] },
    { name: "Done", values: [2, null] },
  ],
};
const draw = (props: Partial<Parameters<typeof Chart>[0]> = {}) => render(<Chart data={DATA} type="bar" format={String} label="Orders" {...props} />).container;

describe("a chart", () => {
  it("draws a bar per value, with a legend for several series", () => {
    const chart = draw();
    expect(chart.querySelectorAll(".md-chart-bar")).toHaveLength(3);
    expect([...chart.querySelectorAll(".md-chart-legend li")].map((one) => one.textContent)).toEqual(["Draft", "Done"]);
    expect(draw({ data: { labels: ["Jan"], series: [DATA.series[0]] } }).querySelector(".md-chart-legend")).toBeNull();
  });

  it("draws lines, and a ring with a piece per point", () => {
    expect(draw({ type: "line" }).querySelectorAll(".md-chart-line")).toHaveLength(2);
    const ring = draw({ type: "pie", data: { labels: ["A", "B"], series: [{ name: "Count", values: [1, 3] }], otherPoint: 1 } });
    expect(ring.querySelectorAll(".md-chart-piece")).toHaveLength(2);
    expect(ring.querySelector(".md-chart-piece.md-tone-other")).not.toBeNull();
  });

  it("picks with the pointer and with the keyboard", () => {
    const onPick = vi.fn();
    const chart = draw({ onPick });
    fireEvent.click(chart.querySelector('[data-mark="1:0"]') as Element);
    expect(onPick).toHaveBeenLastCalledWith(1, 0);
    const frame = screen.getByRole("application", { name: "Orders" });
    fireEvent.keyDown(frame, { key: "ArrowRight" });
    fireEvent.keyDown(frame, { key: "ArrowRight" });
    expect(chart.textContent).toContain("Feb, Draft: 3");
    fireEvent.keyDown(frame, { key: "Enter" });
    expect(onPick).toHaveBeenLastCalledWith(0, 1);
  });
});
