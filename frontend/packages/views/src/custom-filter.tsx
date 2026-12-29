// SPDX-License-Identifier: Apache-2.0
/** Filters the user builds (the search panel's *Custom filter*): rules of a field, an
 * operator and a value, all or any of which must hold. A filter becomes a domain, so it
 * combines with the other facets and is saved with a favourite like them. */

import { t } from "@modora/i18n";
import { call, type FieldInfo, type Fields } from "@modora/core";
import { formatNumber, toServerDatetime } from "@modora/fields";
import { addDays, Button, CloseIcon, DatePicker, Dialog, formatDay, IconButton, NumberInput, PlusIcon, SegmentedControl, Select, TagInput, TextInput } from "@modora/ui";
import { type FormEvent, useId, useMemo, useState } from "react";
import { andDomains, orDomains } from "./arch";

export interface Choice {
  id: string | number;
  label: string;
}

export interface Rule {
  field: string;
  operator: string;
  /** A text, a number, a day (`YYYY-MM-DD`), or the choices (selections and relations). */
  value?: string | number | Choice[] | null;
  /** The end of a range. */
  to?: string | number | null;
}

export interface CustomFilter {
  match: "all" | "any";
  rules: Rule[];
}

type Kind = "text" | "number" | "date" | "boolean" | "selection" | "relation";

const KINDS: Record<string, Kind> = {
  char: "text",
  text: "text",
  html: "text",
  integer: "number",
  float: "number",
  monetary: "number",
  date: "date",
  datetime: "date",
  boolean: "boolean",
  selection: "selection",
  many2one: "relation",
  many2many: "relation",
  one2many: "relation",
};

const SET = [
  { value: "set", label: t("is set") },
  { value: "unset", label: t("is not set") },
];
/** The operators of each kind of field, the first one chosen at first. */
const OPERATORS: Record<Kind, { value: string; label: string }[]> = {
  text: [
    { value: "contains", label: t("contains") },
    { value: "lacks", label: t("does not contain") },
    { value: "is", label: t("is") },
    { value: "not", label: t("is not") },
    ...SET,
  ],
  number: [
    { value: "is", label: t("is") },
    { value: "not", label: t("is not") },
    { value: "over", label: t("is more than") },
    { value: "least", label: t("is at least") },
    { value: "under", label: t("is less than") },
    { value: "most", label: t("is at most") },
    { value: "between", label: t("is between") },
    ...SET,
  ],
  date: [
    { value: "is", label: t("is on") },
    { value: "under", label: t("is before") },
    { value: "over", label: t("is after") },
    { value: "between", label: t("is between") },
    ...SET,
  ],
  boolean: [
    { value: "yes", label: t("is yes") },
    { value: "no", label: t("is no") },
  ],
  selection: [{ value: "in", label: t("is") }, { value: "not in", label: t("is not") }, ...SET],
  relation: [
    { value: "in", label: t("is") },
    { value: "not in", label: t("is not") },
    { value: "contains", label: t("contains") },
    ...SET,
  ],
};

/** What a condition on a screen cannot say: it looks at one record's values, not the database. */
const SEARCHING = new Set(["contains", "lacks"]);

const operatorsOf = (field: FieldInfo | undefined, condition = false) =>
  OPERATORS[kindOf(field)].filter((one) => !condition || !SEARCHING.has(one.value));

const kindOf = (field: FieldInfo | undefined): Kind => KINDS[field?.type ?? ""] ?? "text";

const VALUELESS = new Set(["set", "unset", "yes", "no"]);

/** The fields a rule can be about, by their label; `name` keeps apart those sharing one. */
export function filterableFields(fields: Fields): { value: string; label: string }[] {
  return labelled(fields, (name, field) => name !== "id" && field.searchable !== false && field.type in KINDS);
}

/** The fields a condition on a screen can look at: one value, computed ones too. */
export function conditionFields(fields: Fields): { value: string; label: string }[] {
  const several = new Set(["one2many", "many2many", "html"]);
  return labelled(fields, (name, field) => name !== "id" && field.type in KINDS && !several.has(field.type));
}

/** Names and labels of the fields that pass `keep`, sorted by label. */
export function labelled(fields: Fields, keep: (name: string, field: FieldInfo) => boolean): { value: string; label: string }[] {
  const kept = Object.entries(fields).filter(([name, field]) => keep(name, field));
  const count = new Map<string, number>();
  for (const [, field] of kept) count.set(field.string, (count.get(field.string) ?? 0) + 1);
  return kept
    .map(([name, field]) => ({ value: name, label: (count.get(field.string) ?? 0) > 1 ? `${field.string} (${name})` : field.string }))
    .sort((a, b) => a.label.localeCompare(b.label));
}

const empty = (value: unknown) => value === undefined || value === null || value === "" || (Array.isArray(value) && !value.length);

/** Whether the rule says enough to filter by. */
export function isComplete(rule: Rule): boolean {
  if (VALUELESS.has(rule.operator)) return true;
  return !empty(rule.value) && (rule.operator !== "between" || !empty(rule.to));
}

/** The domain of one rule. */
export function ruleDomain(rule: Rule, field: FieldInfo | undefined): unknown[] {
  const { field: name, operator, value, to } = rule;
  if (operator === "set") return [[name, "!=", false]];
  if (operator === "unset") return [[name, "=", false]];
  if (operator === "yes" || operator === "no") return [[name, "=", operator === "yes"]];
  if (operator === "contains") return [[name, "ilike", value]];
  if (operator === "lacks") return [[name, "not ilike", value]];
  if (operator === "in" || operator === "not in") return [[name, operator, (value as Choice[]).map((choice) => choice.id)]];
  if (field?.type === "datetime") {
    // the days are the user's, the stored times UTC: from midnight to midnight
    const start = toServerDatetime(`${value}T00:00`);
    const end = toServerDatetime(`${addDays(String(operator === "between" ? to : value), 1)}T00:00`);
    if (operator === "under") return [[name, "<", start]];
    if (operator === "over") return [[name, ">=", end]];
    return [[name, ">=", start], [name, "<", end]];
  }
  if (operator === "between") return [[name, ">=", value], [name, "<=", to]];
  const symbols: Record<string, string> = { is: "=", not: "!=", over: ">", least: ">=", under: "<", most: "<=" };
  return [[name, symbols[operator] ?? "=", value]];
}

/** The domain of a filter. */
export function filterDomain(filter: CustomFilter, fields: Fields): unknown[] {
  const domains = filter.rules.filter(isComplete).map((rule) => ruleDomain(rule, fields[rule.field]));
  return filter.match === "any" ? orDomains(domains) : andDomains(...domains);
}

/** A filter in words, for its facet: "Country is France or Spain and Name contains wind". */
export function filterLabel(filter: CustomFilter, fields: Fields): string {
  const words = (rule: Rule): string => {
    const field = fields[rule.field];
    const operator = OPERATORS[kindOf(field)].find((one) => one.value === rule.operator)?.label ?? rule.operator;
    const said = (value: Rule["value"]): string =>
      Array.isArray(value)
        ? value.map((choice) => choice.label).join(" or ")
        : typeof value === "number"
          ? formatNumber(value)
          : kindOf(field) === "date" && value
            ? formatDay(value)
            : String(value ?? "");
    const parts = [field?.string ?? rule.field, operator];
    if (!VALUELESS.has(rule.operator)) parts.push(said(rule.value));
    if (rule.operator === "between") parts.push("and", said(rule.to));
    return parts.join(" ");
  };
  return filter.rules.filter(isComplete).map(words).join(filter.match === "any" ? " or " : " and ");
}

/** A rule about `name`, with the first operator of its kind. */
export function newRule(fields: Fields, name: string, condition = false): Rule {
  return { field: name, operator: operatorsOf(fields[name], condition)[0].value, value: null };
}

export interface CustomFilterDialogProps {
  fields: Fields;
  /** The filter to change; without it a new one. */
  filter?: CustomFilter;
  /** The field of a new filter's first rule. */
  first?: string;
  /** What the rules decide, when they are not a filter: a condition on the record shown. */
  condition?: string;
  /** Of the dialog: "Custom filter" when not given. */
  title?: string;
  onApply: (filter: CustomFilter) => void;
  onClose: () => void;
}

export function CustomFilterDialog({ fields, filter, first, condition, title, onApply, onClose }: CustomFilterDialogProps) {
  const options = useMemo(() => (condition ? conditionFields(fields) : filterableFields(fields)), [fields, condition]);
  const start = options.some((option) => option.value === first) ? (first as string) : (options[0]?.value ?? "");
  const [match, setMatch] = useState<CustomFilter["match"]>(filter?.match ?? "all");
  // `key` keeps a rule's inputs its own when another rule is removed
  const [rules, setRules] = useState(() => (filter?.rules ?? [newRule(fields, start, Boolean(condition))]).map((rule, key) => ({ ...rule, key })));
  const [tried, setTried] = useState(false);
  const form = useId();
  const change = (key: number, part: Partial<Rule>) =>
    setRules((all) => all.map((rule) => (rule.key === key ? { ...rule, ...part } : rule)));
  const submit = (event: FormEvent) => {
    event.preventDefault();
    event.stopPropagation();
    setTried(true);
    if (rules.length && rules.every(isComplete)) onApply({ match, rules: rules.map(({ key, ...rule }) => rule) });
  };
  return (
    <Dialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={condition ?? title ?? t("Custom filter")}
      size="lg"
      actions={
        <>
          <Button onClick={onClose}>{t("Cancel")}</Button>
          <Button variant="primary" type="submit" form={form}>
            {t("Apply")}
          </Button>
        </>
      }
    >
      <form id={form} className="md-filter-form" onSubmit={submit} noValidate>
        {rules.length > 1 ? (
          <SegmentedControl
            label={condition ? t("The record matches") : t("Records match")}
            size="sm"
            value={match}
            options={[
              { value: "all", label: t("All of these") },
              { value: "any", label: t("Any of these") },
            ]}
            onChange={setMatch}
          />
        ) : null}
        {rules.map((rule, i) => (
          <div key={rule.key} className="md-filter-rule" role="group" aria-label={t("Rule {i}", { i: i + 1 })}>
            <Select
              aria-label={t("Field")}
              value={rule.field}
              options={options}
              onChange={(name) => name && change(rule.key, { value: null, to: null, ...newRule(fields, name, Boolean(condition)) })}
            />
            <Select
              aria-label={t("Condition")}
              value={rule.operator}
              options={operatorsOf(fields[rule.field], Boolean(condition))}
              onChange={(operator) =>
                operator &&
                change(rule.key, {
                  operator,
                  // a list of choices and a typed text do not stand for each other
                  ...(Array.isArray(rule.value) !== (operator === "in" || operator === "not in") ? { value: null } : {}),
                })
              }
            />
            <div className="md-filter-value">
              <RuleValue rule={rule} field={fields[rule.field]} invalid={tried && !isComplete(rule)} onChange={(part) => change(rule.key, part)} />
            </div>
            <IconButton icon={CloseIcon} label={t("Remove the rule")} disabled={rules.length === 1} onClick={() => setRules(rules.filter((one) => one !== rule))} />
          </div>
        ))}
        <Button
          variant="quiet"
          icon={PlusIcon}
          onClick={() => setRules([...rules, { ...newRule(fields, rules[rules.length - 1]?.field ?? start, Boolean(condition)), key: Math.max(-1, ...rules.map((rule) => rule.key)) + 1 }])}
        >
          {t("Add a rule")}
        </Button>
        {tried && !rules.every(isComplete) ? (
          <p className="md-error" role="alert">
            {t("Give every rule a value, or remove it.")}
          </p>
        ) : null}
      </form>
    </Dialog>
  );
}

/** The inputs of a rule's value, after its field and operator. */
function RuleValue({ rule, field, invalid, onChange }: { rule: Rule; field: FieldInfo | undefined; invalid: boolean; onChange: (part: Partial<Rule>) => void }) {
  const kind = kindOf(field);
  if (!field || VALUELESS.has(rule.operator)) return null;
  if (rule.operator === "in" || rule.operator === "not in") {
    const chosen = Array.isArray(rule.value) ? rule.value : [];
    const taken = new Set(chosen.map((choice) => choice.id));
    const load = async (text: string) => {
      if (kind === "selection") {
        const typed = text.trim().toLowerCase();
        return (field.selection ?? [])
          .filter(([key, label]) => !taken.has(key) && label.toLowerCase().includes(typed))
          .map(([key, label]) => ({ key, label }));
      }
      const found = await call<[number, string][]>(field.relation ?? "", "name_search", { kwargs: { name: text, limit: 8 + taken.size } });
      return found.filter(([id]) => !taken.has(id)).slice(0, 8).map(([key, label]) => ({ key, label }));
    };
    return (
      <TagInput
        label={t("Value")}
        invalid={invalid}
        tags={chosen.map((choice) => ({ key: choice.id, label: choice.label }))}
        load={load}
        onAdd={(option) => onChange({ value: [...chosen, { id: option.key, label: option.label }] })}
        onRemove={(key) => onChange({ value: chosen.filter((choice) => choice.id !== key) })}
      />
    );
  }
  const input = (part: "value" | "to", label: string) => {
    const value = rule[part];
    const bad = invalid && empty(value);
    if (kind === "number") {
      return (
        <NumberInput
          aria-label={label}
          block
          integer={field.type === "integer"}
          value={typeof value === "number" ? value : null}
          invalid={bad}
          onChange={(next) => onChange({ [part]: next })}
        />
      );
    }
    if (kind === "date") {
      return <DatePicker label={label} value={typeof value === "string" ? value : null} invalid={bad} onChange={(day) => onChange({ [part]: day })} />;
    }
    return <TextInput aria-label={label} block value={String(value ?? "")} invalid={bad} onChange={(event) => onChange({ [part]: event.target.value })} />;
  };
  if (rule.operator !== "between") return input("value", t("Value"));
  return (
    <>
      {input("value", t("From"))}
      <span aria-hidden="true">–</span>
      {input("to", t("To"))}
    </>
  );
}
