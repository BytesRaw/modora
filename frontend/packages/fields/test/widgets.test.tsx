// SPDX-License-Identifier: Apache-2.0
/** The field widgets on the component library send the same values as the widgets before
 * them (PLAN P16.3): what a form saves does not change with the look. */
import type { FieldInfo } from "@modora/core";
import type { Scope } from "@modora/expr";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { type ComponentType, useState } from "react";

import { afterEach, describe, expect, test, vi } from "vitest";
import { attrsOf, type FieldProps, FormulaInput, toServerDatetime, widgetFor } from "../src";
import { formatFloatTime } from "../src/basic";
import { CodeArea } from "../src/script";

afterEach(cleanup);

function field(type: string, extra: Partial<FieldInfo> = {}): FieldInfo {
  return { type, string: "Value", help: null, required: false, readonly: false, store: true, sortable: true, groupable: false, ...extra };
}

/** Renders the widget of `type` (or `widget`) and returns the spy of its onChange. */
function show(info: FieldInfo, value: unknown, options: { widget?: string; attrs?: Record<string, unknown>; mode?: FieldProps["mode"]; readonly?: boolean; values?: Record<string, unknown>; id?: number | null } = {}) {
  const onChange = vi.fn();
  const Widget = widgetFor(options.widget, info.type) as ComponentType<FieldProps>;
  const values = { ...options.values, value };
  render(
    <Widget
      name="value"
      value={value}
      field={info}
      attrs={{ widget: options.widget, ...options.attrs }}
      readonly={options.readonly ?? false}
      required={false}
      mode={options.mode ?? "form"}
      record={{ model: "test.model", id: options.id ?? null, values, scope: values as Scope }}
      onChange={onChange}
      domain={[]}
      context={{}}
      models={{}}
      subviews={{}}
    />,
  );
  return onChange;
}

/** Types into the input named "Value" and commits the text as a user does: blur. */
function type(text: string, role: "textbox" | "combobox" = "textbox") {
  const input = screen.getByRole(role, { name: "Value" });
  fireEvent.change(input, { target: { value: text } });
  fireEvent.blur(input);
}

describe("text", () => {
  test("char sends the text, and false when emptied", () => {
    let onChange = show(field("char"), false);
    type("Acme");
    expect(onChange).toHaveBeenLastCalledWith("Acme");
    cleanup();
    onChange = show(field("char"), "Acme");
    type("");
    expect(onChange).toHaveBeenLastCalledWith(false);
  });

  test("char commits on Enter, once", () => {
    const onChange = show(field("char"), "a");
    const input = screen.getByRole("textbox", { name: "Value" });
    fireEvent.change(input, { target: { value: "b" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenLastCalledWith("b");
  });

  test("text keeps line breaks; Enter is a new line, Ctrl+Enter commits", () => {
    const onChange = show(field("text"), false);
    const input = screen.getByRole("textbox", { name: "Value" });
    fireEvent.change(input, { target: { value: "one\ntwo" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.keyDown(input, { key: "Enter", ctrlKey: true });
    expect(onChange).toHaveBeenLastCalledWith("one\ntwo");
  });

  test("json sends the parsed value and refuses what does not parse", () => {
    const onChange = show(field("json"), { a: 1 });
    type('{"rush": true}');
    expect(onChange).toHaveBeenLastCalledWith({ rush: true });
    type("{nope");
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(screen.getByText("This is not valid JSON.")).toBeTruthy();
  });

  test("a password never shows read-only", () => {
    show(field("char"), "s3cret", { attrs: { options: { password: true } }, readonly: true });
    expect(screen.queryByText("s3cret")).toBeNull();
  });
});

describe("numbers", () => {
  test("integer, float and monetary send numbers; empty is 0", () => {
    let onChange = show(field("integer"), 3);
    type("12");
    expect(onChange).toHaveBeenLastCalledWith(12);
    type("");
    expect(onChange).toHaveBeenLastCalledWith(0);
    cleanup();
    onChange = show(field("float", { digits: [16, 2] }), 1);
    type("1,234.5");
    expect(onChange).toHaveBeenLastCalledWith(1234.5);
    cleanup();
    onChange = show(field("monetary"), 0);
    type("98250.75");
    expect(onChange).toHaveBeenLastCalledWith(98250.75);
  });

  test("text that is no number is refused, not sent", () => {
    const onChange = show(field("integer"), 3);
    type("abc");
    expect(onChange).not.toHaveBeenCalled();
    expect(screen.getByRole("textbox", { name: "Value" }).getAttribute("aria-invalid")).toBe("true");
  });

  test("float_time reads hours and minutes as hours", () => {
    const onChange = show(field("float"), 1, { widget: "float_time" });
    type("8:30");
    expect(onChange).toHaveBeenLastCalledWith(8.5);
    type("1.25");
    expect(onChange).toHaveBeenLastCalledWith(1.25);
    expect(formatFloatTime(8.5)).toBe("08:30");
  });
});

describe("choices", () => {
  test("boolean is a switch in forms and a check box in lists", () => {
    const onChange = show(field("boolean"), false);
    fireEvent.click(screen.getByRole("switch", { name: "Value" }));
    expect(onChange).toHaveBeenLastCalledWith(true);
    cleanup();
    show(field("boolean"), true, { mode: "list", readonly: true });
    expect(screen.getByRole("checkbox", { name: "Value" })).toBeTruthy();
  });

  test("selection sends the key, and false for the empty choice", () => {
    const info = field("selection", { selection: [["draft", "Draft"], ["done", "Done"]] });
    const onChange = show(info, "draft");
    const select = screen.getByRole("combobox", { name: "Value" });
    fireEvent.change(select, { target: { value: "done" } });
    expect(onChange).toHaveBeenLastCalledWith("done");
    fireEvent.change(select, { target: { value: "" } });
    expect(onChange).toHaveBeenLastCalledWith(false);
  });

  test("priority sends the key of the star", () => {
    const info = field("selection", { selection: [["0", "Normal"], ["1", "Good"], ["2", "Very good"]] });
    const onChange = show(info, "0", { widget: "priority" });
    fireEvent.click(screen.getAllByRole("radio")[1]);
    expect(onChange).toHaveBeenLastCalledWith("2");
  });

  test("statusbar sends the clicked step's key when clickable", () => {
    const info = field("selection", { selection: [["draft", "Draft"], ["sent", "Sent"]] });
    const onChange = show(info, "draft", { widget: "statusbar", attrs: { options: { clickable: true } } });
    fireEvent.click(screen.getByRole("button", { name: /Sent/ }));
    expect(onChange).toHaveBeenLastCalledWith("sent");
  });
});

describe("dates", () => {
  test("date sends YYYY-MM-DD, typed in the user's format or as ISO", () => {
    let onChange = show(field("date"), false);
    type("2026-12-15");
    expect(onChange).toHaveBeenLastCalledWith("2026-12-15");
    cleanup();
    onChange = show(field("date"), "2026-12-15");
    type("12/24/2026");
    expect(onChange).toHaveBeenLastCalledWith("2026-12-24");
    type("");
    expect(onChange).toHaveBeenLastCalledWith(false);
  });

  test("datetime sends the server's UTC text, day and time from one typed value", () => {
    const onChange = show(field("datetime"), false);
    type("2026-12-15, 10:30");
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(onChange).toHaveBeenLastCalledWith(toServerDatetime("2026-12-15T10:30"));
  });

  test("a new day keeps the time of day", () => {
    const stored = toServerDatetime("2026-12-15T09:45");
    const onChange = show(field("datetime"), stored);
    type("2026-12-20");
    expect(onChange).toHaveBeenLastCalledWith(toServerDatetime("2026-12-20T09:45"));
  });
});

describe("files", () => {
  const png = new File([new Uint8Array([137, 80, 78, 71])], "logo.png", { type: "image/png" });

  test("binary shows the stored file's name and size, sends base64, false when removed", async () => {
    const onChange = show(field("binary"), 2048, { attrs: { filename: "file_name" }, values: { file_name: "contract.pdf" }, id: 7 });
    expect(screen.getByText("contract.pdf")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Download contract.pdf" }).getAttribute("href")).toBe("/web/content/test.model/7/value?download=1");
    const input = document.querySelector<HTMLInputElement>('input[type="file"]');
    await act(async () => {
      fireEvent.change(input as HTMLInputElement, { target: { files: [png] } });
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(onChange).toHaveBeenLastCalledWith("iVBORw==");
    fireEvent.click(screen.getByRole("button", { name: "Remove Value" }));
    expect(onChange).toHaveBeenLastCalledWith(false);
  });

  test("an empty binary offers the drop area", () => {
    show(field("binary"), null, { id: 7 });
    expect(screen.getByRole("button", { name: "Upload Value" })).toBeTruthy();
  });

  test("an image without content shows initials, not a broken picture", () => {
    show(field("binary"), null, { widget: "image", values: { name: "Bluefin Logistics" }, id: 7 });
    expect(document.querySelector("img")).toBeNull();
    expect(screen.getByText("BL")).toBeTruthy();
  });
});

test("code: what is typed right after an indented line comes after it", () => {
  function Editor() {
    const [code, setCode] = useState("for one in records:\nlog(1)");
    return <CodeArea label="Code" value={code} onChange={setCode} />;
  }
  render(<Editor />);
  const area = screen.getByRole<HTMLTextAreaElement>("textbox", { name: "Code" });
  const line = "for one in records:";
  area.setSelectionRange(line.length, line.length);
  fireEvent.keyDown(area, { key: "Enter" });
  // no frame has passed: the caret is there already
  expect(area.value).toBe(`${line}\n    \nlog(1)`);
  expect([area.selectionStart, area.selectionEnd]).toEqual([line.length + 5, line.length + 5]);
  // and going back to what it was is a change like any other
  fireEvent.change(area, { target: { value: `${line}\nlog(1)` } });
  expect(area.value).toBe(`${line}\nlog(1)`);
});

describe("phone numbers and sites", () => {
  test("a field asks for its keyboard and keeps what is typed", () => {
    const onChange = show(field("char"), "", { widget: "phone" });
    const input = screen.getByRole("textbox", { name: "Value" });
    expect([input.getAttribute("type"), input.getAttribute("inputmode")]).toEqual(["tel", "tel"]);
    type("+33 1 23");
    expect(onChange).toHaveBeenCalledWith("+33 1 23");
  });

  test.each([
    ["phone", "+33 (0)1 23", "tel:+33(0)123".replace(/[()]/g, "")],
    ["email", "a@example.com", "mailto:a@example.com"],
    ["url", "example.com/x", "https://example.com/x"],
    ["url", "http://example.com", "http://example.com"],
  ])("%s %s links when it is read-only", (widget, value, address) => {
    show(field("char"), value, { widget, readonly: true });
    expect(screen.getByRole("link").getAttribute("href")).toBe(address);
  });

  test("nothing but a site is a link", () => {
    show(field("char"), "javascript:alert(1)", { widget: "url", readonly: true });
    expect(screen.queryByRole("link")).toBeNull();
  });
});

describe("formulas", () => {
  const FIELDS = { start: 4, items: [
    { insert: "custom_weight", label: "Weight", detail: "a number", kind: "field" },
    { insert: "width", label: "Width", detail: "a number", kind: "field" },
  ], problem: null, preview: null };

  /** The server's answers; what was asked is told. */
  function served(answer: (args: any[]) => unknown) {
    const asked: any[][] = [];
    vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => {
      const { args } = JSON.parse(String(init.body));
      asked.push(args);
      return new Response(JSON.stringify(answer(args)), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    return asked;
  }
  afterEach(() => vi.unstubAllGlobals());

  function Formula({ start = "" }: { start?: string }) {
    const [value, setValue] = useState(start);
    return <FormulaInput model="shop.order" value={value} onChange={setValue} options={{ field_type: "number" }} label="Formula" />;
  }
  const area = () => screen.getByRole("combobox", { name: "Formula" }) as HTMLTextAreaElement;
  const type = (text: string) => {
    area().focus();
    fireEvent.change(area(), { target: { value: text, selectionStart: text.length } });
  };

  test("a name is completed with the keyboard, where it was typed", async () => {
    const asked = served(([, source]) => (source === "sum(w" ? FIELDS : { start: 0, items: [], problem: null, preview: null }));
    render(<Formula />);
    type("sum(w");
    expect((await screen.findAllByRole("option")).map((one) => one.textContent)).toEqual(["Weightcustom_weight a number", "Widthwidth a number"]);
    expect(asked.at(-1)).toEqual(["shop.order", "sum(w", 5, { field_type: "number" }]);
    fireEvent.keyDown(area(), { key: "ArrowDown" });
    expect(area().getAttribute("aria-activedescendant")).toBe(screen.getAllByRole("option")[1].id);
    fireEvent.keyDown(area(), { key: "Enter" });
    expect(area().value).toBe("sum(width");
    await waitFor(() => expect(screen.queryByRole("listbox")).toBeNull());
  });

  test("it tells the result on a record, or what is wrong", async () => {
    const asked = served(([, source]) => ({ start: 0, items: [], problem: source === "nope" ? "There is no field “nope” here." : null,
      preview: source === "1 + 1" ? { record: 4, name: "S0004", value: 1234.5, kind: "number" } : null }));
    render(<Formula start="1 + 1" />);
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("1,234.5 for S0004"));
    type("1 + 1 * 2"); // a number: nothing to complete
    await waitFor(() => expect(asked.at(-1)).toEqual(["shop.order", "1 + 1 * 2", null, { field_type: "number" }]));
    type("nope");
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain("no field"));
    expect(area().getAttribute("aria-invalid")).toBe("true");
  });

  test("the value of new records is completed after =, and shown", async () => {
    const TODAY = { insert: "today", label: "today", detail: "the current day", kind: "name" };
    const asked = served(([, source]) => ({ start: 2, items: source === "= to" ? [TODAY] : [], problem: null,
      preview: source === "= today" ? { record: 0, name: "", value: "2026-12-31", kind: "date" } : null }));
    function Given() {
      const [value, setValue] = useState("");
      return <FormulaInput model="shop.order" value={value} onChange={setValue} options={{ field_type: "date", default: true }} label="Formula" />;
    }
    render(<Given />);
    expect(area().tagName).toBe("INPUT"); // Enter saves the form, as in other inputs
    type("=");
    await waitFor(() => expect(asked.at(-1)).toEqual(["shop.order", "=", 1, { field_type: "date", default: true }]));
    type("= to");
    fireEvent.click(await screen.findByRole("option"));
    expect(area().value).toBe("= today");
    await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/^New records get .*2026/));
  });

  test("the guide asks for what fits the field, and shows it", async () => {
    const asked = served(() => ({ note: "A value, or a formula.", sections: [{ title: "Dates", rows: [{ code: "year(today)", text: "the year of a date" }] }] }));
    const Guide = widgetFor("formula_guide", "char") as (props: FieldProps) => any;
    const shown = (values: Record<string, unknown>) => <Guide {...({ name: "may_compute", record: { values: { model: "shop.order", ...values } } } as unknown as FieldProps)} />;
    const { rerender } = render(shown({ field_type: "date" }));
    expect((await screen.findByRole("region", { name: "Dates" })).textContent).toBe("Datesyear(today)the year of a date");
    expect(asked.at(-1)).toEqual(["shop.order", { default: true, field_type: "date" }]);
    rerender(shown({ field_type: "date", by_formula: true }));
    await waitFor(() => expect(asked.at(-1)).toEqual(["shop.order", {}]));
    rerender(shown({ field_type: "related" }));
    await waitFor(() => expect(asked.at(-1)).toEqual(["shop.order", { path: true }]));
  });

  test("an address made without code shows as one", () => {
    const node = { tag: "field", attrs: { name: "custom_mail" }, children: [] };
    expect(attrsOf(node, field("char", { widget: "email" }))).toEqual({ name: "custom_mail", widget: "email" });
    expect(attrsOf({ ...node, attrs: { name: "x", widget: "badge" } }, field("char", { widget: "email" })).widget).toBe("badge");
  });
});
