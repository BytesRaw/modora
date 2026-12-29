// SPDX-License-Identifier: Apache-2.0
/** The settings of the chosen part of a form in the studio: its label, help and look, and
 * when it is hidden, read-only or required. */

import { t } from "@modora/i18n";
import type { FieldInfo, Fields } from "@modora/core";
import { Button, Field as Labelled, SegmentedControl, Select, Switch, TextInput } from "@modora/ui";
import { type ReactNode, useEffect, useState } from "react";
import { type CustomFilter, CustomFilterDialog, filterDomain, filterLabel } from "../custom-filter";
import { ButtonSettings } from "./button";
import type { Item, Placed } from "./layout";
import { AGGREGATES } from "./tiles";

/** When something holds: always, never, or for records matching rules. */
type Condition = boolean | { when: unknown[]; filter?: CustomFilter };

export type Settings = Record<string, unknown>;

/** Other ways to show a field, by its type; the first choice of the list is the usual one. */
const WIDGETS: Record<string, { value: string; label: string }[]> = {
  char: [{ value: "email", label: t("Email address") }, { value: "badge", label: t("Badge") }],
  selection: [{ value: "badge", label: t("Badge") }, { value: "priority", label: t("Stars") }],
  float: [{ value: "float_time", label: t("Hours and minutes") }],
  many2one: [{ value: "many2one_avatar", label: t("Name with a picture") }],
  many2many: [{ value: "many2many_tags", label: t("Tags") }, { value: "many2many_list", label: t("List") }],
  binary: [{ value: "image", label: t("Picture") }],
};
const TYPED = new Set(["char", "text", "html", "integer", "float", "monetary", "date", "datetime", "many2one"]);

export const KIND_NAMES: Record<string, string> = { field: t("Field"), group: t("Group"), page: t("Tab"), notebook: t("Tabs"), separator: t("Line"), button: t("Button"), stat_button: t("Counter"), filter: "Filter", group_by: t("Grouping"), kpi: t("Number"), tile: t("Chart or list") };

/** The views that are edited part by part, in their order. */
export type ScreenType = "list" | "kanban" | "search" | "calendar" | "pivot" | "graph" | "dashboard";
/** Of these a part has no conditions: it is there or it is not. */
const WHOLE = new Set(["search", "calendar", "pivot", "graph", "dashboard"]);
const INTERVALS = [{ value: "day", label: t("Day") }, { value: "week", label: t("Week") }, { value: "month", label: t("Month") }, { value: "quarter", label: t("Quarter") }, { value: "year", label: t("Year") }];

/** A text saved when it is left or Enter is pressed. */
function LineInput({ label, value, placeholder, onSave }: { label: string; value: string; placeholder?: string; onSave: (value: string) => void }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  const save = () => text.trim() !== value && onSave(text.trim());
  return (
    <Labelled label={label}>
      <TextInput
        block
        value={text}
        placeholder={placeholder}
        onChange={(event) => setText(event.target.value)}
        onBlur={save}
        onKeyDown={(event) => {
          if (event.key === "Enter") {
            event.preventDefault();
            save();
          }
        }}
      />
    </Labelled>
  );
}

const CONDITIONS = [
  { name: "invisible", label: t("Hidden"), title: t("Hide it when") },
  { name: "readonly", label: t("Read-only"), title: t("Make it read-only when") },
  { name: "required", label: t("Required"), title: t("Require it when") },
];

function ConditionInput(props: { label: string; title: string; value: Condition | undefined; written: string | undefined; fields: Fields; onChange: (value: Condition) => void }) {
  const { label, title, value, written, fields, onChange } = props;
  const [asking, setAsking] = useState(false);
  const rules = typeof value === "object" ? value : null;
  const mode = rules || (value === undefined && written) ? "when" : value ? "always" : "never";
  return (
    <div className="md-studio-condition" role="group" aria-label={label}>
      <span className="md-field-label">{label}</span>
      <SegmentedControl
        size="sm"
        label={label}
        value={mode}
        options={[{ value: "never", label: t("Never") }, { value: "always", label: t("Always") }, { value: "when", label: t("When…") }]}
        onChange={(next) => (next === "when" ? setAsking(true) : onChange(next === "always"))}
      />
      {mode === "when" ? (
        <p className="md-field-hint">
          {rules ? (rules.filter ? filterLabel(rules.filter, fields) : t("Rules made elsewhere")) : <code>{written}</code>}{" "}
          <button type="button" className="md-link" onClick={() => setAsking(true)}>
            {rules ? t("Change") : t("Replace")}
          </button>
        </p>
      ) : null}
      {asking ? (
        <CustomFilterDialog
          fields={fields}
          condition={title}
          filter={rules?.filter}
          onClose={() => setAsking(false)}
          onApply={(filter) => {
            setAsking(false);
            onChange({ when: filterDomain(filter, fields), filter });
          }}
        />
      ) : null}
    </div>
  );
}

const NUMERIC = new Set(["integer", "float", "monetary"]);
const TOTALS = [{ value: "sum", label: t("Sum") }, { value: "avg", label: t("Average") }];
const AT_FIRST = [{ value: "shown", label: t("Shown") }, { value: "hide", label: t("Offered") }];

export interface PartSettingsProps {
  /** The kind of view the part is in; without it, a form. */
  view?: "form" | ScreenType;
  /** Changes what a filter finds. */
  onRules?: () => void;
  placed: Placed;
  item: Item;
  /** The model of the records the view shows. */
  model: string;
  fields: Fields;
  models: Record<string, Fields>;
  /** What the studio set on it, else the attributes the view has. */
  set: Settings;
  /** The conditions modules wrote, as expressions. */
  written: Record<string, string>;
  /** Whether the studio changed it, so there is something to take back. */
  changed: boolean;
  label: string;
  onChange: (set: Settings) => void;
  onRestore: () => void;
  onRemove: () => void;
  onStep: (delta: -1 | 1) => void;
  canStep: (delta: -1 | 1) => boolean;
  /** Of a field with lines, the views it shows them with; of a tile, what it is about. */
  lines?: ReactNode;
}

export function PartSettings(props: PartSettingsProps) {
  const { placed, item, fields, set, written, changed, label, onChange, view = "form" } = props;
  const { node } = placed;
  const field: FieldInfo | undefined = item.tag === "field" ? fields[item.name ?? ""] : undefined;
  const attr = (name: string) => (name in set ? set[name] : typeof node.attrs[name] === "object" ? undefined : node.attrs[name]);
  const text = (name: string) => String(attr(name) ?? "");
  const widgets = field ? (WIDGETS[field.type] ?? []) : [];
  const widget = text("widget");
  const total = attr("sum") ? "sum" : attr("avg") ? "avg" : null;
  const known = !widget || widgets.some((one) => one.value === widget);
  return (
    <section className="md-studio-settings" aria-label={t("{label} settings", { label })}>
      <h2>{label}</h2>
      <p className="md-field-hint">
        {KIND_NAMES[item.tag] ?? item.tag}
        {item.name && !item.name.startsWith("studio_") ? <> <code>{item.name}</code></> : null}
      </p>
      {item.tag !== "notebook" && view !== "kanban" ? (
        <LineInput
          label={["group", "page", "separator", "kpi", "tile"].includes(item.tag) ? t("Title") : t("Label")}
          value={text("string")}
          placeholder={field?.string ?? fields[String(node.attrs.field ?? "")]?.string}
          onSave={(value) => onChange({ string: value || (["field", "group_by", "filter"].includes(item.tag) ? null : "") })}
        />
      ) : null}
      {props.onRules ? <Button size="sm" onClick={props.onRules}>{set.rules || !node.attrs.domain ? t("Change what it finds…") : t("Replace what it finds…")}</Button> : null}
      {item.tag === "button" || item.tag === "stat_button" ? (
        <ButtonSettings model={props.model} fields={fields} models={props.models} counter={item.tag === "stat_button"} set={set} text={text} onChange={onChange} />
      ) : null}
      {field && (view === "list" || view === "kanban") && widgets.length && known ? (
        <Labelled label={t("Show as")}>
          <Select value={widget || null} placeholder={t("As usual")} options={widgets} onChange={(value) => onChange({ widget: value })} />
        </Labelled>
      ) : null}
      {field && view === "list" ? (
        <>
          {NUMERIC.has(field.type) ? (
            <Labelled label={t("Below the column")}>
              <Select value={total} placeholder={t("Nothing")} options={TOTALS} onChange={(value) => onChange({ sum: value === "sum" ? t("Total") : "", avg: value === "avg" ? t("Average") : "" })} />
            </Labelled>
          ) : null}
          <div className="md-studio-condition">
            <span className="md-field-label">{t("At first")}</span>
            <SegmentedControl size="sm" label={t("At first")} value={attr("optional") === "hide" ? "hide" : "shown"} options={AT_FIRST} onChange={(value) => onChange({ optional: value === "hide" ? "hide" : node.attrs.optional ? "show" : null })} />
            <p className="md-field-hint">{t("Offered: each user can show it with the columns button.")}</p>
          </div>
        </>
      ) : null}
      {field && view === "form" ? (
        <>
          <LineInput label={t("Help")} value={text("help")} placeholder={field.help ?? undefined} onSave={(value) => onChange({ help: value || null })} />
          {TYPED.has(field.type) ? <LineInput label={t("Shown while empty")} value={text("placeholder")} onSave={(value) => onChange({ placeholder: value || null })} /> : null}
          {widgets.length && known ? (
            <Labelled label={t("Show as")}>
              <Select value={widget || null} placeholder={t("As usual")} options={widgets} onChange={(value) => onChange({ widget: value })} />
            </Labelled>
          ) : null}
          <Switch label={t("Without its label")} checked={Boolean(attr("nolabel"))} onChange={(on) => onChange({ nolabel: on || null })} />
        </>
      ) : null}
      {field && view === "calendar" && ["selection", "many2one"].includes(field.type) ? (
        <Switch label={t("Filters beside the calendar")} checked={Boolean(attr("filter"))} onChange={(on) => onChange({ filter: on })} />
      ) : null}
      {field && (view === "pivot" || view === "graph") && node.attrs.role === "measure" ? (
        <SegmentedControl size="sm" label={t("Added up as")} value={text("aggregate") || "sum"} options={AGGREGATES} onChange={(aggregate) => onChange({ aggregate })} />
      ) : null}
      {field && (view === "pivot" || view === "graph") && node.attrs.role !== "measure" && ["date", "datetime"].includes(field.type) ? (
        <Labelled label={t("By")}>
          <Select value={text("interval") || "month"} options={INTERVALS} onChange={(interval) => interval && onChange({ interval })} />
        </Labelled>
      ) : null}
      {props.lines}
      {/* a button made here says on which records it is there */}
      {(WHOLE.has(view) || set.does ? [] : CONDITIONS).filter((one) => one.name === "invisible" || (view === "form" && field && !field.readonly)).map((one) => (
        <ConditionInput
          key={one.name}
          label={one.label}
          title={one.title}
          fields={fields}
          value={attr(one.name) as Condition | undefined}
          written={written[one.name]}
          onChange={(value) => onChange({ [one.name]: value })}
        />
      ))}
      <div className="md-studio-actions">
        <Button size="sm" disabled={!props.canStep(-1)} onClick={() => props.onStep(-1)}>{t("Move up")}</Button>
        <Button size="sm" disabled={!props.canStep(1)} onClick={() => props.onStep(1)}>{t("Move down")}</Button>
        {changed ? <Button size="sm" onClick={props.onRestore}>{t("As its module has it")}</Button> : null}
        <Button size="sm" variant="danger" onClick={props.onRemove}>{t("Remove")}</Button>
      </div>
    </section>
  );
}
