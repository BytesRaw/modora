// SPDX-License-Identifier: Apache-2.0
/** Working on a record with others (PLAN P13.9): who else has it open, and what to do when
 * somebody saved it first. */

import { plural, t } from "@modora/i18n";
import type { ArchNode, Fields, Present } from "@modora/core";
import { formatValue } from "@modora/fields";
import { Avatar, Button, Dialog } from "@modora/ui";
import { useState } from "react";
import { fieldNodes } from "./arch";
import type { FormRecord } from "./record";

/** The other users who have the record open. */
export function Presence({ others }: { others: Present[] }) {
  if (!others.length) return null;
  const names = others.map((user) => user.name).join(", ");
  const text = plural(others.length, "{names} has this open too", "{names} have this open too", { names });
  return (
    <span className="md-presence" role="status" aria-label={text} title={text}>
      {others.slice(0, 4).map((user) => (
        <Avatar key={user.uid} name={user.name} size={26} />
      ))}
      {others.length > 4 ? <span className="md-presence-more">+{others.length - 4}</span> : null}
    </span>
  );
}

export function ConflictDialog({ record, fields, arch, onSaved }: { record: FormRecord; fields: Fields; arch: ArchNode; onSaved: (id: number) => void }) {
  const [busy, setBusy] = useState(false);
  const { conflict } = record;
  if (!conflict) return null;
  const labels = new Map(fieldNodes(arch).map((node) => [node.attrs.name as string, node.attrs.string as string | undefined]));
  const both = conflict.changes.some((change) => change.edited);
  const text = (name: string, value: unknown) => {
    const field = fields[name];
    if (field.type === "html") return new DOMParser().parseFromString(String(value || ""), "text/html").body.textContent || "empty";
    if (field.type === "binary") return value ? t("a file") : "empty";
    return formatValue(field, value) || "empty";
  };
  const save = async () => {
    setBusy(true);
    const id = await record.resolve("mine");
    setBusy(false);
    if (id) onSaved(id);
  };
  return (
    <Dialog
      open
      onOpenChange={(open) => !open && record.resolve(null)}
      title={t("{Someone} changed this record", { Someone: conflict.user ?? t("Someone") })}
      description={t("It was saved while you were editing it, so your changes are not saved yet.")}
      actions={
        <>
          <Button variant="quiet" disabled={busy} onClick={() => record.resolve("theirs")}>
            {t("Discard mine")}
          </Button>
          <Button variant="primary" loading={busy} onClick={save}>
            {t("Save mine too")}
          </Button>
        </>
      }
    >
      <table className="md-conflict">
        <thead>
          <tr>
            <th scope="col">{t("Field")}</th>
            <th scope="col">{t("Now")}</th>
            {both ? <th scope="col">{t("Yours")}</th> : null}
          </tr>
        </thead>
        <tbody>
          {conflict.changes.map(({ name, value, edited }) => (
            <tr key={name}>
              <th scope="row">{labels.get(name) ?? fields[name].string}</th>
              <td>{text(name, value)}</td>
              {both ? <td>{edited ? text(name, record.values[name]) : null}</td> : null}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="md-conflict-note">{both ? t("Saving yours replaces the values you both changed, and keeps their other changes.") : t("You changed other fields: saving keeps the changes of both.")}</p>
    </Dialog>
  );
}
