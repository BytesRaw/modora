// SPDX-License-Identifier: Apache-2.0
/** The studio's *New field…*. */

import { t } from "@modora/i18n";
import { call, type Fields } from "@modora/core";
import { FormulaInput, useModelFields } from "@modora/fields";
import { Button, Checkbox, Dialog, Field as Labelled, Select, TagInput, TextArea, TextInput } from "@modora/ui";
import { type FormEvent, useId, useState } from "react";
import { useChoices } from "./button";
import { errorText } from "./draft";

const FIELD_KINDS = [
  { value: "char", label: t("Text") },
  { value: "text", label: t("Long text") },
  { value: "html", label: t("Formatted text") },
  { value: "number", label: t("Number") },
  { value: "integer", label: t("Whole number") },
  { value: "monetary", label: t("Amount") },
  { value: "date", label: t("Date") },
  { value: "datetime", label: t("Date and time") },
  { value: "boolean", label: t("Yes or no") },
  { value: "selection", label: t("Choice") },
  { value: "email", label: t("Email address") },
  { value: "phone", label: t("Phone number") },
  { value: "url", label: t("Web address") },
  { value: "binary", label: t("File") },
  { value: "image", label: t("Picture") },
  { value: "many2one", label: t("Link to a record") },
  { value: "many2many", label: t("Links to several records") },
  { value: "one2many", label: t("Records that link here") },
  { value: "related", label: t("Field of a linked record") },
];
const kindsBut = (...left: string[]) => new Set(FIELD_KINDS.map((kind) => kind.value).filter((kind) => !left.includes(kind)));
const LINKS = new Set(["many2one", "many2many", "one2many"]);
/** What the server computes, keeps apart and fills in, by kind. */
const COMPUTED = kindsBut("html", "binary", "image", "many2many", "one2many", "related");
const UNIQUE = kindsBut("text", "html", "monetary", "boolean", "binary", "image", "many2many", "one2many", "related");
const DEFAULTS = kindsBut("html", "binary", "image", "many2one", "many2many", "one2many", "related");
/** What may be written as the value of new records; texts are what the others are not. */
const DEFAULT_HINTS: Record<string, string> = {
  date: t("A date, or a formula: today, today + 30"),
  datetime: t("A date and time, or a formula: now(), today + 1"),
  boolean: t("yes or no"),
  integer: t("A number, or a formula: year(today)"),
  number: t("A number, or a formula: year(today)"),
  monetary: t("A number, or a formula: year(today)"),
};
const RULED = kindsBut("one2many", "related");

/** A new field, made at once: where it shows is saved with the rest. */
export function NewFieldDialog({ model, relations, onClose, onMade }: { model: string; relations: [string, string][]; onClose: () => void; onMade: (name: string, fields: Fields) => void }) {
  const form = useId();
  const groups = useChoices(model).data?.groups ?? [];
  const [label, setLabel] = useState("");
  const [kind, setKind] = useState("char");
  const [choices, setChoices] = useState("");
  const [relation, setRelation] = useState<string | null>(null);
  const [inverse, setInverse] = useState<string | null>(null);
  const [path, setPath] = useState("");
  const [computes, setComputes] = useState(false);
  const [formula, setFormula] = useState("");
  const [live, setLive] = useState(false);
  const [rules, setRules] = useState({ required: false, readonly: false, unique: false });
  const [initial, setInitial] = useState("");
  const [only, setOnly] = useState<number[]>([]);
  const [help, setHelp] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inverses = useModelFields(kind === "one2many" ? model : null, "inverse", relation);
  const computed = computes && COMPUTED.has(kind);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    event.stopPropagation();
    if (!label.trim()) return setError(t("Give the field a label."));
    if (kind === "selection" && !choices.trim()) return setError(t("Give at least one choice."));
    if (LINKS.has(kind) && !relation) return setError(t("Choose what the field links to."));
    if (kind === "one2many" && !inverse) return setError(t("Choose the field that links here."));
    if (kind === "related" && !path.trim()) return setError(t("Give the way to the field."));
    if (computed && !formula.trim()) return setError(t("Write the formula."));
    setBusy(true);
    setError(null);
    try {
      const values: Record<string, unknown> = { string: label.trim(), field_type: kind };
      if (kind === "selection") values.selection = choices;
      if (LINKS.has(kind)) values.relation = relation;
      if (kind === "one2many") values.inverse_name = inverse;
      if (kind === "related") values.related = path.trim();
      if (computed) Object.assign(values, { formula: formula.trim(), live });
      else if (RULED.has(kind)) {
        if (rules.required && kind !== "boolean") values.required = true;
        if (rules.readonly) values.readonly = true;
        if (rules.unique && UNIQUE.has(kind)) values.unique = true;
        if (initial.trim() && DEFAULTS.has(kind)) values.default_value = initial.trim();
      }
      if (only.length) values.group_ids = only;
      if (help.trim()) values.help = help.trim();
      const made = await call<{ name: string; fields: Fields }>("studio.customization", "add_field", { args: [model, values] });
      onMade(made.name, made.fields);
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  };
  const rule = (name: keyof typeof rules, text: string) => (
    <Checkbox label={text} checked={rules[name]} onChange={(on) => setRules({ ...rules, [name]: on })} />
  );
  return (
    <Dialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={t("New field")}
      description={t("The field is made at once; where it shows is saved with your other changes.")}
      actions={
        <>
          <Button onClick={onClose}>{t("Cancel")}</Button>
          <Button variant="primary" type="submit" form={form} loading={busy}>{t("Add the field")}</Button>
        </>
      }
    >
      <form id={form} className="md-studio-newfield" onSubmit={submit} noValidate>
        <Labelled label={t("Label")}>
          <TextInput block autoFocus value={label} onChange={(event) => setLabel(event.target.value)} />
        </Labelled>
        <Labelled label={t("Kind")}>
          <Select value={kind} options={FIELD_KINDS} onChange={(value) => value && setKind(value)} />
        </Labelled>
        {kind === "selection" ? (
          <Labelled label={t("Choices")} hint={t("One per line")}>
            <TextArea block rows={4} value={choices} onChange={(event) => setChoices(event.target.value)} />
          </Labelled>
        ) : null}
        {LINKS.has(kind) ? (
          <Labelled label={kind === "one2many" ? t("Records") : t("Links to")}>
            <Select
              value={relation}
              placeholder={t("Choose…")}
              options={relations.map(([value, name]) => ({ value, label: name }))}
              onChange={(value) => {
                setRelation(value);
                setInverse(null);
              }}
            />
          </Labelled>
        ) : null}
        {kind === "one2many" && relation ? (
          <Labelled label={t("Linked by")} hint={inverses.length ? undefined : t("None of its fields links here. Make one first: a link to a record.")}>
            <Select value={inverse} placeholder={t("Choose…")} options={inverses.map(([value, name]) => ({ value, label: name }))} onChange={setInverse} />
          </Labelled>
        ) : null}
        {kind === "related" ? (
          <div className="md-field">
            <span className="md-field-label">{t("Field to show")}</span>
            {/* an example in code, not shown translated */}
            <FormulaInput model={model} value={path} onChange={setPath} options={{ field_type: "related", path: true, live }} label={t("Field to show")} placeholder="customer_id.email" />
          </div>
        ) : null}
        {COMPUTED.has(kind) ? <Checkbox label={t("Computed by a formula")} checked={computes} onChange={setComputes} /> : null}
        {computed ? (
          <div className="md-field">
            <span className="md-field-label">{t("Formula")}</span>
            <FormulaInput
              model={model}
              value={formula}
              onChange={setFormula}
              options={{ field_type: kind, relation, selection: choices, live }}
              label={t("Formula")}
              placeholder="sum(line_ids.quantity) * 2" // an example in code, not shown translated
            />
          </div>
        ) : null}
        {computed || kind === "related" ? (
          <div className="md-field">
            <Checkbox label={t("Compute it when it is read")} checked={live} onChange={setLive} />
            <span className="md-field-hint">{t("Always the value of the moment, so it may use today. Not for filters and groups.")}</span>
          </div>
        ) : null}
        <Labelled label={t("Help")} hint={t("Shown when the pointer rests on the label")}>
          <TextInput block value={help} onChange={(event) => setHelp(event.target.value)} />
        </Labelled>
        <details className="md-studio-rules">
          <summary>{t("Rules")}</summary>
          <div className="md-studio-newfield">
            {!computed && RULED.has(kind) ? (
              <>
                {DEFAULTS.has(kind) ? (
                  <div className="md-field">
                    <span className="md-field-label">{t("Value of new records")}</span>
                    <FormulaInput model={model} value={initial} onChange={setInitial} options={{ field_type: kind, selection: choices, default: true }} label={t("Value of new records")} />
                    <span className="md-field-hint">{DEFAULT_HINTS[kind] ?? t("A text, or a formula after =")}</span>
                  </div>
                ) : null}
                {kind === "boolean" ? null : rule("required", t("People must fill it in"))}
                {UNIQUE.has(kind) ? rule("unique", t("No two records have the same value")) : null}
                {rule("readonly", t("Shown, but not edited"))}
              </>
            ) : null}
            <Labelled label={t("Visible to")} hint={only.length ? t("Others neither see nor can use it.") : t("Everybody who sees the record.")}>
              <TagInput
                label={t("Visible to")}
                placeholder={t("Add a group…")}
                tags={only.map((id) => ({ key: id, label: groups.find((group) => group[0] === id)?.[1] ?? `${id}` }))}
                load={async (typed) =>
                  groups
                    .filter(([id, name]) => !only.includes(id) && name.toLowerCase().includes(typed.trim().toLowerCase()))
                    .slice(0, 12)
                    .map(([key, name]) => ({ key, label: name }))
                }
                onAdd={(option) => setOnly([...only, Number(option.key)])}
                onRemove={(key) => setOnly(only.filter((id) => id !== key))}
              />
            </Labelled>
          </div>
        </details>
        {error ? <p className="md-error" role="alert">{error}</p> : null}
      </form>
    </Dialog>
  );
}
