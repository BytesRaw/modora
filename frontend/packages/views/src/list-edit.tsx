// SPDX-License-Identifier: Apache-2.0
/** Editing in a list: a row in place (`editable` lists), and one field of all the selected
 * records at once. */

import { plural, t } from "@modora/i18n";
import { type Access, type ArchNode, call, type Fields, useSession, today } from "@modora/core";
import { evalFlag, type Scope } from "@modora/expr";
import { normalize } from "@modora/fields";
import { Button, CheckIcon, CloseIcon, Dialog, Select, useToast } from "@modora/ui";
import { type KeyboardEvent, useEffect, useMemo, useRef, useState } from "react";
import { toWrite } from "./arch";
import { Field } from "./field";
import { useFormRecord } from "./record";

type Values = Record<string, any>;

/** Layers opened by a cell (a list of choices, a calendar, a dialog) belong to its row. */
const LAYERS = "[data-radix-popper-content-wrapper], [role=dialog], [role=listbox], .md-floating, .md-toasts";
const FOCUSABLE = "input:not([disabled]):not([type=hidden]), textarea, select, button.md-select, [role=switch], [role=checkbox], [contenteditable=true]";

export interface RowEditing {
  /** Saves the row; false when it was refused (it stays open and says why). */
  leave: () => Promise<boolean>;
}

/** One row being edited: Enter saves it and goes on to the next, Escape gives the changes up,
 * leaving it (a click elsewhere, Tab after the last cell) saves it. */
export function EditRow(props: {
  model: string;
  arch: ArchNode;
  columns: ArchNode[];
  fields: Fields;
  models: Record<string, Fields>;
  context: Record<string, unknown>;
  access?: Access;
  /** The record as the list has it; null for a new one. */
  record: Values | null;
  /** The column whose cell gets the focus. */
  focus?: string;
  editing: { current: RowEditing | null };
  /** The rows above a new one: when they grow, it stays in view. */
  above?: number;
  onSaved: (id: number) => void;
  /** The row is no longer edited; `next`: go on to the one after it. */
  onDone: (next: boolean) => void;
}) {
  const { model, columns, fields, models, editing, onSaved, onDone } = props;
  // a column that is not shown cannot be filled in here
  const shown = useMemo<ArchNode>(() => ({ tag: "list", attrs: {}, children: columns }), [columns]);
  const record = useFormRecord({ ...props, shown, id: props.record?.id ?? null, initial: props.record ?? undefined });
  const toast = useToast();
  const row = useRef<HTMLTableRowElement>(null);
  const touched = useRef(false);
  const pending = useRef<Promise<boolean> | null>(null);
  const [failed, setFailed] = useState(false);

  const commit = async (): Promise<boolean> => {
    // the cell being typed in commits its text when it loses the focus
    const active = document.activeElement as HTMLElement | null;
    if (active && row.current?.contains(active)) active.blur();
    if (!touched.current) return true;
    const id = await latest.current.save();
    if (id === null) {
      setFailed(true);
      if (active && document.activeElement === document.body) active.focus(); // to correct it
      return false;
    }
    touched.current = false;
    onSaved(id);
    return true;
  };
  const latest = useRef({ save: record.save });
  latest.current.save = record.save;
  // one save at a time: leaving twice (Enter, then a click) waits for the first
  const leave = () => {
    pending.current ??= commit().finally(() => {
      pending.current = null;
    });
    return pending.current;
  };
  const leaveRef = useRef(leave);
  leaveRef.current = leave;

  useEffect(() => {
    const handle: RowEditing = { leave: () => leaveRef.current() };
    editing.current = handle;
    return () => {
      if (editing.current === handle) editing.current = null;
      // scrolled away or the list was left: what was typed is not lost
      if (touched.current) void leaveRef.current();
    };
  }, [editing]);

  useEffect(() => {
    if (failed && record.error) toast.show({ message: record.error, tone: "danger" });
    if (record.error) setFailed(false);
  }, [failed, record.error, toast]);

  useEffect(() => {
    const cell = props.focus ? row.current?.querySelector(`[data-column="${CSS.escape(props.focus)}"]`) : null;
    const target = (cell?.querySelector(FOCUSABLE) ?? row.current?.querySelector(FOCUSABLE)) as HTMLElement | null;
    target?.focus();
    if (target instanceof HTMLInputElement && target.type !== "checkbox") target.select?.();
  }, [props.focus]);

  const isNew = props.record === null;
  useEffect(() => {
    if (isNew) row.current?.scrollIntoView?.({ block: "nearest" });
  }, [isNew, props.above]);

  const done = async (next: boolean) => {
    if (await leave()) onDone(next);
  };
  const doneRef = useRef(done);
  doneRef.current = done;
  // a click outside the table's rows ends the editing (one on another row asks the list)
  useEffect(() => {
    const onDown = (event: PointerEvent) => {
      const target = event.target as HTMLElement;
      if (row.current?.contains(target) || target.closest?.(LAYERS)) return;
      if (target.closest?.("tr.md-record") && row.current?.closest("table")?.contains(target)) return;
      void doneRef.current(false);
    };
    document.addEventListener("pointerdown", onDown, true);
    return () => document.removeEventListener("pointerdown", onDown, true);
  }, []);

  const discard = () => {
    touched.current = false;
    onDone(false);
  };
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.defaultPrevented || !row.current?.contains(event.target as Node)) return;
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      discard();
    } else if (event.key === "Enter" && !(event.target as HTMLElement).closest("button, textarea, [contenteditable=true]")) {
      event.preventDefault();
      void done(true);
    } else if (event.key === "Tab" && !event.shiftKey) {
      const stops = row.current.querySelectorAll(FOCUSABLE);
      if (event.target === stops[stops.length - 1]) {
        event.preventDefault();
        void done(true);
      }
    }
  };
  const readonly = props.record ? props.access?.write === false : false;
  return (
    <tr ref={row} className="md-record md-editing" data-id={props.record?.id} aria-label={props.record ? t("Editing") : t("New record")} onKeyDown={onKeyDown} onClick={(event) => event.stopPropagation()}>
      <td>
        <span className="md-select-cell">
          <button type="button" className="md-icon-button" aria-label={t("Save")} title={t("Save (Enter)")} onClick={() => void done(false)}>
            <CheckIcon size={18} />
          </button>
        </span>
      </td>
      {columns.map((node) => (
        <td key={node.attrs.name} data-column={node.attrs.name}>
          {evalFlag(node.attrs.invisible, record.scope) ? null : (
            <Field
              node={node}
              model={model}
              id={record.id}
              values={record.values}
              fields={fields}
              models={models}
              scope={record.scope}
              mode="list"
              readonly={readonly || node.attrs.widget === "handle"}
              onChange={(name, value) => {
                touched.current = true;
                record.update(name, value);
              }}
            />
          )}
        </td>
      ))}
      <td className="md-row-open">
        <button type="button" className="md-icon-button" aria-label={t("Discard")} title={t("Discard (Escape)")} onClick={discard}>
          <CloseIcon size={18} />
        </button>
      </td>
    </tr>
  );
}

const EDITABLE = new Set(["char", "text", "selection", "integer", "float", "monetary", "boolean", "date", "datetime", "many2one", "many2many"]);

/** The columns whose field can be set on several records at once. */
export function bulkFields(columns: ArchNode[], fields: Fields): ArchNode[] {
  return columns.filter((node) => {
    const info = fields[node.attrs.name];
    return info && EDITABLE.has(info.type) && !info.readonly && info.store && node.attrs.widget !== "handle" && node.attrs.readonly !== true;
  });
}

/** Sets one field of all the records `ids`, with one `write`. */
export function BulkEdit(props: {
  model: string;
  columns: ArchNode[];
  fields: Fields;
  models: Record<string, Fields>;
  context: Record<string, unknown>;
  ids: number[];
  /** The selected records the list shows, to say which do not allow the change. */
  records: Values[];
  onClose: () => void;
  onDone: () => void;
}) {
  const { model, fields, models, ids, onClose, onDone } = props;
  const session = useSession();
  const toast = useToast();
  const offered = bulkFields(props.columns, fields);
  const [name, setName] = useState<string | null>(null);
  const [value, setValue] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const node = offered.find((one) => one.attrs.name === name);
  const scopeOf = (values: Values): Scope => ({ values: normalize(values), context: props.context, uid: session.uid, today: today(session.tz) });
  const refusing = node ? props.records.filter((record) => evalFlag(node.attrs.readonly, scopeOf(record))).length : 0;
  const label = (one: ArchNode) => (one.attrs.string ?? fields[one.attrs.name]?.string) as string;
  const missing = Boolean(name && fields[name]?.required && (value === null || value === undefined || value === false || value === ""));
  const apply = async () => {
    if (!node || !name) return;
    // the value being typed is committed when its input loses the focus (the click did it)
    setBusy(true);
    setError(null);
    try {
      await call(model, "write", { ids, args: [{ [name]: toWrite(value, fields[name].type, models[fields[name].relation ?? ""], models) }], context: props.context });
      toast.show({ message: t("{field} changed on {records}", { field: label(node), records: plural(ids.length, "1 record", "{count} records") }), tone: "success" });
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      onOpenChange={(open) => !open && onClose()}
      size="sm"
      title={plural(ids.length, "Edit 1 record", "Edit {count} records")}
      actions={
        <>
          <Button onClick={onClose}>{t("Cancel")}</Button>
          <Button variant="primary" disabled={!node || busy || refusing > 0 || missing} loading={busy} onClick={apply}>
            {t("Change")}
          </Button>
        </>
      }
    >
      <div className="md-bulk">
        <span className="md-label" id="md-bulk-field">{t("Field")}</span>
        <Select
          aria-labelledby="md-bulk-field"
          value={name}
          placeholder={t("Choose what to change")}
          options={offered.map((one) => ({ value: one.attrs.name as string, label: label(one) }))}
          onChange={(next) => {
            setName(next);
            setValue(next && fields[next].type === "boolean" ? false : null);
            setError(null);
          }}
        />
        {node && name ? (
          <>
            <span className="md-label">{t("New value")}</span>
            <Field
              key={name}
              node={{ ...node, attrs: { ...node.attrs, readonly: undefined, widget: node.attrs.widget === "badge" ? undefined : node.attrs.widget } }}
              model={model}
              id={null}
              values={{ [name]: value }}
              fields={fields}
              models={models}
              scope={scopeOf({})}
              mode="form"
              onChange={(_, next) => setValue(next)}
            />
          </>
        ) : null}
        {refusing > 0 ? (
          <p className="md-error" role="alert">
            {plural(refusing, "1 of the selected records does not allow changing this field.", "{count} of the selected records do not allow changing this field.")}</p>
        ) : null}
        {error ? <p className="md-error" role="alert">{error}</p> : null}
      </div>
    </Dialog>
  );
}
