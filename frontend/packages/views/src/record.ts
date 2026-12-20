// SPDX-License-Identifier: Apache-2.0
/** The record of a form: loading, edits with `onchange`, saving (ARCHITECTURE §8). */

import { type Access, type ArchNode, call, type Fields, FULL_ACCESS, onRecordsChanged, useSession, today } from "@modora/core";
import type { Scope } from "@modora/expr";
import { normalize } from "@modora/fields";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { readSpec, type Spec, toWrite } from "./arch";

type Values = Record<string, any>;

export interface Rights {
  write: boolean;
  unlink: boolean;
}

export interface FormRecord {
  id: number | null;
  values: Values;
  dirty: boolean;
  loading: boolean;
  error: string | null;
  scope: Scope;
  spec: Spec;
  /** What the user may do with this record (a new one: `write` is creating it). */
  rights: Rights;
  update: (name: string, value: unknown) => void;
  save: () => Promise<number | null>;
  discard: () => void;
  reload: () => Promise<void>;
  remove: () => Promise<void>;
}

/** The fields `onchange` computes and returns: those of the spec but the display name and
 * file contents (which the form never holds, only their size). */
function onchangeNames(spec: Spec, fields: Fields): string[] {
  return Object.keys(spec).filter((name) => name !== "display_name" && fields[name]?.type !== "binary");
}

/** Many2one values that onchange returned as ids → `{id, display_name}`. */
async function withNames(values: Values, fields: Fields, current: Values): Promise<Values> {
  const result: Values = {};
  const pending: Promise<void>[] = [];
  for (const [name, value] of Object.entries(values)) {
    const info = fields[name];
    if (!info) continue;
    if (info.type === "many2one") {
      if (!value) result[name] = null;
      else if (current[name]?.id === value) result[name] = current[name];
      else {
        pending.push(
          call<{ id: number; display_name: string }[]>(info.relation ?? "", "read", {
            ids: [value],
            args: [["display_name"]],
          }).then(([row]) => {
            result[name] = row ?? null;
          }),
        );
      }
    } else if (info.type === "one2many" || info.type === "many2many") {
      // x2many results of onchange are ids; the rows being edited stay as they are
      if (current[name] === undefined) result[name] = [];
    } else {
      result[name] = value;
    }
  }
  await Promise.all(pending);
  return result;
}

export function useFormRecord(options: {
  model: string;
  id: number | null;
  arch: ArchNode;
  fields: Fields;
  models: Record<string, Fields>;
  context: Record<string, unknown>;
  access?: Access;
}): FormRecord {
  const { model, id, arch, fields, models, context, access = FULL_ACCESS } = options;
  const session = useSession();
  const spec = useMemo(() => readSpec(arch, fields, models), [arch, fields, models]);
  const [values, setValues] = useState<Values>({});
  const [saved, setSaved] = useState<Values>({});
  const [dirty, setDirty] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [recordId, setRecordId] = useState<number | null>(id);
  const valuesRef = useRef(values);
  valuesRef.current = values;
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;
  // Edits race with loads and saves in flight: `edits` counts them and `editedAt` keeps the
  // count of each field's last edit, so a response never discards what was typed meanwhile.
  const edits = useRef(0);
  const editedAt = useRef(new Map<string, number>());
  const loads = useRef(0); // only the latest load applies
  const changes = useRef(new Set<Promise<unknown>>()); // onchange calls in flight: save waits
  const justSaved = useRef<number | null>(null); // a new record saved here: no reload needed
  // the rights on this record, asked only when record rules decide them
  const perRecord = access.write === "some" || access.unlink === "some";
  const [own, setOwn] = useState<Rights>({ write: false, unlink: false });
  const contextKey = JSON.stringify(context);
  // the spec by value: a parent that rebuilds equal field descriptions must not reload
  const specKey = JSON.stringify(spec);

  /** `row`, with the values of `names` the user has edited taken from the form. */
  const keepEdits = (row: Values, names: Iterable<string>): Values => {
    const merged = { ...row };
    for (const name of names) merged[name] = valuesRef.current[name];
    return merged;
  };

  const loadRights = useCallback(
    async (of: number): Promise<Rights | null> => (perRecord ? call<Rights>(model, "record_access", { ids: [of], context }) : null),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [model, perRecord, contextKey],
  );

  const load = useCallback(async () => {
    const seq = ++loads.current;
    setLoading(true);
    setError(null);
    try {
      if (id) {
        const [[row], rights] = await Promise.all([
          call<Values[]>(model, "read_spec", { ids: [id], args: [spec], context }),
          loadRights(id),
        ]);
        if (seq !== loads.current) return;
        if (!row) throw new Error("This record no longer exists.");
        if (rights) setOwn(rights);
        // edits not saved yet survive a reload (the form stays dirty)
        const pending = dirtyRef.current;
        setValues(pending.size ? keepEdits(row, pending) : row);
        setSaved(row);
      } else {
        const names = onchangeNames(spec, fields);
        const result = await call<{ value: Values }>(model, "onchange", {
          args: [{}, [], names],
          context,
        });
        const defaults = await withNames(result.value, fields, {});
        if (seq !== loads.current) return;
        for (const name of names) {
          if (!(name in defaults)) {
            const type = fields[name]?.type;
            defaults[name] = type === "one2many" || type === "many2many" ? [] : false;
          }
        }
        setValues(defaults);
        setSaved({});
        dirtyRef.current = new Set(Object.keys(defaults));
        setDirty(dirtyRef.current);
      }
      setRecordId(id);
    } catch (err) {
      if (seq === loads.current) setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (seq === loads.current) setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model, id, specKey, contextKey, loadRights]);

  // changed elsewhere (Ora applied a change): reload, keeping the user's edits
  useEffect(
    () => onRecordsChanged((models) => {
      if (id && models.includes(model)) load();
    }),
    [id, model, load],
  );

  useEffect(() => {
    if (id !== null && id === justSaved.current) {
      justSaved.current = null; // the form already shows the row save returned
      return;
    }
    load();
  }, [load]);

  const writeValues = useCallback(
    (current: Values, names: Iterable<string>) => {
      const result: Values = {};
      for (const name of names) {
        const info = fields[name];
        if (!info || name === "id" || name === "display_name") continue;
        if (info.readonly) continue; // computed or protected: the server sets it
        result[name] = toWrite(current[name], info.type, models[info.relation ?? ""], models);
      }
      return result;
    },
    [fields, models],
  );

  const update = useCallback(
    (name: string, value: unknown) => {
      const next = { ...valuesRef.current, [name]: value };
      valuesRef.current = next;
      editedAt.current.set(name, ++edits.current);
      setValues(next);
      dirtyRef.current = new Set(dirtyRef.current).add(name);
      setDirty(dirtyRef.current);
      if (!fields[name]?.on_change) return;
      const names = onchangeNames(spec, fields);
      const change = call<{ value: Values; warnings?: string[] }>(model, "onchange", {
        ids: recordId ? [recordId] : [],
        args: [writeValues(next, names.filter((n) => fields[n]?.type !== "one2many")), [name], names],
        context,
      })
        .then(async (result) => {
          const changed = await withNames(result.value, fields, valuesRef.current);
          delete changed[name];
          if (Object.keys(changed).length === 0) return;
          // the refs too: a save waiting for this call sends what it changed
          valuesRef.current = { ...valuesRef.current, ...changed };
          setValues(valuesRef.current);
          dirtyRef.current = new Set([...dirtyRef.current, ...Object.keys(changed)]);
          setDirty(dirtyRef.current);
        })
        .catch((err) => setError(err instanceof Error ? err.message : String(err)))
        .finally(() => changes.current.delete(change));
      changes.current.add(change);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [fields, model, recordId, spec, writeValues, contextKey],
  );

  const save = useCallback(async () => {
    setError(null);
    // a change still being computed (Save clicked right after an edit) is saved with it
    while (changes.current.size) await Promise.allSettled([...changes.current]);
    const names = dirtyRef.current;
    if (recordId && names.size === 0) return recordId;
    try {
      const started = edits.current;
      const payload = writeValues(valuesRef.current, names);
      const [row] = await call<Values[]>(model, "save", {
        ids: recordId ? [recordId] : [],
        args: [payload, spec],
        context,
      });
      // the values saved may change what the rules allow
      const rights = await loadRights(row.id).catch(() => null);
      if (rights) setOwn(rights);
      // fields edited while the save was in flight stay edited (and dirty)
      const later = [...editedAt.current].filter(([, at]) => at > started).map(([name]) => name);
      setValues(keepEdits(row, later));
      setSaved(row);
      dirtyRef.current = new Set(later);
      setDirty(dirtyRef.current);
      if (!recordId) justSaved.current = row.id;
      setRecordId(row.id);
      return row.id as number;
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      return null;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model, recordId, spec, writeValues, contextKey, loadRights]);

  const discard = useCallback(() => {
    if (!recordId) {
      load();
      return;
    }
    setValues(saved);
    dirtyRef.current = new Set();
    setDirty(dirtyRef.current);
    setError(null);
  }, [recordId, saved, load]);

  const remove = useCallback(async () => {
    if (recordId) await call(model, "unlink", { ids: [recordId], context });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model, recordId, contextKey]);

  const scope: Scope = useMemo(
    () => ({
      values: { ...normalize(values), id: recordId ?? false },
      context,
      uid: session.uid,
      today: today(session.tz),
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [values, recordId, contextKey, session.uid, session.tz],
  );

  return {
    id: recordId,
    values,
    dirty: dirty.size > 0 && !(recordId === null && loading),
    loading,
    error,
    scope,
    spec,
    rights: {
      write: recordId === null ? access.create : access.write === "some" ? own.write : access.write,
      unlink: recordId !== null && (access.unlink === "some" ? own.unlink : access.unlink),
    },
    update,
    save,
    discard,
    reload: load,
    remove,
  };
}
