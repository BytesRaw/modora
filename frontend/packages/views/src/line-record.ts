// SPDX-License-Identifier: Apache-2.0
/** A line in its form (ARCHITECTURE §10): the row of a parent record is read, changed and given
 * back to the parent, which saves it (or not) with itself. */

import { t } from "@modora/i18n";
import { type ArchNode, call, type Fields, useSession, today } from "@modora/core";
import type { Scope } from "@modora/expr";
import { type LineParent, normalize, type RecordLink, type Row } from "@modora/fields";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { readSpec, type Spec, unsavedValues, writeValues } from "./arch";
import { askChange, asksChange, blanks, type FormRecord, onchangeNames, TOTALS, type Values } from "./record";
import { Turns } from "./turns";

/** Whether two rows are the same line (the row itself changes with every edit). */
export function sameLine(a: Row, b: Row): boolean {
  return a.id ? a.id === b.id : a.__key !== undefined && a.__key === b.__key;
}

/** `row` with `changes` the user (or an onchange) made to it. */
export function changedRow(row: Row, changes: Values): Row {
  return {
    ...row,
    ...changes,
    __state: row.__state === "new" ? "new" : "changed",
    // a row changed by a widget that does not say what it changed is saved whole
    ...(row.__state === "changed" && !row.__changes ? {} : { __changes: [...new Set([...(row.__changes ?? []), ...Object.keys(changes)])] }),
  };
}

/** The fields of a row that hold values not saved yet. */
export function editedNames(row: Row, fields: Fields): string[] {
  const names = row.__changes ?? (row.__state ? Object.keys(row) : []);
  return names.filter((name) => fields[name] && name in row);
}

export interface LineRecord extends FormRecord {
  /** The row as the form leaves it, once what it computes has arrived. */
  finish: () => Promise<Row>;
}

export function useLineRecord(options: {
  model: string;
  row: Row;
  arch: ArchNode;
  fields: Fields;
  models: Record<string, Fields>;
  context: Record<string, unknown>;
  /** What the list shows of the line: kept up to date too. */
  shown: Spec;
  /** The record that holds the line, with its unsaved changes. */
  parent?: LineParent;
  /** Its values, for conditions on `parent.<field>`. */
  parentValues: Record<string, unknown>;
}): LineRecord {
  const { model, row, arch, fields, models, context, shown, parent, parentValues } = options;
  const session = useSession();
  const spec = useMemo(() => ({ ...shown, ...readSpec(arch, fields, models) }), [shown, arch, fields, models]);
  const id = row.id || null;
  const [values, setValues] = useState<Values>(row.__form ? row : {});
  const [loading, setLoading] = useState(!row.__form);
  const [error, setError] = useState<string | null>(null);
  const [edited, setEdited] = useState<ReadonlySet<string>>(new Set());
  const valuesRef = useRef(values);
  valuesRef.current = values;
  const editedRef = useRef(edited);
  editedRef.current = edited;
  const count = useRef(0);
  const editedAt = useRef(new Map<string, number>()); // an answer never undoes a later edit
  const typingIn = useRef<string | null>(null); // the field typed in, before it is entered
  const changes = useRef(new Set<Promise<unknown>>());
  const turns = useRef(new Turns());
  const contextKey = JSON.stringify(context);
  const line = { model, id, fields, models, spec, context, parent };
  const names = onchangeNames(spec, fields);

  useEffect(() => {
    if (row.__form) return;
    let live = true;
    const own = editedNames(row, fields);
    const local = Object.fromEntries(own.map((name) => [name, row[name]]));
    const given = writeValues(row, own, fields, models);
    const read = async (): Promise<Values> => {
      if (!id) return blanks({ ...(await askChange(line, given, [])), ...local }, names, fields);
      const [[found], computed] = await Promise.all([
        call<Values[]>(model, "read_spec", { ids: [id], args: [spec], context }),
        // what the changes made in the list compute in the fields only the form shows
        own.length ? askChange({ ...line, spec: Object.fromEntries(Object.entries(spec).filter(([name]) => fields[name]?.readonly && !fields[name].type.endsWith("2many"))) }, given, []) : {},
      ]);
      if (!found) throw new Error(t("This line no longer exists."));
      return { ...found, ...computed, ...local };
    };
    read()
      .then((read) => {
        if (!live) return;
        // what was typed while it loaded stays
        for (const name of editedAt.current.keys()) read[name] = valuesRef.current[name];
        setValues(read);
      })
      .catch((err) => live && setError(err instanceof Error ? err.message : String(err)))
      .finally(() => live && setLoading(false));
    return () => {
      live = false;
    };
    // the dialog shows one line: another one is another dialog
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const pending = useCallback((work: Promise<unknown>) => {
    const tracked: Promise<unknown> = work.catch(() => undefined).finally(() => changes.current.delete(tracked));
    changes.current.add(tracked);
  }, []);

  const apply = (changed: Values) => {
    valuesRef.current = { ...valuesRef.current, ...changed };
    setValues(valuesRef.current);
    editedRef.current = new Set([...editedRef.current, ...Object.keys(changed).filter((name) => name !== TOTALS)]);
    setEdited(editedRef.current);
  };

  const update = (name: string, value: unknown) => {
    apply({ [name]: value });
    editedAt.current.set(name, ++count.current);
    if (!asksChange(name, fields, spec)) return;
    const started = count.current;
    pending(
      turns.current
        .ask(name, async () => {
          const now = valuesRef.current;
          const changed = await askChange(line, unsavedValues(id, now, names, fields, models, name), [name], now);
          delete changed[name];
          for (const other of Object.keys(changed)) if ((editedAt.current.get(other) ?? 0) > started || other === typingIn.current) delete changed[other];
          if (Object.keys(changed).length) apply(changed);
        })
        .catch((err) => setError(err instanceof Error ? err.message : String(err))),
    );
  };

  const finish = async () => {
    while (changes.current.size) await Promise.allSettled([...changes.current]);
    const { __state: _state, __changes: _changes, __key: _key, [TOTALS]: totals, ...found } = valuesRef.current;
    if (id && !editedRef.current.size) return row; // only looked at
    const changed = Object.fromEntries([...editedRef.current].map((name) => [name, found[name]]));
    return { ...changedRow({ ...row, ...found }, row.__state === "new" ? found : changed), __form: true, ...(totals ? { [TOTALS]: totals } : {}) };
  };

  const link = useMemo<RecordLink>(() => ({ parent, pending, reload: async () => undefined, reads: 0 }), [parent, pending]);
  const scope: Scope = useMemo(
    () => ({ values: { ...normalize(values), id: id ?? false }, parent: parentValues, context, uid: session.uid, today: today(session.tz) }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [values, id, parentValues, contextKey, session.uid, session.tz],
  );
  const typing = useCallback((on: boolean, field?: string) => {
    typingIn.current = on ? (field ?? null) : null;
  }, []);
  const nothing = async () => undefined;
  return {
    id,
    values,
    dirty: edited.size > 0,
    loading,
    error,
    missing: [], // its form says it
    scope,
    spec,
    rights: { write: true, unlink: true },
    update,
    save: async () => id, // the parent saves its lines
    discard: () => undefined,
    reload: nothing,
    remove: nothing,
    stale: false,
    typing,
    conflict: null,
    resolve: async () => null,
    link,
    finish,
  };
}
