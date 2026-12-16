// SPDX-License-Identifier: Apache-2.0
/** The sections of the component gallery: one per component, each state side by side. */

import {
  Avatar,
  Button,
  Calendar,
  Capsule,
  Checkbox,
  Combobox,
  type ComboOption,
  CountBadge,
  DatePicker,
  Dialog,
  DragHandle,
  DurationInput,
  EmptyState,
  FileField,
  GlassPanel,
  IconButton,
  ImageField,
  Menu,
  MoonIcon,
  NumberInput,
  Popover,
  RecordTable,
  RichText,
  RichTextEditor,
  SegmentedControl,
  Select,
  Sheet,
  Skeleton,
  useConfirm,
  ViewSkeleton,
  StatBar,
  StatButton,
  StatusPill,
  StatusSteps,
  Stars,
  SunIcon,
  Switch,
  Tabs,
  Tag,
  TagInput,
  TextArea,
  TextInput,
  TimeList,
  useToast,
  ChatIcon,
  LockIcon,
  ClockIcon,
  PlusIcon,
  SearchIcon,
  FilterIcon,
  TrashIcon,
  PrintIcon,
  CartIcon,
  DocIcon,
  UsersIcon,
  ListIcon,
  KanbanIcon,
  CalendarIcon,
  BellIcon,
  switchTheme,
  type Theme,
} from "@modora/ui";
import { type ReactNode, useState } from "react";
import { FieldSections } from "./fields";
import { ShellSections } from "./extra";

export function Section({ id, title, children, note }: { id: string; title: string; children: ReactNode; note?: string }) {
  return (
    <section className="gallery-section md-paper" id={id} data-gallery={id} aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`}>{title}</h2>
      {note ? <p className="gallery-note">{note}</p> : null}
      <div className="gallery-states">{children}</div>
    </section>
  );
}

export function State({ label, children, wide = false }: { label: string; children: ReactNode; wide?: boolean }) {
  return (
    <div className={wide ? "gallery-state gallery-wide" : "gallery-state"}>
      <span className="gallery-label">{label}</span>
      <div className="gallery-sample">{children}</div>
    </div>
  );
}

const PEOPLE: ComboOption[] = [
  { key: 1, label: "Alice Martin", description: "Bluefin Logistics", avatar: { name: "Alice Martin" } },
  { key: 2, label: "Jonas Weber", description: "Berlin", avatar: { name: "Jonas Weber" } },
  { key: 3, label: "Mei Lin", description: "Cedar & Stone", avatar: { name: "Mei Lin" } },
  { key: 4, label: "Omar Haddad", description: "Dune Analytics", avatar: { name: "Omar Haddad" } },
];

const find = (text: string) =>
  Promise.resolve(PEOPLE.filter((person) => person.label.toLowerCase().includes(text.toLowerCase())));

function ThemeBar() {
  const [theme, setTheme] = useState<Theme>(() => (document.documentElement.dataset.theme as Theme) ?? "light");
  return (
    <Capsule className="gallery-bar" as="header">
      <strong className="gallery-brand">Modora components</strong>
      <nav aria-label="Sections" className="gallery-index">
        {["material", "buttons", "choices", "inputs", "status", "dates", "relations", "files", "layers", "feedback"].map((id) => (
          <a key={id} href={`#${id}`}>
            {id}
          </a>
        ))}
      </nav>
      <IconButton
        icon={theme === "dark" ? SunIcon : MoonIcon}
        label={theme === "dark" ? "Light theme" : "Dark theme"}
        onClick={() => {
          const next = theme === "dark" ? "light" : "dark";
          setTheme(next);
          switchTheme(next);
        }}
      />
    </Capsule>
  );
}

export function Gallery() {
  return (
    <div className="gallery">
      <ThemeBar />
      <main className="gallery-main">
        <Material />
        <Buttons />
        <Choices />
        <Inputs />
        <Status />
        <Dates />
        <Relations />
        <Files />
        <Layers />
        <Feedback />
        <FieldSections />
        <ShellSections />
      </main>
    </div>
  );
}

function Material() {
  return (
    <Section id="material" title="Material: GlassPanel, Capsule, paper" note="Glass is for floating layers only; long text sits on paper.">
      <State label="GlassPanel">
        <GlassPanel className="gallery-glass">A floating panel</GlassPanel>
      </State>
      <State label="GlassPanel float (menus, dialogs)">
        <GlassPanel float className="gallery-glass">
          Denser tint for text
        </GlassPanel>
      </State>
      <State label="Capsule">
        <Capsule>
          <IconButton icon={SearchIcon} label="Search" />
          <IconButton icon={FilterIcon} label="Filters" />
          <Button variant="primary" icon={PlusIcon}>
            New
          </Button>
        </Capsule>
      </State>
    </Section>
  );
}

function Buttons() {
  const [pressed, setPressed] = useState("chat");
  return (
    <Section id="buttons" title="Button, IconButton">
      <State label="Primary">
        <Button variant="primary">Confirm</Button>
      </State>
      <State label="Plain">
        <Button variant="plain">Discard</Button>
      </State>
      <State label="Danger">
        <Button variant="danger" icon={TrashIcon}>
          Delete
        </Button>
      </State>
      <State label="Link">
        <Button variant="link">Add a line</Button>
      </State>
      <State label="Disabled">
        <Button variant="primary" disabled>
          Confirm
        </Button>
      </State>
      <State label="Loading">
        <Button variant="primary" loading>
          Saving
        </Button>
      </State>
      <State label="Small">
        <Button size="sm" variant="plain">
          Today
        </Button>
      </State>
      <State label="Icon only">
        <IconButton icon={PrintIcon} label="Print" />
      </State>
      <State label="Opens to text on hover or focus" wide>
        <div className="gallery-row">
          {[
            ["chat", "Send message", ChatIcon],
            ["note", "Log note", LockIcon],
            ["activity", "Activity", ClockIcon],
          ].map(([key, label, icon]) => (
            <IconButton
              key={key as string}
              icon={icon as typeof ChatIcon}
              label={label as string}
              expand="hover"
              pressed={pressed === key}
              onClick={() => setPressed(key as string)}
            />
          ))}
        </div>
      </State>
      <State label="Always with text">
        <IconButton icon={BellIcon} label="Notifications" expand="always" />
      </State>
      <State label="With a count">
        <IconButton icon={BellIcon} label="Notifications" badge={3} />
      </State>
      <State label="Disabled">
        <IconButton icon={TrashIcon} label="Delete" tone="danger" disabled />
      </State>
    </Section>
  );
}

function Choices() {
  const [view, setView] = useState("list");
  const [tab, setTab] = useState("lines");
  const [on, setOn] = useState(true);
  const [check, setCheck] = useState(true);
  const [choice, setChoice] = useState<string | null>("eu");
  return (
    <Section id="choices" title="SegmentedControl, Tabs, Switch, Checkbox, Select">
      <State label="Segmented">
        <SegmentedControl
          label="View"
          value={view}
          onChange={setView}
          options={[
            { value: "list", label: "List", icon: ListIcon, iconOnly: true },
            { value: "kanban", label: "Kanban", icon: KanbanIcon, iconOnly: true },
            { value: "calendar", label: "Calendar", icon: CalendarIcon, iconOnly: true },
          ]}
        />
      </State>
      <State label="Segmented with text">
        <SegmentedControl
          label="Filter"
          value={view}
          onChange={setView}
          options={[
            { value: "list", label: "Draft", count: 4 },
            { value: "kanban", label: "Confirmed", count: 12 },
            { value: "calendar", label: "Done" },
          ]}
        />
      </State>
      <State label="Segmented disabled">
        <SegmentedControl label="Disabled" value="a" disabled onChange={() => {}} options={[{ value: "a", label: "One" }, { value: "b", label: "Two" }]} />
      </State>
      <State label="Tabs" wide>
        <Tabs
          label="Order"
          value={tab}
          onChange={setTab}
          tabs={[
            { value: "lines", label: "Lines" },
            { value: "info", label: "Other information" },
            { value: "notes", label: "Notes", count: 2 },
          ]}
        >
          <p className="gallery-note">The content of {tab}.</p>
        </Tabs>
      </State>
      <State label="Switch">
        <Switch checked={on} onChange={setOn} aria-label="Active" />
      </State>
      <State label="Switch off, with text">
        <Switch checked={false} onChange={() => {}} label="Archived" />
      </State>
      <State label="Switch disabled">
        <Switch checked disabled onChange={() => {}} aria-label="Locked" />
      </State>
      <State label="Checkbox">
        <Checkbox checked={check} onChange={setCheck} aria-label="Chosen" />
      </State>
      <State label="Round (list rows)">
        <Checkbox round checked onChange={() => {}} aria-label="Row chosen" />
      </State>
      <State label="Some chosen">
        <Checkbox checked={false} indeterminate onChange={() => {}} aria-label="All rows" />
      </State>
      <State label="Checkbox disabled">
        <Checkbox checked disabled onChange={() => {}} aria-label="Disabled" />
      </State>
      <State label="Select">
        <Select
          aria-label="Region"
          value={choice}
          onChange={setChoice}
          placeholder=""
          options={[
            { value: "eu", label: "Europe" },
            { value: "na", label: "North America" },
            { value: "ap", label: "Asia Pacific" },
          ]}
        />
      </State>
      <State label="Select empty, invalid">
        <Select aria-label="Region" value={null} invalid onChange={() => {}} options={[{ value: "eu", label: "Europe" }]} />
      </State>
      <State label="Select disabled">
        <Select aria-label="Region" value="eu" disabled onChange={() => {}} options={[{ value: "eu", label: "Europe" }]} />
      </State>
    </Section>
  );
}

function Inputs() {
  const [text, setText] = useState("Harbour Coffee Supply");
  const [amount, setAmount] = useState<number | null>(1250.5);
  const [hours, setHours] = useState<number | null>(1.75);
  const [notes, setNotes] = useState("<p>Deliver <b>before noon</b>.</p><ul><li>Ring twice</li></ul>");
  return (
    <Section id="inputs" title="TextInput, TextArea, NumberInput, DurationInput, RichTextEditor">
      <State label="Text">
        <TextInput aria-label="Name" value={text} onChange={(e) => setText(e.target.value)} />
      </State>
      <State label="Placeholder (empty)">
        <TextInput aria-label="Reference" placeholder="SO-0001" value="" onChange={() => {}} />
      </State>
      <State label="Prefix and suffix">
        <TextInput aria-label="Website" prefix="https://" suffix=".com" value="harbour" onChange={() => {}} />
      </State>
      <State label="Required and empty">
        <TextInput aria-label="Email" value="" required invalid onChange={() => {}} />
      </State>
      <State label="Invalid with text">
        <TextInput aria-label="Email" value="alice@" error="Not an email address" onChange={() => {}} />
      </State>
      <State label="Read-only">
        <TextInput aria-label="Code" value="SO-1048" readOnly />
      </State>
      <State label="Disabled">
        <TextInput aria-label="Code" value="SO-1048" disabled />
      </State>
      <State label="Text area">
        <TextArea aria-label="Description" rows={3} defaultValue={"Two lines\nof text"} />
      </State>
      <State label="Monospace (JSON)">
        <TextArea aria-label="Data" mono rows={3} defaultValue={'{\n  "size": 3\n}'} />
      </State>
      <State label="Number with currency">
        <NumberInput aria-label="Amount" value={amount} onChange={setAmount} digits={2} prefix="€" />
      </State>
      <State label="Integer with unit">
        <NumberInput aria-label="Quantity" value={12} integer onChange={() => {}} suffix="pcs" />
      </State>
      <State label="Number invalid">
        <NumberInput aria-label="Price" value={null} invalid onChange={() => {}} />
      </State>
      <State label="Duration">
        <DurationInput aria-label="Time spent" value={hours} onChange={setHours} />
      </State>
      <State label="Rich text" wide>
        <RichTextEditor label="Notes" value={notes} onChange={setNotes} placeholder="Write a note" />
      </State>
      <State label="Rich text, read-only" wide>
        <RichText html={notes} />
      </State>
    </Section>
  );
}

function Status() {
  const [state, setState] = useState("confirmed");
  const [stars, setStars] = useState(2);
  const steps = [
    { value: "draft", label: "Draft" },
    { value: "confirmed", label: "Confirmed" },
    { value: "done", label: "Done" },
  ];
  return (
    <Section id="status" title="StatusPill, StatusSteps, Stars">
      <State label="Pills">
        <div className="gallery-row">
          <StatusPill label="Draft" tone="grey" />
          <StatusPill label="Confirmed" tone="blue" />
          <StatusPill label="Done" tone="green" />
          <StatusPill label="Cancelled" tone="red" />
          <StatusPill label="Waiting" tone="amber" />
        </div>
      </State>
      <State label="Steps, clickable" wide>
        <StatusSteps label="State" steps={steps} value={state} onChange={setState} />
      </State>
      <State label="Steps, read-only" wide>
        <StatusSteps label="State" steps={steps} value="draft" />
      </State>
      <State label="Stars">
        <Stars label="Priority" value={stars} onChange={setStars} />
      </State>
      <State label="Stars, none">
        <Stars label="Priority" value={0} onChange={() => {}} />
      </State>
      <State label="Stars, read-only">
        <Stars label="Priority" value={3} />
      </State>
    </Section>
  );
}

function Dates() {
  const [day, setDay] = useState<string | null>("2026-12-15");
  const [time, setTime] = useState<string | null>("09:30");
  return (
    <Section id="dates" title="DatePicker, Calendar, TimeList">
      <State label="Date">
        <DatePicker label="Order date" value={day} onChange={setDay} locale="en-US" today="2026-12-15" />
      </State>
      <State label="Date and time">
        <DatePicker label="Meeting" value={day} time={time} onChange={(d, t) => { setDay(d); setTime(t ?? null); }} withTime locale="en-US" today="2026-12-15" />
      </State>
      <State label="Empty">
        <DatePicker label="Due date" value={null} onChange={() => {}} locale="en-US" />
      </State>
      <State label="Invalid">
        <DatePicker label="Due date" value={null} invalid onChange={() => {}} locale="en-US" />
      </State>
      <State label="Read-only">
        <DatePicker label="Created" value="2026-11-02" readOnly onChange={() => {}} locale="en-US" />
      </State>
      <State label="Calendar">
        <div className="gallery-inline-layer md-glass md-glass-float">
          <Calendar value={day} onPick={setDay} locale="en-US" today="2026-12-15" />
        </div>
      </State>
      <State label="Times">
        <div className="gallery-inline-layer md-glass md-glass-float gallery-times">
          <TimeList value={time} onPick={setTime} locale="en-US" />
        </div>
      </State>
    </Section>
  );
}

function Relations() {
  const [person, setPerson] = useState<ComboOption | null>(PEOPLE[0]);
  const [tags, setTags] = useState([
    { key: 1, label: "VIP", tone: 6 },
    { key: 2, label: "Wholesale", tone: 2 },
    { key: 3, label: "Coffee", tone: 4 },
  ]);
  const [rows, setRows] = useState([
    { id: 1, product: "Espresso beans 1 kg", qty: 4, price: 18.5 },
    { id: 2, product: "Paper cups (100)", qty: 10, price: 6.2 },
    { id: 3, product: "Oat milk 1 l", qty: 12, price: 2.4 },
  ]);
  return (
    <Section id="relations" title="Combobox, Avatar, TagInput, Tag, RecordTable, DragHandle">
      <State label="Combobox">
        <Combobox
          label="Customer"
          value={person?.label ?? ""}
          load={find}
          onSelect={setPerson}
          extras={(text) => [
            ...(text ? [{ key: "create", label: `Create “${text}”`, icon: PlusIcon, onSelect: () => {} }] : []),
            { key: "more", label: "Search more…", icon: SearchIcon, onSelect: () => {} },
          ]}
        />
      </State>
      <State label="Combobox empty">
        <Combobox label="Salesperson" value="" placeholder="Choose a person" load={find} onSelect={() => {}} />
      </State>
      <State label="Combobox invalid">
        <Combobox label="Customer" value="" invalid load={find} onSelect={() => {}} />
      </State>
      <State label="Combobox disabled">
        <Combobox label="Customer" value="Alice Martin" disabled load={find} onSelect={() => {}} />
      </State>
      <State label="Avatars">
        <div className="gallery-row">
          <Avatar name="Alice Martin" />
          <Avatar name="Jonas Weber" presence="online" />
          <Avatar name="Mei Lin" presence="away" size={44} />
          <Avatar name="Omar Haddad" size={28} />
        </div>
      </State>
      <State label="Tags">
        <div className="gallery-row">
          {["grey", "blue", "teal", "green", "amber", "orange", "red", "violet", "pink"].map((tone) => (
            <Tag key={tone} label={tone} tone={tone as "grey"} />
          ))}
        </div>
      </State>
      <State label="Tag input" wide>
        <TagInput
          label="Tags"
          tags={tags}
          load={(text) =>
            Promise.resolve(
              ["Retail", "Online", "Partner"].filter((name) => name.toLowerCase().includes(text.toLowerCase())).map((name, i) => ({ key: 10 + i, label: name, tone: i + 1 })),
            )
          }
          onAdd={(option) => setTags([...tags, { key: Number(option.key), label: option.label, tone: Number(option.tone ?? 0) }])}
          onRemove={(key) => setTags(tags.filter((tag) => tag.key !== key))}
        />
      </State>
      <State label="Tag input, read-only">
        <TagInput label="Tags" tags={tags} readOnly onAdd={() => {}} onRemove={() => {}} load={() => Promise.resolve([])} />
      </State>
      <State label="Rows with handles" wide>
        <RecordTable
          label="Lines"
          rows={rows}
          rowKey={(row) => row.id}
          onMove={(from, to) => {
            const next = [...rows];
            const [moved] = next.splice(from, 1);
            next.splice(to, 0, moved);
            setRows(next);
          }}
          onRemove={(row) => setRows(rows.filter((r) => r !== row))}
          onAdd={() => setRows([...rows, { id: Date.now(), product: "", qty: 1, price: 0 }])}
          columns={[
            { key: "product", header: "Product", cell: (row) => <TextInput aria-label="Product" defaultValue={row.product} /> },
            { key: "qty", header: "Quantity", align: "end", width: "110px", cell: (row) => <NumberInput aria-label="Quantity" value={row.qty} integer onChange={() => {}} /> },
            { key: "price", header: "Price", align: "end", width: "120px", cell: (row) => row.price.toFixed(2) },
          ]}
        />
      </State>
      <State label="Empty table" wide>
        <RecordTable label="Lines" rows={[]} rowKey={() => 0} columns={[{ key: "a", header: "Product", cell: () => null }]} empty="No lines yet" onAdd={() => {}} />
      </State>
      <State label="Handle alone">
        <DragHandle label="Move line 1" />
      </State>
    </Section>
  );
}

function Files() {
  const [file, setFile] = useState<{ name: string; size: number } | null>({ name: "quote-SO-1048.pdf", size: 184_320 });
  return (
    <Section id="files" title="FileField, ImageField, StatButton">
      <State label="File">
        <FileField label="Quote" fileName={file?.name ?? null} size={file?.size} href="#" onFile={(f) => setFile({ name: f.name, size: f.size })} onRemove={() => setFile(null)} />
      </State>
      <State label="No file (drop area)">
        <FileField label="Contract" fileName={null} onFile={() => {}} />
      </State>
      <State label="File, read-only">
        <FileField label="Quote" fileName="quote.pdf" size={2048} href="#" readOnly />
      </State>
      <State label="Ready to save">
        <FileField label="Quote" fileName="new-quote.pdf" note="Ready to save" onFile={() => {}} />
      </State>
      <State label="Image, empty">
        <ImageField label="Photo" src={null} onFile={() => {}} />
      </State>
      <State label="Image, initials, round">
        <ImageField label="Photo" src={null} round fallback={<Avatar name="Alice Martin" size={96} />} />
      </State>
      <State label="Related records" wide>
        <StatBar>
          <StatButton icon={CartIcon} value={12} label="Orders" />
          <StatButton icon={DocIcon} value="€ 4,820" label="Invoiced" />
          <StatButton icon={UsersIcon} value={3} label="Contacts" />
          <StatButton icon={ChatIcon} value={null} label="Messages" />
          <StatButton icon={DocIcon} value={0} label="Contracts" disabled />
        </StatBar>
      </State>
    </Section>
  );
}

function Layers() {
  const [dialog, setDialog] = useState(false);
  const [sheet, setSheet] = useState(false);
  const confirm = useConfirm();
  const toast = useToast();
  return (
    <Section id="layers" title="Popover, Menu, Dialog, ConfirmDialog, Sheet">
      <State label="Popover">
        <Popover trigger={<Button variant="plain">Open popover</Button>} label="Details">
          <p className="gallery-note">A popover on glass, with any content.</p>
        </Popover>
      </State>
      <State label="Menu">
        <Menu
          label="Print"
          trigger={<Button variant="plain" icon={PrintIcon}>Print</Button>}
          entries={[
            { type: "label", label: "Reports" },
            { label: "Quotation", icon: DocIcon, onSelect: () => {} },
            { label: "Delivery slip", icon: DocIcon, onSelect: () => {} },
            { type: "separator" },
            { label: "Delete", icon: TrashIcon, danger: true, onSelect: () => {} },
            { label: "Archived", disabled: true, onSelect: () => {} },
          ]}
        />
      </State>
      <State label="Dialog (a sheet on phones)">
        <Button variant="plain" onClick={() => setDialog(true)}>
          Open dialog
        </Button>
        <Dialog
          open={dialog}
          onOpenChange={setDialog}
          title="Discard changes?"
          description="The order has changes that are not saved."
          size="sm"
          actions={
            <>
              <Button variant="plain" onClick={() => setDialog(false)}>
                Keep editing
              </Button>
              <Button variant="danger" onClick={() => setDialog(false)}>
                Discard
              </Button>
            </>
          }
        />
      </State>
      <State label="Confirm (danger, plain, failing action)">
        <div className="gallery-row">
          <Button
            variant="danger"
            icon={TrashIcon}
            onClick={async () => {
              const ok = await confirm({ title: "Delete 3 orders?", message: "This cannot be undone.", confirmLabel: "Delete", tone: "danger" });
              toast.show(ok ? "Deleted" : "Kept");
            }}
          >
            Delete 3
          </Button>
          <Button variant="plain" onClick={() => confirm({ title: "Send the quotation to Bluefin Logistics?", message: "They get it by email with the PDF attached.", confirmLabel: "Send" })}>
            Send
          </Button>
          <Button
            variant="plain"
            onClick={() =>
              confirm({
                title: "Archive this order?",
                tone: "warning",
                confirmLabel: "Archive",
                action: () => new Promise((_, reject) => setTimeout(() => reject(new Error("The order has open deliveries.")), 900)),
              })
            }
          >
            Archive (fails)
          </Button>
        </div>
      </State>
      <State label="Sheet">
        <Button variant="plain" onClick={() => setSheet(true)}>
          Open sheet
        </Button>
        <Sheet open={sheet} onOpenChange={setSheet} title="Filters">
          <p className="gallery-note">A panel from the side.</p>
        </Sheet>
      </State>
    </Section>
  );
}

function Feedback() {
  const toast = useToast();
  return (
    <Section id="feedback" title="Toast, CountBadge, EmptyState, Skeleton, ViewSkeleton">
      <State label="Toasts">
        <div className="gallery-row">
          <Button variant="plain" onClick={() => toast.show({ message: "Order saved", tone: "success" })}>
            Saved
          </Button>
          <Button variant="plain" onClick={() => toast.show({ message: "3 orders deleted", action: { label: "Undo", onClick: () => {} } })}>
            With Undo
          </Button>
        </div>
      </State>
      <State label="Toast (as shown)">
        <div className="md-glass md-glass-float md-toast gallery-static-toast" role="presentation">
          <span className="md-toast-text">3 orders deleted</span>
          <button type="button" className="md-toast-action">
            Undo
          </button>
        </div>
      </State>
      <State label="Counts">
        <div className="gallery-row">
          <CountBadge count={3} />
          <CountBadge count={42} />
          <CountBadge count={140} />
        </div>
      </State>
      <State label="Empty" wide>
        <EmptyState icon={CartIcon} title="No orders yet" action={<Button variant="primary" icon={PlusIcon}>New order</Button>}>
          Orders you create or import show here.
        </EmptyState>
      </State>
      <State label="Loading" wide>
        <Skeleton lines={4} />
      </State>
      <State label="Loading a list" wide>
        <ViewSkeleton kind="list" />
      </State>
      <State label="Loading a form" wide>
        <ViewSkeleton kind="form" />
      </State>
      <State label="Loading a kanban" wide>
        <ViewSkeleton kind="kanban" />
      </State>
    </Section>
  );
}
