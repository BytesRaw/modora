// SPDX-License-Identifier: Apache-2.0
/** The studio's *New field…*. */

import { call, type Fields } from "@modora/core";
import { Button, Dialog, Field as Labelled, Select, TextArea, TextInput } from "@modora/ui";
import { type FormEvent, useId, useState } from "react";
import { errorText } from "./draft";

const FIELD_KINDS = [
  { value: "char", label: "Text" },
  { value: "number", label: "Number" },
  { value: "date", label: "Date" },
  { value: "boolean", label: "Yes or no" },
  { value: "selection", label: "Choice" },
  { value: "many2one", label: "Link to a record" },
];

/** A new field, made at once: where it shows is saved with the rest. */
export function NewFieldDialog({ model, relations, onClose, onMade }: { model: string; relations: [string, string][]; onClose: () => void; onMade: (name: string, fields: Fields) => void }) {
  const form = useId();
  const [label, setLabel] = useState("");
  const [kind, setKind] = useState("char");
  const [choices, setChoices] = useState("");
  const [relation, setRelation] = useState<string | null>(null);
  const [help, setHelp] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    event.stopPropagation();
    if (!label.trim()) return setError("Give the field a label.");
    if (kind === "selection" && !choices.trim()) return setError("Give at least one choice.");
    if (kind === "many2one" && !relation) return setError("Choose what the field links to.");
    setBusy(true);
    setError(null);
    try {
      const values: Record<string, unknown> = { string: label.trim(), field_type: kind };
      if (kind === "selection") values.selection = choices;
      if (kind === "many2one") values.relation = relation;
      if (help.trim()) values.help = help.trim();
      const made = await call<{ name: string; fields: Fields }>("studio.customization", "add_field", { args: [model, values] });
      onMade(made.name, made.fields);
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      onOpenChange={(open) => !open && onClose()}
      title="New field"
      description="The field is made at once; where it shows is saved with your other changes."
      actions={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" type="submit" form={form} loading={busy}>Add the field</Button>
        </>
      }
    >
      <form id={form} className="md-studio-newfield" onSubmit={submit} noValidate>
        <Labelled label="Label">
          <TextInput block autoFocus value={label} onChange={(event) => setLabel(event.target.value)} />
        </Labelled>
        <Labelled label="Kind">
          <Select value={kind} options={FIELD_KINDS} onChange={(value) => value && setKind(value)} />
        </Labelled>
        {kind === "selection" ? (
          <Labelled label="Choices" hint="One per line">
            <TextArea block rows={4} value={choices} onChange={(event) => setChoices(event.target.value)} />
          </Labelled>
        ) : null}
        {kind === "many2one" ? (
          <Labelled label="Links to">
            <Select value={relation} placeholder="Choose…" options={relations.map(([value, name]) => ({ value, label: name }))} onChange={setRelation} />
          </Labelled>
        ) : null}
        <Labelled label="Help" hint="Shown when the pointer rests on the label">
          <TextInput block value={help} onChange={(event) => setHelp(event.target.value)} />
        </Labelled>
        {error ? <p className="md-error" role="alert">{error}</p> : null}
      </form>
    </Dialog>
  );
}
