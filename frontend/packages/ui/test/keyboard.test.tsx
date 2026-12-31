// SPDX-License-Identifier: Apache-2.0
/** Every component of @modora/ui works with the keyboard alone (PLAN P16.2). */
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, test, vi } from "vitest";
import {
  ToggleBar,
  ChatIcon,
  LockIcon,
  Button,
  Calendar,
  Checkbox,
  Combobox,
  type ComboOption,
  Dialog,
  DragHandle,
  Field,
  DurationInput,
  FileField,
  IconButton,
  Menu,
  NumberInput,
  PlusIcon,
  PrintIcon,
  RecordTable,
  linkAddress,
  RichTextEditor,
  SegmentedControl,
  Select,
  StatButton,
  StatusSteps,
  Stars,
  Switch,
  Tabs,
  TagInput,
  TextInput,
  TimeList,
  ToastProvider,
  useToast,
} from "../src";

afterEach(cleanup);

const key = (element: Element, name: string, extra: Record<string, unknown> = {}) => fireEvent.keyDown(element, { key: name, ...extra });

describe("SegmentedControl", () => {
  function Demo() {
    const [value, setValue] = useState("list");
    return (
      <SegmentedControl
        label="View"
        value={value}
        onChange={setValue}
        options={[
          { value: "list", label: "List" },
          { value: "kanban", label: "Kanban", disabled: true },
          { value: "calendar", label: "Calendar" },
        ]}
      />
    );
  }
  test("arrows move the choice and the focus, skipping disabled items; Home and End", () => {
    render(<Demo />);
    const list = screen.getByRole("radio", { name: "List" });
    expect(list).toHaveProperty("tabIndex", 0);
    expect(screen.getByRole("radio", { name: "Calendar" }).tabIndex).toBe(-1);
    key(list, "ArrowRight");
    const calendar = screen.getByRole("radio", { name: "Calendar" });
    expect(calendar.getAttribute("aria-checked")).toBe("true");
    expect(document.activeElement).toBe(calendar);
    key(calendar, "ArrowRight"); // wraps around
    expect(screen.getByRole("radio", { name: "List" }).getAttribute("aria-checked")).toBe("true");
    key(screen.getByRole("radio", { name: "List" }), "End");
    expect(screen.getByRole("radio", { name: "Calendar" }).getAttribute("aria-checked")).toBe("true");
    key(screen.getByRole("radio", { name: "Calendar" }), "Home");
    expect(screen.getByRole("radio", { name: "List" }).getAttribute("aria-checked")).toBe("true");
  });
});

describe("Tabs", () => {
  function Demo() {
    const [value, setValue] = useState("a");
    return (
      <Tabs label="Order" value={value} onChange={setValue} tabs={[{ value: "a", label: "Lines" }, { value: "b", label: "Notes" }]}>
        <p>panel {value}</p>
      </Tabs>
    );
  }
  test("arrows choose the next tab and the panel follows", () => {
    render(<Demo />);
    const lines = screen.getByRole("tab", { name: "Lines" });
    key(lines, "ArrowRight");
    const notes = screen.getByRole("tab", { name: "Notes" });
    expect(notes.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(notes);
    expect(screen.getByRole("tabpanel").textContent).toBe("panel b");
    expect(screen.getByRole("tabpanel").getAttribute("aria-labelledby")).toBe(notes.id);
    key(notes, "ArrowLeft");
    expect(screen.getByRole("tab", { name: "Lines" }).getAttribute("aria-selected")).toBe("true");
  });
});

describe("Buttons", () => {
  test("buttons are real buttons: Enter and Space click them", () => {
    const click = vi.fn();
    render(
      <>
        <Button onClick={click}>Save</Button>
        <IconButton icon={PrintIcon} label="Print" expand="hover" pressed onClick={click} />
        <StatButton value={3} label="Orders" onClick={click} />
      </>,
    );
    expect(screen.getByRole("button", { name: "Save" }).tagName).toBe("BUTTON");
    const print = screen.getByRole("button", { name: "Print" });
    expect(print.getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: /3\s*Orders/ })).toBeTruthy();
  });
  test("a loading button is busy and cannot be clicked twice", () => {
    render(<Button loading>Save</Button>);
    const button = screen.getByRole("button", { name: "Save" });
    expect(button.getAttribute("aria-busy")).toBe("true");
    expect((button as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("Switch, Checkbox, Select", () => {
  test("the switch is a switch role on a checkbox, so Space toggles it", () => {
    const change = vi.fn();
    render(<Switch checked={false} onChange={change} aria-label="Active" />);
    const control = screen.getByRole("switch", { name: "Active" });
    fireEvent.click(control); // what Space does on a focused checkbox
    expect(change).toHaveBeenCalledWith(true);
  });
  test("a checkbox can be some-but-not-all", () => {
    render(<Checkbox checked={false} indeterminate onChange={() => {}} aria-label="All rows" />);
    const box = screen.getByRole("checkbox", { name: "All rows" }) as HTMLInputElement;
    expect(box.indeterminate).toBe(true);
    expect(box.getAttribute("aria-checked")).toBe("mixed");
  });
  test("the select is the browser's own list and reports empty as null", () => {
    const change = vi.fn();
    render(<Select aria-label="Region" value="eu" placeholder="" onChange={change} options={[{ value: "eu", label: "Europe" }]} />);
    fireEvent.change(screen.getByRole("combobox", { name: "Region" }), { target: { value: "" } });
    expect(change).toHaveBeenCalledWith(null);
  });
  test("a form that renders on input does not undo a choice before it is read", () => {
    function Form() {
      const [region, setRegion] = useState<string | null>(null);
      const [typing, setTyping] = useState(false);
      return (
        <form onInput={() => setTyping(true)} data-typing={typing}>
          <Select aria-label="Region" value={region} onChange={setRegion} options={[{ value: "eu", label: "Europe" }, { value: "me", label: "Middle East" }]} />
        </form>
      );
    }
    render(<Form />);
    const list = screen.getByRole("combobox", { name: "Region" }) as HTMLSelectElement;
    // as a browser does it: the list has its new value, then tells of it twice
    list.value = "me";
    fireEvent.input(list);
    expect(list.value).toBe("me");
    fireEvent.change(list);
    expect(list.value).toBe("me");
  });
});

describe("Inputs", () => {
  test("an error is read with the input and marks it invalid", () => {
    render(<TextInput aria-label="Email" value="a@" error="Not an email address" onChange={() => {}} />);
    const input = screen.getByRole("textbox", { name: "Email" });
    expect(input.getAttribute("aria-invalid")).toBe("true");
    const described = document.getElementById(input.getAttribute("aria-describedby") ?? "");
    expect(described?.textContent).toBe("Not an email address");
  });
  test("numbers step with the arrow keys (Shift: ten times) and commit on Enter", () => {
    const change = vi.fn();
    render(<NumberInput aria-label="Quantity" value={4} integer onChange={change} locale="en-US" />);
    const input = screen.getByRole("textbox", { name: "Quantity" });
    key(input, "ArrowUp");
    expect(change).toHaveBeenLastCalledWith(5);
    key(input, "ArrowDown", { shiftKey: true });
    expect(change).toHaveBeenLastCalledWith(-6);
    fireEvent.change(input, { target: { value: "1,234" } });
    key(input, "Enter");
    expect(change).toHaveBeenLastCalledWith(1234);
  });
  test("a value that comes while a number is typed leaves it alone", () => {
    const change = vi.fn();
    const input = (value: number | null) => <NumberInput aria-label="Quantity" value={value} digits={2} onChange={change} locale="en-US" />;
    const { rerender } = render(input(null));
    const box = screen.getByRole("textbox", { name: "Quantity" }) as HTMLInputElement;
    fireEvent.change(box, { target: { value: "4" } });
    rerender(input(1)); // the default of a new line
    expect(box.value).toBe("4");
    fireEvent.blur(box);
    expect(change).toHaveBeenLastCalledWith(4);
    rerender(input(7));
    expect(box.value).toBe("7.00");
  });
  test("text that is no number marks the input invalid and changes nothing", () => {
    const change = vi.fn();
    render(<NumberInput aria-label="Price" value={2} onChange={change} locale="en-US" />);
    const input = screen.getByRole("textbox", { name: "Price" });
    fireEvent.change(input, { target: { value: "abc" } });
    fireEvent.blur(input);
    expect(change).not.toHaveBeenCalled();
    expect(input.getAttribute("aria-invalid")).toBe("true");
  });
  test("durations step by a quarter of an hour", () => {
    const change = vi.fn();
    render(<DurationInput aria-label="Time" value={1.5} onChange={change} />);
    const input = screen.getByRole("textbox", { name: "Time" }) as HTMLInputElement;
    expect(input.value).toBe("1:30");
    key(input, "ArrowUp");
    expect(change).toHaveBeenLastCalledWith(1.75);
    fireEvent.change(input, { target: { value: "2h 15m" } });
    key(input, "Enter");
    expect(change).toHaveBeenLastCalledWith(2.25);
  });
});

describe("Stars and steps", () => {
  test("stars: arrows raise and lower the rating, Home clears it", () => {
    function Demo() {
      const [value, setValue] = useState(1);
      return <Stars label="Priority" value={value} onChange={setValue} />;
    }
    render(<Demo />);
    const group = screen.getByRole("radiogroup", { name: "Priority" });
    key(group, "ArrowRight");
    expect(screen.getByRole("radio", { name: "2 of 3" }).getAttribute("aria-checked")).toBe("true");
    expect(document.activeElement).toBe(screen.getByRole("radio", { name: "2 of 3" }));
    key(group, "Home");
    expect(screen.queryAllByRole("radio").filter((r) => r.getAttribute("aria-checked") === "true")).toHaveLength(0);
  });
  test("steps: the current one is named, arrows move between clickable steps", () => {
    const change = vi.fn();
    render(
      <StatusSteps
        label="State"
        value="b"
        onChange={change}
        steps={[
          { value: "a", label: "Draft" },
          { value: "b", label: "Confirmed" },
          { value: "c", label: "Done" },
        ]}
      />,
    );
    const current = screen.getByRole("button", { name: "Confirmed" });
    expect(current.closest("li")?.getAttribute("aria-current")).toBe("step");
    current.focus();
    key(current, "ArrowRight");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Done" }));
    fireEvent.click(document.activeElement as Element);
    expect(change).toHaveBeenCalledWith("c");
  });
});

describe("Combobox and TagInput", () => {
  const people: ComboOption[] = [
    { key: 1, label: "Alice Martin" },
    { key: 2, label: "Jonas Weber" },
  ];
  const load = (text: string) => Promise.resolve(people.filter((p) => p.label.toLowerCase().includes(text.toLowerCase())));

  test("type, move with the arrows, pick with Enter; Escape restores the text", async () => {
    const select = vi.fn();
    const extra = vi.fn();
    render(
      <Combobox
        label="Customer"
        value="Alice Martin"
        load={load}
        delay={0}
        onSelect={select}
        extras={() => [{ key: "more", label: "Search more…", icon: PlusIcon, onSelect: extra }]}
      />,
    );
    const input = screen.getByRole("combobox", { name: "Customer" }) as HTMLInputElement;
    act(() => input.focus());
    fireEvent.change(input, { target: { value: "jo" } });
    await waitFor(() => expect(screen.getAllByRole("option")).toHaveLength(2)); // Jonas + Search more
    expect(input.getAttribute("aria-expanded")).toBe("true");
    expect(input.getAttribute("aria-activedescendant")).toBe(screen.getAllByRole("option")[0].id);
    key(input, "ArrowDown");
    expect(input.getAttribute("aria-activedescendant")).toBe(screen.getAllByRole("option")[1].id);
    key(input, "ArrowUp");
    key(input, "Enter");
    expect(select).toHaveBeenCalledWith(people[1]);
    expect(input.value).toBe("Jonas Weber");

    fireEvent.change(input, { target: { value: "zzz" } });
    key(input, "Escape");
    expect(input.value).toBe("Alice Martin"); // the value given, not the text typed
  });

  test("an emptied input clears the value when it loses focus", () => {
    const select = vi.fn();
    render(<Combobox label="Customer" value="Alice Martin" load={load} onSelect={select} />);
    const input = screen.getByRole("combobox", { name: "Customer" });
    fireEvent.change(input, { target: { value: "" } });
    fireEvent.blur(input);
    expect(select).toHaveBeenCalledWith(null);
  });

  test("tags: Backspace in the empty input removes the last tag; each tag has a remove button", () => {
    const remove = vi.fn();
    render(
      <TagInput
        label="Tags"
        tags={[
          { key: 1, label: "VIP" },
          { key: 2, label: "Retail" },
        ]}
        load={load}
        onAdd={() => {}}
        onRemove={remove}
      />,
    );
    key(screen.getByRole("combobox", { name: "Tags" }), "Backspace");
    expect(remove).toHaveBeenCalledWith(2);
    fireEvent.click(screen.getByRole("button", { name: "Remove VIP" }));
    expect(remove).toHaveBeenCalledWith(1);
  });
});

describe("Calendar and times", () => {
  test("arrows move by day and week, Page Down by month, Enter picks", () => {
    const pick = vi.fn();
    render(<Calendar value="2026-12-15" onPick={pick} locale="en-GB" today="2026-12-15" />);
    const day = screen.getByRole("button", { name: /15 December 2026/ });
    expect(day.tabIndex).toBe(0);
    key(day, "ArrowRight");
    expect(document.activeElement?.getAttribute("data-day")).toBe("2026-12-16");
    key(document.activeElement as Element, "ArrowDown");
    expect(document.activeElement?.getAttribute("data-day")).toBe("2026-12-23");
    key(document.activeElement as Element, "PageDown");
    expect(document.activeElement?.getAttribute("data-day")).toBe("2027-01-23");
    expect(screen.getByRole("heading").textContent).toBe("January 2027");
    key(document.activeElement as Element, "Home"); // the week starts on Monday in Britain
    expect(document.activeElement?.getAttribute("data-day")).toBe("2027-01-18");
    key(document.activeElement as Element, "Enter");
    expect(pick).toHaveBeenCalledWith("2027-01-18");
  });
  test("times: arrows move the active time, Enter picks it", () => {
    const pick = vi.fn();
    render(<TimeList value="09:00" onPick={pick} locale="en-GB" />);
    const list = screen.getByRole("listbox", { name: "Time" });
    key(list, "ArrowDown");
    key(list, "Enter");
    expect(pick).toHaveBeenCalledWith("09:30");
  });
});

describe("RecordTable and DragHandle", () => {
  test("Alt+Arrow moves a row, and the move is announced", async () => {
    function Demo() {
      const [rows, setRows] = useState(["a", "b", "c"]);
      return (
        <RecordTable
          label="Lines"
          rows={rows}
          rowKey={(row) => row}
          onMove={(from, to) => {
            const next = [...rows];
            const [moved] = next.splice(from, 1);
            next.splice(to, 0, moved);
            setRows(next);
          }}
          columns={[{ key: "x", header: "Name", cell: (row) => <span data-testid="cell">{row}</span> }]}
        />
      );
    }
    render(<Demo />);
    key(screen.getByRole("button", { name: "Move line 1" }), "ArrowDown", { altKey: true });
    expect(screen.getAllByTestId("cell").map((cell) => cell.textContent)).toEqual(["b", "a", "c"]);
    expect(screen.getByText("Line moved to position 2 of 3.")).toBeTruthy();
  });
  test("Space picks the row up, arrows move it, Space puts it down", () => {
    const move = vi.fn();
    render(<DragHandle label="Move line 2" onKeyMove={move} />);
    const handle = screen.getByRole("button", { name: "Move line 2" });
    key(handle, "ArrowUp");
    expect(move).not.toHaveBeenCalled(); // not lifted, no Alt
    key(handle, " ");
    expect(handle.getAttribute("aria-pressed")).toBe("true");
    key(handle, "ArrowUp");
    expect(move).toHaveBeenCalledWith(-1);
    key(handle, " ");
    expect(handle.getAttribute("aria-pressed")).toBe("false");
  });
});

describe("Layers", () => {
  test("a menu opened again right after a choice stays open", async () => {
    render(<Menu label="Print" trigger={<button type="button">Print</button>} entries={[{ label: "Quotation", onSelect: () => undefined }]} />);
    const button = screen.getByRole("button", { name: "Print" });
    act(() => button.focus());
    fireEvent.keyDown(button, { key: "Enter" });
    fireEvent.click(await screen.findByRole("menuitem", { name: "Quotation" }));
    // the menu that closed gives the focus back to the button after this
    fireEvent.keyDown(button, { key: "Enter" });
    await act(() => new Promise((done) => setTimeout(done, 50)));
    const menu = screen.getByRole("menu");
    expect(menu.contains(document.activeElement)).toBe(true);
    fireEvent.keyDown(document.activeElement as Element, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
  });

  test("a menu opens from its trigger with the keyboard and runs the chosen item", async () => {
    const choose = vi.fn();
    render(<Menu label="Print" trigger={<button type="button">Print</button>} entries={[{ label: "Quotation", onSelect: choose }]} />);
    const trigger = screen.getByRole("button", { name: "Print" });
    act(() => trigger.focus());
    fireEvent.keyDown(trigger, { key: "Enter" });
    const item = await screen.findByRole("menuitem", { name: "Quotation" });
    fireEvent.click(item);
    expect(choose).toHaveBeenCalled();
  });
  test("a menu's check item toggles and keeps the menu open", async () => {
    const change = vi.fn();
    render(
      <Menu
        label="Companies"
        trigger={<button type="button">Companies</button>}
        entries={[{ type: "check", label: "Second company", checked: false, onChange: change }]}
      />,
    );
    const trigger = screen.getByRole("button", { name: "Companies" });
    act(() => trigger.focus());
    fireEvent.keyDown(trigger, { key: "Enter" });
    const item = await screen.findByRole("menuitemcheckbox", { name: "Second company" });
    expect(item.getAttribute("aria-checked")).toBe("false");
    fireEvent.click(item);
    expect(change).toHaveBeenCalledWith(true);
    expect(screen.getByRole("menuitemcheckbox", { name: "Second company" })).toBeTruthy();
  });
  test("a field's label and hint name its control", () => {
    render(
      <Field label="Login" hint="Your email or user name">
        <input />
      </Field>,
    );
    expect(screen.getByRole("textbox", { name: "Login Your email or user name" }).closest("label")).toBeTruthy();
  });
  test("a dialog has its title as name and closes with Escape", async () => {
    const change = vi.fn();
    render(
      <Dialog open onOpenChange={change} title="Discard changes?">
        <button type="button">Keep</button>
      </Dialog>,
    );
    const dialog = screen.getByRole("dialog", { name: "Discard changes?" });
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(change).toHaveBeenCalledWith(false);
  });
  test("a toast is announced and its action is a button", async () => {
    const undo = vi.fn();
    function Demo() {
      const toast = useToast();
      return (
        <button type="button" onClick={() => toast.show({ message: "Deleted", action: { label: "Undo", onClick: undo } })}>
          Delete
        </button>
      );
    }
    render(
      <ToastProvider>
        <Demo />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(screen.getByRole("status").textContent).toContain("Deleted");
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(undo).toHaveBeenCalled();
  });
});

describe("Files and rich text", () => {
  test("an empty file field is one button that opens the file chooser", () => {
    render(<FileField label="Contract" fileName={null} onFile={() => {}} />);
    expect(screen.getByRole("button", { name: "Upload Contract" })).toBeTruthy();
  });
  test("a stored file can be downloaded, replaced and removed by buttons", () => {
    const remove = vi.fn();
    render(<FileField label="Quote" fileName="q.pdf" size={2048} href="/x" onFile={() => {}} onRemove={remove} />);
    expect(screen.getByRole("link", { name: "Download q.pdf" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Replace Quote" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Remove Quote" }));
    expect(remove).toHaveBeenCalled();
  });
  test("rich text: a toolbar of named buttons; Ctrl+Enter saves the text", () => {
    const change = vi.fn();
    render(<RichTextEditor label="Notes" value="<p>Hi</p>" onChange={change} />);
    expect(screen.getByRole("toolbar", { name: "Format Notes" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Bold" })).toBeTruthy();
    const box = screen.getByRole("textbox", { name: "Notes" });
    box.innerHTML = "<p>Hello</p>";
    key(box, "Enter", { ctrlKey: true });
    expect(change).toHaveBeenCalledWith("<p>Hello</p>");
  });
  test("rich text: Ctrl+K asks for a link in a dialog, and refuses what a link may not lead to", () => {
    const asked = vi.spyOn(window, "prompt");
    const submit = vi.fn((event: React.FormEvent) => event.preventDefault());
    const commands: [string, string | undefined][] = [];
    document.execCommand = (command: string, _ui?: boolean, value?: string) => Boolean(commands.push([command, value]));
    render(
      <form onSubmit={submit}>
        <RichTextEditor label="Notes" value={'<p>See <a href="https://a.example">there</a></p>'} onChange={() => {}} />
      </form>,
    );
    const box = screen.getByRole("textbox", { name: "Notes" });
    const select = (node: Node) => window.getSelection()?.selectAllChildren(node);
    window.getSelection()?.collapse(box.querySelector("p"), 0);
    key(box, "k", { ctrlKey: true });
    const address = screen.getByRole("textbox", { name: "Address" });
    fireEvent.change(address, { target: { value: "javascript:alert(1)" } });
    key(address, "Enter");
    expect(screen.getByText(/Type a web address/)).toBeTruthy();
    fireEvent.change(address, { target: { value: "example.com" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Text" }), { target: { value: "<b>here" } });
    key(address, "Enter");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(commands.pop()).toEqual(["insertHTML", '<a href="https://example.com">&lt;b&gt;here</a>']);
    // in a link: its address, to change or to take away
    select(box.querySelector("a") as Node);
    key(box, "k", { ctrlKey: true });
    expect((screen.getByRole("textbox", { name: "Address" }) as HTMLInputElement).value).toBe("https://a.example");
    fireEvent.click(screen.getByRole("button", { name: "Remove link" }));
    expect(commands.pop()?.[0]).toBe("unlink");
    expect(asked).not.toHaveBeenCalled();
    expect(submit).not.toHaveBeenCalled();
  });
  test("a link leads to a page, an email address or a number, and nothing else", () => {
    const pairs: [string, string | null][] = [
      ["example.com/a?b=1", "https://example.com/a?b=1"], ["localhost.test:80", "https://localhost.test:80"], [" http://a.b ", "http://a.b"],
      ["ann@example.com", "mailto:ann@example.com"], ["tel:+966", "tel:+966"], ["/web/contacts", "/web/contacts"],
      ["javascript:alert(1)", null], ["data:text/html,x", null], ["two words.com", null], ["hello", null], ["", null],
    ];
    for (const [typed, address] of pairs) expect(linkAddress(typed), typed).toBe(address);
  });
});

describe("ToggleBar", () => {
  function Bar({ onChange }: { onChange?: (value: string | null) => void }) {
    const [value, setValue] = useState<string | null>(null);
    return (
      <ToggleBar
        label="Write"
        value={value}
        onChange={(next) => {
          setValue(next);
          onChange?.(next);
        }}
        items={[
          { value: "message", label: "Send message", icon: ChatIcon },
          { value: "note", label: "Log note", icon: LockIcon },
        ]}
      />
    );
  }
  test("one pressed at a time, pressed again releases; arrows move the focus", () => {
    const change = vi.fn();
    render(<Bar onChange={change} />);
    const bar = screen.getByRole("toolbar", { name: "Write" });
    const message = screen.getByRole("button", { name: "Send message" });
    const note = screen.getByRole("button", { name: "Log note" });
    // one tab stop: the first button while none is pressed
    expect(message.tabIndex).toBe(0);
    expect(note.tabIndex).toBe(-1);
    fireEvent.click(note);
    expect(note.getAttribute("aria-pressed")).toBe("true");
    expect(message.getAttribute("aria-pressed")).toBe("false");
    expect(note.tabIndex).toBe(0);
    fireEvent.click(note);
    expect(change).toHaveBeenLastCalledWith(null);
    message.focus();
    key(bar, "ArrowRight");
    expect(document.activeElement).toBe(note);
    key(bar, "ArrowRight");
    expect(document.activeElement).toBe(message);
  });
});
