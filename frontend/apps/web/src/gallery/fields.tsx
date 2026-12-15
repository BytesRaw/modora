// SPDX-License-Identifier: Apache-2.0
/** The field widgets in the gallery (PLAN P16.3): every field type and widget, editable,
 * read-only, required and empty, and invalid, through the same registry the views use. */

import type { FieldInfo } from "@modora/core";
import type { Scope } from "@modora/expr";
import { type FieldProps, widgetFor } from "@modora/fields";
import { type ComponentType, useState } from "react";
import { Section } from "./sections";

/** A 2×2 picture (PNG), as an image field holds a new upload. */
const PICTURE =
  "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGNk+M/AwMDAxMDAwMDAAAAhfwIBnWPNUgAAAABJRU5ErkJggg==";

interface Sample {
  /** What the row shows: the type, and the widget when not the type's own. */
  title: string;
  name: string;
  field: Partial<FieldInfo> & { type: string };
  value: unknown;
  /** The value of the invalid state (default: `value`). */
  bad?: unknown;
  attrs?: Record<string, unknown>;
  /** Other values of the record (a file's name). */
  values?: Record<string, unknown>;
  /** Needs the room of two states (the status bar). */
  wide?: boolean;
}

const STATES = [
  { key: "edit", label: "Editable" },
  { key: "read", label: "Read-only" },
  { key: "required", label: "Required, empty" },
  { key: "invalid", label: "Invalid" },
] as const;

const ORDER_STATES: [string, string][] = [
  ["draft", "Quotation"],
  ["sent", "Sent"],
  ["sale", "Sales order"],
  ["done", "Locked"],
];

const GROUPS: { id: string; title: string; note: string; samples: Sample[] }[] = [
  {
    id: "fields-text",
    title: "Fields: text",
    note: "char, email, password, text, html and json. Typing commits on blur or Enter (Ctrl+Enter in several lines).",
    samples: [
      { title: "char", name: "name", field: { type: "char", string: "Name" }, value: "Bluefin Logistics" },
      { title: "char · email", name: "email", field: { type: "char", string: "Email" }, value: "orders@bluefin.example", attrs: { widget: "email" } },
      { title: "char · password", name: "secret", field: { type: "char", string: "Secret" }, value: "s3cret", attrs: { options: { password: true } } },
      { title: "text", name: "note", field: { type: "text", string: "Note" }, value: "Deliver to the back door.\nCall ahead." },
      { title: "html", name: "body", field: { type: "html", string: "Body" }, value: "<p>Thanks for the <b>quick</b> reply. <a href=\"https://example.com\">Details</a></p>" },
      { title: "json", name: "data", field: { type: "json", string: "Data" }, value: { rush: true, dock: 4 } },
    ],
  },
  {
    id: "fields-numbers",
    title: "Fields: numbers",
    note: "integer, float, monetary and float_time, in the user's format. Arrow keys step, Shift steps by ten.",
    samples: [
      { title: "integer", name: "qty", field: { type: "integer", string: "Quantity" }, value: 42 },
      { title: "float", name: "weight", field: { type: "float", string: "Weight", digits: [16, 3] }, value: 1234.5 },
      { title: "monetary", name: "total", field: { type: "monetary", string: "Total" }, value: 98250.75 },
      { title: "float · float_time", name: "hours", field: { type: "float", string: "Hours" }, value: 8.5, attrs: { widget: "float_time" } },
    ],
  },
  {
    id: "fields-choices",
    title: "Fields: choices",
    note: "boolean as a switch (a check box in lists), selection, badge, priority and the status bar.",
    samples: [
      { title: "boolean", name: "active", field: { type: "boolean", string: "Active" }, value: true },
      { title: "boolean · checkbox", name: "is_company", field: { type: "boolean", string: "Is a company" }, value: true, attrs: { widget: "checkbox" } },
      { title: "selection", name: "state", field: { type: "selection", string: "Status", selection: ORDER_STATES }, value: "sent" },
      { title: "selection · badge", name: "state_badge", field: { type: "selection", string: "Status", selection: ORDER_STATES }, value: "sale", attrs: { widget: "badge" } },
      {
        title: "selection · priority",
        name: "priority",
        field: { type: "selection", string: "Priority", selection: [["0", "Normal"], ["1", "Good"], ["2", "Very good"], ["3", "Excellent"]] },
        value: "2",
        attrs: { widget: "priority" },
      },
      {
        title: "selection · statusbar",
        name: "state_bar",
        field: { type: "selection", string: "Status", selection: ORDER_STATES },
        value: "sent",
        attrs: { widget: "statusbar", options: { clickable: true } },
        wide: true,
      },
    ],
  },
  {
    id: "fields-dates",
    title: "Fields: dates",
    note: "date and datetime: typed in the user's format or picked; datetimes in the user's time zone.",
    samples: [
      { title: "date", name: "date", field: { type: "date", string: "Date" }, value: "2026-12-15" },
      { title: "datetime", name: "moment", field: { type: "datetime", string: "Meeting" }, value: "2026-12-15 09:30:00" },
    ],
  },
  {
    id: "fields-files",
    title: "Fields: files",
    note: "binary (name, size, download, replace, remove, drop) and image (preview, initials without one).",
    samples: [
      { title: "binary", name: "file", field: { type: "binary", string: "Contract" }, value: 248_320, attrs: { filename: "file_name" }, values: { file_name: "contract-2026.pdf" } },
      { title: "binary · image", name: "image", field: { type: "binary", string: "Picture" }, value: PICTURE, attrs: { widget: "image", options: { size: 72 } }, values: { name: "Bluefin Logistics" } },
    ],
  },
];

function Sampled({ sample, state }: { sample: Sample; state: (typeof STATES)[number]["key"] }) {
  const initial = state === "required" ? (sample.field.type === "binary" ? null : false) : state === "invalid" ? (sample.bad ?? sample.value) : sample.value;
  const [value, setValue] = useState<unknown>(initial);
  const field: FieldInfo = {
    string: sample.name,
    help: null,
    required: state === "required",
    readonly: false,
    store: true,
    sortable: true,
    groupable: false,
    ...sample.field,
  };
  const Widget = widgetFor(sample.attrs?.widget as string | undefined, field.type) as ComponentType<FieldProps>;
  const values = { ...sample.values, [sample.name]: value };
  return (
    <Widget
      name={sample.name}
      value={value}
      field={field}
      attrs={{ ...sample.attrs, string: `${field.string} (${state})` }}
      readonly={state === "read"}
      required={state === "required"}
      invalid={state === "invalid"}
      mode="form"
      record={{ model: "gallery.sample", id: null, values, scope: values as Scope }}
      onChange={setValue}
      domain={[]}
      context={{}}
      models={{}}
      subviews={{}}
    />
  );
}

export function FieldSections() {
  return (
    <>
      {GROUPS.map((group) => (
        <Section key={group.id} id={group.id} title={group.title} note={group.note}>
          <div className="gallery-fields" role="table" aria-label={group.title}>
            <div className="gallery-fields-head" role="row">
              <span role="columnheader">Field</span>
              {STATES.map((state) => (
                <span key={state.key} role="columnheader">
                  {state.label}
                </span>
              ))}
            </div>
            {group.samples.map((sample) => (
              <div key={sample.title} className="gallery-fields-row" role="row" data-wide={sample.wide || undefined}>
                <span className="gallery-label" role="rowheader">
                  {sample.title}
                </span>
                {STATES.map((state) => (
                  <div key={state.key} className="gallery-fields-cell" role="cell" data-state={state.label}>
                    <Sampled sample={sample} state={state.key} />
                  </div>
                ))}
              </div>
            ))}
          </div>
        </Section>
      ))}
    </>
  );
}
