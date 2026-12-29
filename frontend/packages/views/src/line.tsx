// SPDX-License-Identifier: Apache-2.0
/** The form of a line in a dialog (a full page on phones), over the form of its record. */

import { t } from "@modora/i18n";
import { type Action, actionOf, type ArchNode, call, type Fields, ScreenMemoryContext } from "@modora/core";
import { evalAttr, evalFlag, type Scope } from "@modora/expr";
import type { LineParent, Row } from "@modora/fields";
import { Button, Dialog, useConfirm, ViewSkeleton } from "@modora/ui";
import { type FormEvent, useEffect, useState } from "react";
import { type Spec } from "./arch";
import { buttonQuestion } from "./buttons";
import { useDeveloper } from "./developer";
import { type Ctx, type FormViewProps, renderNode, StatButtons, statButtonsOf } from "./form";
import { type LineRecord, useLineRecord } from "./line-record";
import { useRunning } from "./running";
import { RecordServicesProvider } from "./services";

/** What became of a line in its form. */
export type LineAnswer =
  /** The line with its changes; `another`: a new one is wanted after it. */
  | { row: Row; another?: boolean }
  | { remove: true }
  /** One of its buttons ran on the saved line: its record is to be read again. */
  | { reload: true; action?: Action | string };

export interface LineDialogProps {
  model: string;
  row: Row;
  /** What a line is called, when its form has no title. */
  label: string;
  arch: ArchNode;
  fields: Fields;
  models: Record<string, Fields>;
  context: Record<string, unknown>;
  shown: Spec;
  parent?: LineParent;
  parentValues: Record<string, unknown>;
  readonly: boolean;
  removable: boolean;
  onAnswer: (answer: LineAnswer) => void;
  onClose: () => void;
}

/** The fields a user has to fill in and has not, as the form shows them. */
export function missingFields(arch: ArchNode, fields: Fields, values: Record<string, unknown>, scope: Scope): string[] {
  const missing: string[] = [];
  const walk = (node: ArchNode) => {
    for (const child of node.children) {
      if (evalFlag(child.attrs.invisible, scope)) continue;
      if (child.tag !== "field") {
        walk(child);
        continue;
      }
      const name = child.attrs.name as string;
      const info = fields[name];
      if (!info || info.readonly || info.type === "boolean" || evalFlag(child.attrs.readonly, scope)) continue;
      if (!info.required && !evalFlag(child.attrs.required, scope)) continue;
      const value = values[name];
      if (value === null || value === undefined || value === false || value === "" || (Array.isArray(value) && !value.length)) missing.push(name);
    }
  };
  walk(arch);
  return [...new Set(missing)];
}

export function LineDialog(props: LineDialogProps) {
  const { row, arch, label, onClose } = props;
  const [name, setName] = useState("");
  const kind = String(arch.attrs.string ?? label);
  const title = row.__state === "new" ? `New: ${kind}` : name || kind;
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()} title={title} size="lg" className="md-record-dialog md-line-dialog" modalOnly>
      {/* a dialog is a screen of its own, and its widgets open records over it */}
      <ScreenMemoryContext.Provider value={null}>
        <RecordServicesProvider>
          <LineForm {...props} onName={setName} />
        </RecordServicesProvider>
      </ScreenMemoryContext.Provider>
    </Dialog>
  );
}

function LineForm(props: LineDialogProps & { onName: (name: string) => void }) {
  const { model, row, arch, fields, models, context, readonly, removable, onAnswer, onClose, onName } = props;
  const record: LineRecord = useLineRecord(props);
  const [developer] = useDeveloper();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [asked, setAsked] = useState(false); // Done was pressed: say what is still missing
  const confirm = useConfirm();
  const { running, run } = useRunning<ArchNode>();
  const name = typeof record.values.display_name === "string" ? record.values.display_name : "";
  useEffect(() => onName(name), [name, onName]);

  const done = async (another = false) => {
    setNotice(null);
    setBusy(true);
    try {
      const finished = await record.finish();
      if (missingFields(arch, fields, finished, record.scope).length) setAsked(true);
      else onAnswer({ row: finished, another });
    } finally {
      setBusy(false);
    }
  };

  // a button works on the saved line, so it waits until there is nothing left to save
  const saved = Boolean(row.id) && !row.__state && !record.dirty;
  const press = async (node: ArchNode): Promise<void> => {
    if (node.attrs.type === "action") return onAnswer({ reload: true, action: actionOf(node) });
    setNotice(null);
    const extra = evalAttr(node.attrs.context, record.scope);
    try {
      const result = await call<unknown>(model, node.attrs.name, { ids: [row.id], context: { ...context, ...(extra && typeof extra === "object" ? (extra as object) : {}) } });
      onAnswer({ reload: true, action: result && typeof result === "object" && "type" in result ? (result as Action) : undefined });
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    }
  };
  const runButton = async (node: ArchNode) => {
    if (node.attrs.confirm && !(await confirm(buttonQuestion(node)))) return;
    await run(node, () => press(node));
  };

  if (record.loading) return <ViewSkeleton kind="form" />;
  const form: FormViewProps = { model, id: row.id || null, arch, fields, models, context, embedded: true };
  const missing = asked ? missingFields(arch, fields, record.values, record.scope) : [];
  const waiting = busy || running !== null || !saved;
  const base: Ctx = { props: form, record, readonly, developer, runButton, running, waiting, missing: new Set(missing) };
  const stats = row.id ? statButtonsOf(arch) : undefined;
  const ctx: Ctx = { ...base, head: stats ? <div className="md-sheet-head"><StatButtons node={stats} ctx={base} /></div> : undefined };
  const problem = record.error ?? notice ?? (missing.length ? t("To fill in: {string}.", { string: missing.map((field) => fields[field].string).join(", ") }) : null);
  return (
    <form
      className="md-form md-form-embedded md-line-form"
      aria-label={String(arch.attrs.string ?? props.label)}
      noValidate // what is missing is said in the form, on every tab
      onSubmit={(event: FormEvent) => {
        event.preventDefault();
        if (!readonly) void done();
      }}
    >
      {problem ? (
        <div className="md-error" role="alert">
          {problem}
        </div>
      ) : null}
      <div className="md-form-body">{arch.children.map((child, i) => renderNode(child, ctx, i))}</div>
      <div className="md-line-actions">
        {readonly ? (
          <Button onClick={onClose}>{t("Close")}</Button>
        ) : (
          <>
            {removable ? (
              <Button variant="quiet" className="md-line-remove" disabled={busy} onClick={() => onAnswer({ remove: true })}>
                {t("Remove")}
              </Button>
            ) : null}
            <Button variant="quiet" disabled={busy} onClick={onClose}>
              {t("Cancel")}
            </Button>
            {row.__state === "new" ? (
              <Button disabled={busy} onClick={() => void done(true)}>
                {t("Done, add another")}
              </Button>
            ) : null}
            <Button type="submit" variant="primary" loading={busy}>
              {t("Done")}
            </Button>
          </>
        )}
      </div>
    </form>
  );
}
