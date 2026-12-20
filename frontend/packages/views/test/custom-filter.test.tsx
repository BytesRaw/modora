// SPDX-License-Identifier: Apache-2.0
/** Custom filters and groupings: their domains and words, and the search view around them. */
import type { ArchNode, Fields } from "@modora/core";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { filterableFields, type CustomFilter, filterDomain, filterLabel, isComplete, type Rule } from "../src/custom-filter";
import { defaultSpec, groupLabel, specLabel } from "../src/groups";
import { SearchView, type SearchState } from "../src/search";

const info = (type: string, label: string, extra: Record<string, unknown> = {}) =>
  ({ type, string: label, help: null, required: false, readonly: false, store: true, searchable: true, sortable: true, groupable: true, ...extra }) as Fields[string];
const FIELDS: Fields = {
  id: info("integer", "ID"),
  name: info("char", "Name"),
  amount: info("float", "Amount"),
  date: info("date", "Date"),
  sent: info("datetime", "Sent"),
  done: info("boolean", "Done"),
  state: info("selection", "Status", { selection: [["draft", "Draft"], ["open", "Open"]] }),
  country_id: info("many2one", "Country", { relation: "locale.country" }),
  logo: info("binary", "Logo", { groupable: false }),
  total: info("float", "Total", { searchable: false, groupable: false }),
  note: info("text", "Name", { groupable: false }),
};
const domain = (rules: Rule[], match: CustomFilter["match"] = "all") => filterDomain({ match, rules }, FIELDS);

afterEach(cleanup);

describe("custom filters", () => {
  it("offers the searchable fields, telling equal labels apart", () => {
    expect(filterableFields(FIELDS)).toEqual([
      { value: "amount", label: "Amount" },
      { value: "country_id", label: "Country" },
      { value: "date", label: "Date" },
      { value: "done", label: "Done" },
      { value: "name", label: "Name (name)" },
      { value: "note", label: "Name (note)" },
      { value: "sent", label: "Sent" },
      { value: "state", label: "Status" },
    ]);
  });

  it("turns rules into domains", () => {
    expect(domain([{ field: "name", operator: "contains", value: "wind" }])).toEqual([["name", "ilike", "wind"]]);
    expect(domain([{ field: "name", operator: "unset" }])).toEqual([["name", "=", false]]);
    expect(domain([{ field: "done", operator: "no" }])).toEqual([["done", "=", false]]);
    expect(domain([{ field: "amount", operator: "least", value: 0 }])).toEqual([["amount", ">=", 0]]);
    expect(domain([{ field: "country_id", operator: "not in", value: [{ id: 7, label: "France" }] }])).toEqual([["country_id", "not in", [7]]]);
    const between: Rule = { field: "date", operator: "between", value: "2026-01-01", to: "2026-01-31" };
    const named: Rule = { field: "name", operator: "is", value: "A" };
    expect(domain([between, named])).toEqual(["&", "&", ["date", ">=", "2026-01-01"], ["date", "<=", "2026-01-31"], ["name", "=", "A"]]);
    expect(domain([between, named], "any")).toEqual(["|", "&", ["date", ">=", "2026-01-01"], ["date", "<=", "2026-01-31"], ["name", "=", "A"]]);
  });

  it("a day of a date and time is the user's day, in UTC", () => {
    const utc = (local: string) => new Date(local).toISOString().slice(0, 19).replace("T", " ");
    expect(domain([{ field: "sent", operator: "is", value: "2026-03-28" }])).toEqual([["sent", ">=", utc("2026-03-28T00:00")], ["sent", "<", utc("2026-03-29T00:00")]]);
    expect(domain([{ field: "sent", operator: "over", value: "2026-12-31" }])).toEqual([["sent", ">=", utc("2027-01-01T00:00")]]);
  });

  it("says what it filters by, and knows an unfinished rule", () => {
    const rules: Rule[] = [
      { field: "country_id", operator: "in", value: [{ id: 1, label: "France" }, { id: 2, label: "Spain" }] },
      { field: "name", operator: "contains", value: "wind" },
    ];
    expect(filterLabel({ match: "all", rules }, FIELDS)).toBe("Country is France or Spain and Name contains wind");
    expect(isComplete({ field: "amount", operator: "is", value: 0 })).toBe(true);
    expect(isComplete({ field: "amount", operator: "between", value: 1 })).toBe(false);
    expect(isComplete({ field: "name", operator: "contains", value: "" })).toBe(false);
  });
});

describe("groupings", () => {
  it("dates group by month at first, and their periods read well", () => {
    expect(defaultSpec(FIELDS, "date")).toBe("date:month");
    expect(defaultSpec(FIELDS, "state")).toBe("state");
    expect(specLabel(FIELDS, "date:week")).toBe("Date: Week");
    expect(groupLabel(FIELDS, "date:year", "2026-01-01")).toBe("2026");
    expect(groupLabel(FIELDS, "date:quarter", "2026-10-01")).toBe("Q4 2026");
    expect(groupLabel(FIELDS, "date:month", "2026-12-01")).toBe("December 2026");
    expect(groupLabel(FIELDS, "date:week", "2026-12-14")).toBe("Week 51, 2026");
    expect(groupLabel(FIELDS, "date:week", "2026-12-28")).toBe("Week 53, 2026");
    expect(groupLabel(FIELDS, "done", false)).toBe("No");
    expect(groupLabel(FIELDS, "state", "open")).toBe("Open");
    expect(groupLabel(FIELDS, "state", null)).toBe("None");
  });
});

describe("the search view", () => {
  const node = (tag: string, attrs: Record<string, unknown> = {}, children: ArchNode[] = []): ArchNode => ({ tag, attrs, children });
  const arch = node("search", {}, [node("field", { name: "name" }), node("group_by", { name: "state", field: "state" })]);
  const mount = () => {
    const onChange = vi.fn<(state: SearchState) => void>();
    render(<SearchView arch={arch} fields={FIELDS} scope={{}} onChange={onChange} />);
    return () => onChange.mock.lastCall?.[0];
  };

  it("adds a custom filter, refuses an unfinished one, and changes it from its facet", () => {
    const state = mount();
    fireEvent.click(screen.getByRole("button", { name: "Filters and grouping" }));
    fireEvent.click(screen.getByRole("button", { name: "Custom filter…" }));
    const dialog = screen.getByRole("dialog", { name: "Custom filter" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Apply" }));
    expect(within(dialog).getByRole("alert").textContent).toContain("value");
    fireEvent.change(within(dialog).getByLabelText("Value"), { target: { value: "wind" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Apply" }));
    expect(state()?.domain).toEqual([["name", "ilike", "wind"]]);

    fireEvent.click(screen.getByRole("button", { name: "Name contains wind" }));
    fireEvent.change(screen.getByLabelText("Condition"), { target: { value: "lacks" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(state()?.domain).toEqual([["name", "not ilike", "wind"]]);
    fireEvent.click(screen.getByRole("button", { name: "Remove facet" }));
    expect(state()?.domain).toEqual([]);
  });

  it("groups by a field the view does not offer, dates by a period", () => {
    const state = mount();
    fireEvent.click(screen.getByRole("button", { name: "Filters and grouping" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Status" }));
    const custom = screen.getByLabelText("Custom group");
    expect([...custom.querySelectorAll("option")].map((option) => option.textContent)).toEqual(["Custom group…", "Amount", "Country", "Date", "Done", "Name", "Sent"]);
    fireEvent.change(custom, { target: { value: "date" } });
    expect(state()?.groupBy).toEqual(["state", "date:month"]);
    fireEvent.change(screen.getByLabelText("Period of Date"), { target: { value: "quarter" } });
    expect(state()?.groupBy).toEqual(["state", "date:quarter"]);
    fireEvent.click(screen.getByRole("checkbox", { name: "Date" }));
    expect(state()?.groupBy).toEqual(["state"]);
  });

  it("closing the panel gives its button the focus, unless the user is typing already", async () => {
    mount();
    const button = screen.getByRole("button", { name: "Filters and grouping" });
    const settle = () => act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    const close = () => fireEvent.keyDown(document.activeElement as Element, { key: "Escape" });
    fireEvent.click(button);
    await settle();
    close();
    expect(screen.queryByRole("checkbox", { name: "Status" })).toBeNull();
    await settle();
    expect(document.activeElement).toBe(button);

    fireEvent.click(button);
    await settle();
    close();
    const search = screen.getByRole("searchbox", { name: "Search" });
    search.focus();
    await settle();
    expect(document.activeElement).toBe(search);
  });
});
