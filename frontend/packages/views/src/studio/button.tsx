// SPDX-License-Identifier: Apache-2.0
/** The studio's buttons and counters (ARCHITECTURE §6.6): what they do (a dialog), and for
 * whom, on which records and after which question (their settings). */

import { t } from "@modora/i18n";
import { call, type FieldInfo, type Fields, today, useSession } from "@modora/core";
import { normalize } from "@modora/fields";
import { Button, CloseIcon, Dialog, Field as Labelled, IconButton, SegmentedControl, Select, Switch, TagInput, TextInput } from "@modora/ui";
import { useQuery } from "@tanstack/react-query";
import { type FormEvent, useEffect, useId, useState } from "react";
import { toWrite } from "../arch";
import { type CustomFilter, CustomFilterDialog, filterDomain, filterLabel, labelled } from "../custom-filter";
import { Field } from "../field";
import { errorText } from "./draft";
import type { Settings } from "./settings";

type Step = { kind: "set_values"; values: Record<string, unknown> } | { kind: "call_method"; method: string };

/** What a button does, as the server checks it. */
export type Does =
  | { kind: "run"; steps: Step[]; run_as?: "user" | "system" }
  | { kind: "open"; model: string; link?: string; domain?: unknown[]; rules?: CustomFilter; views?: string }
  | { kind: "print"; report: string }
  | { kind: "link"; url: string }
  | { kind: "action"; action: number };

interface Choices {
  groups: [number, string][];
  actions: [number, string, string][];
  reports: [string, string][];
  methods: [string, string][];
  models: [string, string][];
  links: { model: string; field: string; label: string }[];
  may_run: boolean;
}

/** What the buttons of a model's screens may do and be for. */
export function useChoices(model: string, enabled = true) {
  return useQuery({ enabled, queryKey: ["studio", "choices", model], queryFn: () => call<Choices>("studio.customization", "choices", { args: [model] }), staleTime: 60_000 });
}

/** The fields of a model that no view on the screen describes. */
export const useFields = (model: string | null) =>
  useQuery({ queryKey: ["studio", "fields", model], queryFn: () => call<Fields>(model as string, "fields_get", {}), enabled: Boolean(model), staleTime: 60_000 });

const KINDS = [
  { value: "run", label: t("Change the record") },
  { value: "open", label: t("Open a screen") },
  { value: "print", label: t("Print a report") },
  { value: "link", label: t("Open a link") },
  { value: "action", label: t("Run an action that exists") },
] as const;

const SETTABLE = new Set(["char", "text", "integer", "float", "monetary", "date", "datetime", "boolean", "selection", "many2one"]);
const labelIn = (rows: readonly (readonly [unknown, string, ...unknown[]])[], value: unknown) => rows.find((row) => row[0] === value)?.[1];
const pairs = (rows: readonly (readonly [string, string])[]) => rows.map(([value, label]) => ({ value, label }));

/** What a button does, in words. */
export function describeDoes(does: Does, choices: Choices | undefined, fields: Fields): string {
  switch (does.kind) {
    case "run": {
      const parts = does.steps.map((step) =>
        step.kind === "call_method"
          ? (labelIn(choices?.methods ?? [], step.method) ?? step.method)
          : t("sets {string}", { string: Object.keys(step.values).map((name) => fields[name]?.string ?? name).join(", ") }),
      );
      return `Changes the record: ${parts.join(", then ")}${does.run_as === "system" ? " (with every right)" : ""}`;
    }
    case "open":
      return t("Opens {model}{record}{filtered}", { model: labelIn(choices?.models ?? [], does.model) ?? does.model, record: does.link ? " of this record" : "", filtered: does.domain?.length ? ", filtered" : "" });
    case "print":
      return t("Prints {report}", { report: labelIn(choices?.reports ?? [], does.report) ?? does.report });
    case "link":
      return t("Opens {url}", { url: does.url });
    case "action":
      return t("Runs {action}", { action: labelIn(choices?.actions ?? [], does.action) ?? "an action" });
  }
}

export interface MadeButton {
  does: Does;
  string?: string;
}

/** Asks what a new button (or counter) does, or changes what one does. */
export function ButtonDialog({ model, fields, models, counter = false, does, onApply, onClose }: { model: string; fields: Fields; models: Record<string, Fields>; counter?: boolean; does?: Does; onApply: (made: MadeButton) => void; onClose: () => void }) {
  const form = useId();
  const choices = useChoices(model);
  const known = choices.data;
  const [label, setLabel] = useState("");
  const [kind, setKind] = useState<Does["kind"]>(does?.kind ?? (counter ? "open" : "run"));
  const run = does?.kind === "run" ? does : null;
  const open = does?.kind === "open" ? does : null;
  const [values, setValues] = useState<Record<string, unknown>>(() => Object.assign({}, ...(run?.steps ?? []).map((step) => (step.kind === "set_values" ? step.values : {}))));
  const [method, setMethod] = useState<string | null>(() => run?.steps.flatMap((step) => (step.kind === "call_method" ? [step.method] : []))[0] ?? null);
  const [system, setSystem] = useState(run?.run_as === "system");
  const [target, setTarget] = useState<string | null>(open?.model ?? null);
  const [link, setLink] = useState<string | null>(open?.link ?? null);
  const [filter, setFilter] = useState<{ domain: unknown[]; rules?: CustomFilter } | null>(open?.domain?.length ? { domain: open.domain, rules: open.rules } : null);
  const [filtering, setFiltering] = useState(false);
  const [report, setReport] = useState<string | null>(does?.kind === "print" ? does.report : null);
  const [url, setUrl] = useState(does?.kind === "link" ? does.url : "");
  const [action, setAction] = useState<string | null>(does?.kind === "action" ? String(does.action) : null);
  const [error, setError] = useState<string | null>(null);
  const theirs = useFields(kind === "open" ? target : null);
  useNames(fields, values, setValues);
  // nobody is offered what the server would refuse
  const mayRun = known?.may_run !== false;
  useEffect(() => {
    if (!does && !counter && !mayRun) setKind((now) => (now === "run" ? "open" : now));
  }, [does, counter, mayRun]);
  const kinds = KINDS.filter((one) => one.value === kind || (one.value === "run" ? mayRun : one.value === "print" ? known?.reports.length : one.value === "action" ? known?.actions.length : true));
  const links = (known?.links ?? []).filter((one) => counter || one.model === target);

  const made = (): Does | string => {
    switch (kind) {
      case "run": {
        const steps: Step[] = [];
        const set = Object.entries(values);
        if (set.length) steps.push({ kind: "set_values", values: Object.fromEntries(set.map(([name, value]) => [name, toWrite(value, fields[name]?.type ?? "char", undefined, models)])) });
        if (method) steps.push({ kind: "call_method", method });
        if (!steps.length) return t("Choose a value to set, or something to do.");
        return { kind, steps, run_as: system ? "system" : "user" };
      }
      case "open":
        if (counter && !link) return t("Choose what it counts.");
        if (!target) return t("Choose what it opens.");
        return { kind, model: target, ...(link ? { link } : {}), ...(filter ? { domain: filter.domain, ...(filter.rules ? { rules: filter.rules } : {}) } : {}), ...(open?.views ? { views: open.views } : {}) };
      case "print":
        return report ? { kind, report } : t("Choose the report.");
      case "link":
        return url.trim() ? { kind, url: url.trim() } : t("Give the address.");
      case "action":
        return action ? { kind, action: Number(action) } : t("Choose the action.");
    }
  };
  const submit = (event: FormEvent) => {
    event.preventDefault();
    event.stopPropagation();
    if (!does && !label.trim()) return setError(t("Give the {button} a label.", { button: counter ? "counter" : "button" }));
    const what = made();
    if (typeof what === "string") return setError(what);
    onApply({ does: what, ...(does ? {} : { string: label.trim() }) });
  };
  const thing = counter ? "counter" : "button";
  return (
    <>
      <Dialog
        open
        onOpenChange={(next) => !next && onClose()}
        title={does ? (counter ? t("What it counts") : t("What the button does")) : t("New {thing}", { thing })}
        actions={
          <>
            <Button onClick={onClose}>{t("Cancel")}</Button>
            <Button variant="primary" type="submit" form={form} disabled={!known}>{does ? t("Apply") : t("Add the {thing}", { thing })}</Button>
          </>
        }
      >
        <form id={form} className="md-studio-newfield" onSubmit={submit} noValidate>
          {does ? null : (
            <Labelled label={t("Label")}>
              <TextInput block autoFocus value={label} onChange={(event) => setLabel(event.target.value)} />
            </Labelled>
          )}
          {counter ? (
            <Labelled label={t("Counts")} hint={t("Records that have a link to this one")}>
              <Select
                value={target && link ? `${target}/${link}` : null}
                placeholder={t("Choose…")}
                options={links.map((one) => ({ value: `${one.model}/${one.field}`, label: one.label }))}
                onChange={(next) => {
                  const [to = null, by = null] = next?.split("/") ?? [];
                  if (to !== target) setFilter(null);
                  setTarget(to);
                  setLink(by);
                  if (!label.trim() && to) setLabel(labelIn(known?.models ?? [], to) ?? "");
                }}
              />
            </Labelled>
          ) : (
            <Labelled label={t("What it does")}>
              <Select value={kind} options={kinds.map(({ value, label: text }) => ({ value, label: text }))} onChange={(next) => next && setKind(next as Does["kind"])} />
            </Labelled>
          )}
          {kind === "run" ? (
            <>
              <ValuesInput model={model} fields={fields} models={models} values={values} onChange={setValues} />
              {known?.methods.length ? (
                <Labelled label={Object.keys(values).length ? t("Then") : t("Do")}>
                  <Select value={method} placeholder={t("Nothing else")} options={pairs(known.methods)} onChange={setMethod} />
                </Labelled>
              ) : null}
              <Switch label={t("Also for people who may not change these records")} checked={system} onChange={setSystem} />
              {system ? <p className="md-field-hint">{t("It then works with every right. Say below who may use it.")}</p> : null}
            </>
          ) : null}
          {kind === "open" && !counter ? (
            <>
              <Labelled label={t("Opens")}>
                <Select
                  value={target}
                  placeholder={t("Choose…")}
                  options={pairs(known?.models ?? [])}
                  onChange={(next) => {
                    setTarget(next);
                    setLink(null);
                    setFilter(null);
                  }}
                />
              </Labelled>
              {links.length ? (
                <Labelled label={t("Which ones")}>
                  <Select value={link} placeholder={t("All of them")} options={links.map((one) => ({ value: one.field, label: `Of this record: ${one.label}` }))} onChange={setLink} />
                </Labelled>
              ) : null}
            </>
          ) : null}
          {kind === "open" && target ? (
            <div className="md-studio-condition" role="group" aria-label={t("Filter")}>
              <span className="md-field-label">{counter ? t("Only those") : t("Filter")}</span>
              <p className="md-field-hint">
                {filter ? (filter.rules ? filterLabel(filter.rules, theirs.data ?? {}) : t("Rules made elsewhere")) : t("All of them.")}{" "}
                <button type="button" className="md-link" disabled={!theirs.data} onClick={() => setFiltering(true)}>{filter ? t("Change") : t("Choose…")}</button>{" "}
                {filter ? <button type="button" className="md-link" onClick={() => setFilter(null)}>{t("All of them")}</button> : null}
              </p>
            </div>
          ) : null}
          {kind === "print" ? (
            <Labelled label={t("Report")}>
              <Select value={report} placeholder={t("Choose…")} options={pairs(known?.reports ?? [])} onChange={setReport} />
            </Labelled>
          ) : null}
          {kind === "link" ? (
            <Labelled label={t("Address")} hint={t("{name} stands for a field of the record")}>
              <TextInput block value={url} placeholder={t("https://")} onChange={(event) => setUrl(event.target.value)} />
            </Labelled>
          ) : null}
          {kind === "action" ? (
            <Labelled label={t("Action")}>
              <Select value={action} placeholder={t("Choose…")} options={(known?.actions ?? []).map(([id, name]) => ({ value: String(id), label: name }))} onChange={setAction} />
            </Labelled>
          ) : null}
          {error || choices.error ? <p className="md-error" role="alert">{error ?? errorText(choices.error)}</p> : null}
        </form>
      </Dialog>
      {filtering && theirs.data ? (
        <CustomFilterDialog
          fields={theirs.data}
          title={t("Which records")}
          filter={filter?.rules}
          onClose={() => setFiltering(false)}
          onApply={(rules) => {
            setFilter({ domain: filterDomain(rules, theirs.data as Fields), rules });
            setFiltering(false);
          }}
        />
      ) : null}
    </>
  );
}

/** The names of the records that stored values point at, read once. */
function useNames(fields: Fields, values: Record<string, unknown>, onNamed: (next: (now: Record<string, unknown>) => Record<string, unknown>) => void) {
  useEffect(() => {
    let live = true;
    for (const [name, value] of Object.entries(values)) {
      const relation = fields[name]?.type === "many2one" ? fields[name].relation : undefined;
      if (typeof value !== "number" || !relation) continue;
      const show = (label: string) => live && onNamed((now) => (now[name] === value ? { ...now, [name]: { id: value, display_name: label } } : now));
      call<{ display_name: string }[]>(relation, "read", { ids: [value], args: [["display_name"]] }).then(
        ([row]) => show(row?.display_name ?? `${value}`),
        () => show(`${value}`),
      );
    }
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
}

/** Fields and the values a button gives them. */
function ValuesInput({ model, fields, models, values, onChange }: { model: string; fields: Fields; models: Record<string, Fields>; values: Record<string, unknown>; onChange: (values: Record<string, unknown>) => void }) {
  const session = useSession();
  const scope = { values: normalize(values), context: {}, uid: session.uid, today: today(session.tz) };
  const offered = labelled(fields, (name, field: FieldInfo) => SETTABLE.has(field.type) && !(name in values) && !["id", "display_name", "create_uid", "create_date", "write_uid", "write_date"].includes(name) && !field.readonly);
  const without = (name: string) => Object.fromEntries(Object.entries(values).filter(([one]) => one !== name));
  return (
    <div className="md-studio-values" role="group" aria-label={t("Values it sets")}>
      <span className="md-field-label">{t("Sets")}</span>
      {Object.keys(values).map((name) => (
        <div key={name} className="md-studio-value-row">
          <div>
            <span className="md-field-hint">{fields[name]?.string ?? name}</span>
            <Field
              node={{ tag: "field", attrs: { name }, children: [] }}
              model={model}
              id={null}
              values={values}
              fields={fields}
              models={models}
              scope={scope}
              mode="form"
              onChange={(field, value) => onChange({ ...values, [field]: value })}
            />
          </div>
          <IconButton icon={CloseIcon} label={t("Do not set {string}", { string: fields[name]?.string ?? name })} onClick={() => onChange(without(name))} />
        </div>
      ))}
      <Select
        aria-label={t("Add a value")}
        value={null}
        placeholder={t("Add a value…")}
        options={offered}
        onChange={(name) => name && onChange({ ...values, [name]: fields[name].type === "boolean" ? true : fields[name].type === "selection" ? (fields[name].selection?.[0]?.[0] ?? null) : null })}
      />
    </div>
  );
}

const STYLES = [
  { value: "usual", label: t("Usual") },
  { value: "md-primary", label: t("Main") },
  { value: "md-danger", label: t("Danger") },
  { value: "md-link", label: t("Text") },
];
/** The icons to choose from, in words. */
export const BUTTON_ICONS: Record<string, string> = {
  check: t("Check mark"), "check-circle": t("Check in a circle"), star: t("Star"), bell: t("Bell"), calendar: t("Calendar"), clock: t("Clock"), phone: t("Phone"), mail: t("Envelope"), chat: t("Message"),
  user: t("Person"), users: t("People"), building: t("Building"), tag: "Tag", box: t("Box"), cart: t("Cart"), doc: t("Document"), file: t("File"), print: t("Printer"), image: t("Picture"), camera: t("Camera"),
  list: t("List"), table: t("Table"), graph: t("Chart"), dashboard: t("Dashboard"), search: t("Magnifier"), plus: t("Plus"), pencil: t("Pencil"), copy: t("Copies"), archive: t("Archive"), trash: t("Bin"),
  lock: t("Lock"), alert: t("Warning"), info: t("Information"), refresh: t("Arrows in a circle"), history: t("History"), external: t("Arrow out"), download: t("Download"), upload: t("Upload"), settings: t("Gear"), spark: t("Spark"),
};

export interface ButtonSettingsProps {
  /** The model of the records it works on. */
  model: string;
  fields: Fields;
  models: Record<string, Fields>;
  counter: boolean;
  set: Settings;
  /** An attribute as it is now. */
  text: (name: string) => string;
  onChange: (set: Settings) => void;
}

/** The settings only buttons have. Of a module's button only the looks change. */
export function ButtonSettings({ model, fields, models, counter, set, text, onChange }: ButtonSettingsProps) {
  const choices = useChoices(model);
  const known = choices.data;
  const [doing, setDoing] = useState(false);
  const [asking, setAsking] = useState(false);
  const does = set.does as Does | undefined;
  const only = set.only as { when: unknown[]; filter?: CustomFilter } | undefined;
  const groups = (set.groups as number[] | undefined) ?? [];
  // what changes records, and for whom, is for who may make actions
  const fixed = does?.kind === "run" && known?.may_run === false;
  const icon = text("icon");
  const look = text("class").split(/\s+/).find((one) => STYLES.some((style) => style.value === one)) ?? "usual";
  return (
    <>
      {does ? (
        <div className="md-studio-condition" role="group" aria-label={counter ? t("What it counts") : t("What it does")}>
          <span className="md-field-label">{counter ? t("Counts") : t("Does")}</span>
          <p className="md-field-hint">
            {describeDoes(does, known, fields)}.{" "}
            <button type="button" className="md-link" disabled={fixed || !known} onClick={() => setDoing(true)}>{t("Change")}</button>
          </p>
        </div>
      ) : (
        <p className="md-field-hint">{t("Its module says what it does.")}</p>
      )}
      <Labelled label={t("Icon")}>
        <Select value={icon || null} placeholder={t("None")} options={Object.entries({ ...(icon && !BUTTON_ICONS[icon] ? { [icon]: icon } : {}), ...BUTTON_ICONS }).map(([value, label]) => ({ value, label }))} onChange={(value) => onChange({ icon: value })} />
      </Labelled>
      {counter ? null : (
        <>
          <div className="md-studio-condition">
            <span className="md-field-label">{t("Looks")}</span>
            <SegmentedControl size="sm" label={t("Looks")} value={look} options={STYLES} onChange={(value) => onChange({ class: value === "usual" ? null : value })} />
          </div>
          <Question value={text("confirm")} onSave={(value) => onChange({ confirm: value || null })} />
        </>
      )}
      {does ? (
        <>
          {does.kind === "action" ? (
            <p className="md-field-hint">{t("Settings, Actions says who may run it.")}</p>
          ) : (
            <Labelled label={t("Only for")} hint={groups.length ? t("Others neither see nor can use it.") : t("Everybody who sees the record.")}>
              <TagInput
                label={t("Only for")}
                placeholder={t("Add a group…")}
                readOnly={fixed}
                tags={groups.map((id) => ({ key: id, label: labelIn(known?.groups ?? [], id) ?? `${id}` }))}
                load={async (typed) =>
                  (known?.groups ?? [])
                    .filter(([id, name]) => !groups.includes(id) && name.toLowerCase().includes(typed.trim().toLowerCase()))
                    .slice(0, 12)
                    .map(([key, name]) => ({ key, label: name }))
                }
                onAdd={(option) => onChange({ groups: [...groups, Number(option.key)] })}
                onRemove={(key) => onChange({ groups: groups.length > 1 ? groups.filter((id) => id !== key) : null })}
              />
            </Labelled>
          )}
          <div className="md-studio-condition" role="group" aria-label={t("On which records")}>
            <span className="md-field-label">{t("On")}</span>
            <SegmentedControl size="sm" label={t("On which records")} value={only ? "some" : "all"} options={[{ value: "all", label: t("Every record") }, { value: "some", label: t("Some…") }]} onChange={(next) => (fixed ? undefined : next === "some" ? setAsking(true) : onChange({ only: null }))} />
            {only ? (
              <p className="md-field-hint">
                {only.filter ? filterLabel(only.filter, fields) : t("Rules made elsewhere")}{" "}
                <button type="button" className="md-link" disabled={fixed} onClick={() => setAsking(true)}>{t("Change")}</button>
              </p>
            ) : null}
          </div>
        </>
      ) : null}
      {doing && does ? (
        <ButtonDialog
          model={model}
          fields={fields}
          models={models}
          counter={counter}
          does={does}
          onClose={() => setDoing(false)}
          onApply={(made) => {
            setDoing(false);
            onChange({ does: made.does, ...(made.does.kind === "action" && groups.length ? { groups: null } : {}) });
          }}
        />
      ) : null}
      {asking ? (
        <CustomFilterDialog
          fields={fields}
          condition={t("Offer it on records where")}
          filter={only?.filter}
          onClose={() => setAsking(false)}
          onApply={(filter) => {
            setAsking(false);
            onChange({ only: { when: filterDomain(filter, fields), filter } });
          }}
        />
      ) : null}
    </>
  );
}

function Question({ value, onSave }: { value: string; onSave: (value: string) => void }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  const save = () => text.trim() !== value && onSave(text.trim());
  return (
    <Labelled label={t("Asks first")}>
      <TextInput
        block
        value={text}
        placeholder={t("Nothing")}
        onChange={(event) => setText(event.target.value)}
        onBlur={save}
        onKeyDown={(event) => {
          if (event.key !== "Enter") return;
          event.preventDefault();
          save();
        }}
      />
    </Labelled>
  );
}
