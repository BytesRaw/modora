// SPDX-License-Identifier: Apache-2.0
/** The numbers, charts and lists of a dashboard in the studio (ARCHITECTURE §6.6): what each
 * is about, which records it counts, and a new one. What a chart or list shows is changed in
 * its own editor. */

import type { ArchNode, FieldInfo, Fields } from "@modora/core";
import { Button, Dialog, Field as Labelled, SegmentedControl, Select, TextInput } from "@modora/ui";
import { type FormEvent, useId, useMemo, useState } from "react";
import { type CustomFilter, CustomFilterDialog, filterDomain, filterLabel, labelled } from "../custom-filter";
import { BUTTON_ICONS, useChoices, useFields } from "./button";
import { newNode } from "./layout";
import type { Settings } from "./settings";

export type TileType = "graph" | "pivot" | "list";

export const TILE_NAMES: Record<TileType, string> = { graph: "chart", pivot: "pivot table", list: "list" };

const NUMBERS = new Set(["integer", "float", "monetary"]);
const DATES = new Set(["date", "datetime"]);
export const isMeasure = (name: string, field: FieldInfo) => name !== "id" && field.store && NUMBERS.has(field.type);
const isDate = (_name: string, field: FieldInfo) => field.store && DATES.has(field.type);
const isGroup = (name: string, field: FieldInfo) => name !== "id" && field.groupable;

export const AGGREGATES = [{ value: "sum", label: "Sum" }, { value: "avg", label: "Average" }, { value: "min", label: "Lowest" }, { value: "max", label: "Highest" }];
const PERIODS = [{ value: "day", label: "This day" }, { value: "week", label: "This week" }, { value: "month", label: "This month" }, { value: "quarter", label: "This quarter" }, { value: "year", label: "This year" }];
const LASTS = ["7 days", "30 days", "8 weeks", "3 months", "6 months", "12 months", "5 years"];
const WIDTHS = ["1", "2", "3", "4"].map((value) => ({ value, label: value }));

export interface TileSettingsProps {
  node: ArchNode;
  set: Settings;
  /** What it is about, in words, and the fields of that. */
  about: string;
  fields: Fields;
  onChange: (set: Settings) => void;
  /** Goes to the editor of the view that a tile holds. */
  onInside: () => void;
}

export function TileSettings({ node, set, about, fields, onChange, onInside }: TileSettingsProps) {
  const [choosing, setChoosing] = useState(false);
  const attr = (name: string) => (name in set ? set[name] : node.attrs[name]);
  const text = (name: string) => String(attr(name) ?? "") || null;
  const rules = set.rules as CustomFilter | undefined;
  const domain = attr("domain");
  const all = !rules && (!domain || (Array.isArray(domain) && !domain.length));
  const dates = labelled(fields, isDate);
  const kpi = node.tag === "kpi";
  const [measure, date, last] = [text("measure"), text("date"), text("last")];
  return (
    <>
      <p className="md-field-hint">About: {about}</p>
      <div className="md-studio-condition" role="group" aria-label="Which records">
        <span className="md-field-label">Which records</span>
        <p className="md-field-hint">
          {rules ? `Records where ${filterLabel(rules, fields)}` : all ? "All records" : "Those its module chose"}{" "}
          <button type="button" className="md-link" onClick={() => setChoosing(true)}>{all ? "Only some…" : rules ? "Change" : "Replace"}</button>{" "}
          {all ? null : <button type="button" className="md-link" onClick={() => onChange({ domain: [], rules: null })}>All records</button>}
        </p>
      </div>
      {kpi ? (
        <>
          <Labelled label="Shows">
            <Select value={measure} placeholder="How many there are" options={labelled(fields, isMeasure)} onChange={(name) => onChange(name ? { measure: name } : { measure: "", aggregate: "" })} />
          </Labelled>
          {measure ? (
            <SegmentedControl size="sm" label="Added up as" value={text("aggregate") ?? "sum"} options={AGGREGATES} onChange={(aggregate) => onChange({ aggregate })} />
          ) : null}
          <Labelled label="In a period, by" hint={date ? "It is compared with the period before." : undefined}>
            <Select value={date} placeholder="Of all time" options={dates} onChange={(name) => onChange(name ? { date: name } : { date: "", period: "" })} />
          </Labelled>
          {date ? (
            <>
              <Labelled label="Period">
                <Select value={text("period") ?? "month"} options={PERIODS} onChange={(period) => period && onChange({ period })} />
              </Labelled>
              <SegmentedControl size="sm" label="Better when" value={text("good") ?? "up"} options={[{ value: "up", label: "More is better" }, { value: "down", label: "Less is better" }]} onChange={(good) => onChange({ good })} />
            </>
          ) : null}
          <Labelled label="Icon">
            <Select value={text("icon")} placeholder="None" options={Object.entries(BUTTON_ICONS).map(([value, label]) => ({ value, label }))} onChange={(icon) => onChange({ icon: icon ?? "" })} />
          </Labelled>
        </>
      ) : (
        <>
          <Button size="sm" onClick={onInside}>Change its {TILE_NAMES[node.children[0]?.tag as TileType] ?? "view"}…</Button>
          <div className="md-studio-condition">
            <span className="md-field-label">Columns wide</span>
            <SegmentedControl size="sm" label="Columns wide" value={String(attr("width") ?? 1)} options={WIDTHS} onChange={(width) => onChange({ width: Number(width) })} />
          </div>
          <Labelled label="Only the last">
            <Select
              value={last}
              placeholder="All of them"
              options={[...new Set([...(last ? [last] : []), ...LASTS])].map((value) => ({ value, label: value }))}
              disabled={!dates.length}
              onChange={(next) => onChange(next ? { last: next, date: date ?? dates[0].value } : { last: "", date: "" })}
            />
          </Labelled>
          {last ? (
            <Labelled label="By">
              <Select value={date} options={dates} onChange={(name) => name && onChange({ date: name })} />
            </Labelled>
          ) : null}
        </>
      )}
      {choosing ? (
        <CustomFilterDialog
          fields={fields}
          title="Which records"
          filter={rules}
          onClose={() => setChoosing(false)}
          onApply={(filter) => {
            setChoosing(false);
            onChange({ domain: filterDomain(filter, fields), rules: filter });
          }}
        />
      ) : null}
    </>
  );
}

const KINDS: { value: TileType; label: string }[] = [{ value: "graph", label: "Chart" }, { value: "pivot", label: "Pivot table" }, { value: "list", label: "List" }];
/** What a new list shows first: names say more than numbers and dates. */
const FIRST = ["name", "display_name", "title", "subject"];

export interface NewTileDialogProps {
  /** Of the dashboard. */
  model: string;
  kind: "kpi" | "tile";
  /** The name of the new one. */
  name: string;
  onAdd: (node: ArchNode) => void;
  onClose: () => void;
}

export function NewTileDialog({ model, kind, name, onAdd, onClose }: NewTileDialogProps) {
  const form = useId();
  const choices = useChoices(model);
  const [title, setTitle] = useState("");
  const [about, setAbout] = useState<string>(model);
  const [type, setType] = useState<TileType>("graph");
  const [chosen, setChosen] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const fields = useFields(about).data;
  const models = useMemo(() => {
    const found = choices.data?.models ?? [];
    return found.map(([value, label]) => ({ value, label: found.filter((one) => one[1] === label).length > 1 ? `${label} (${value})` : label }));
  }, [choices.data]);
  const options = useMemo(() => (fields ? labelled(fields, kind === "kpi" ? isMeasure : isGroup) : []), [fields, kind]);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    event.stopPropagation();
    if (!title.trim()) return setError("Give it a title.");
    if (!fields) return;
    const attrs = { name, string: title.trim(), ...(about === model ? {} : { model: about }) };
    if (kind === "kpi") return onAdd(newNode("kpi", { ...attrs, ...(chosen ? { measure: chosen } : {}) }));
    if (type !== "list" && !chosen) return setError("Choose what it is grouped by.");
    const shown = FIRST.find((one) => fields[one]) ?? Object.keys(fields)[0];
    const view = type === "list" ? newNode("list", {}, [newNode("field", { name: shown })]) : newNode(type, {}, [newNode("field", { name: chosen, role: type === "graph" ? "group" : "row" })]);
    return onAdd(newNode("tile", { ...attrs, width: 2 }, [view]));
  };
  return (
    <Dialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={kind === "kpi" ? "New number" : "New chart or list"}
      description="Everybody sees it for the records they may read."
      actions={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form={form} disabled={!fields}>Add</Button>
        </>
      }
    >
      <form id={form} className="md-studio-newfield" onSubmit={submit} noValidate>
        <Labelled label="Title">
          <TextInput block autoFocus value={title} onChange={(event) => setTitle(event.target.value)} />
        </Labelled>
        <Labelled label="About">
          <Select
            value={about}
            options={models}
            onChange={(next) => {
              if (!next) return;
              setAbout(next);
              setChosen(null);
            }}
          />
        </Labelled>
        {kind === "tile" ? <SegmentedControl label="Shown as" value={type} options={KINDS} onChange={setType} /> : null}
        {kind === "kpi" ? (
          <Labelled label="Shows">
            <Select value={chosen} placeholder="How many there are" options={options} onChange={setChosen} />
          </Labelled>
        ) : type === "list" ? (
          <p className="md-field-hint">Its columns are chosen next.</p>
        ) : (
          <Labelled label="Grouped by">
            <Select value={chosen} placeholder="Choose a field" options={options} onChange={setChosen} />
          </Labelled>
        )}
        {error ? <p className="md-error" role="alert">{error}</p> : null}
      </form>
    </Dialog>
  );
}
