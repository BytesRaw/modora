// SPDX-License-Identifier: Apache-2.0
/** The record of a form: loading, edits with `onchange`, saving (ARCHITECTURE §8). */

import { t } from "@modora/i18n";
import { type Access, type ArchNode, call, type Fields, FULL_ACCESS, onRecordsChanged, RpcError, today, useSession, useUnsaved } from "@modora/core";
import { evalFlag, type Scope } from "@modora/expr";
import { type LineParent, normalize, type RecordLink, type Row } from "@modora/fields";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { fieldNodes, readSpec, type Spec, unsavedValues, writeValues } from "./arch";
import { Turns } from "./turns";

export type Values = Record<string, any>;

export interface Rights {
  write: boolean;
  unlink: boolean;
}

/** A save refused because somebody else changed the record since it was read. */
export interface Conflict {
  /** Who changed it last, if known. */
  user: string | null;
  /** The fields that differ from what the form was opened with: the value the record has now,
   * and whether the user edited the field too. */
  changes: { name: string; value: unknown; edited: boolean }[];
}

export interface FormRecord {
  id: number | null;
  values: Values;
  dirty: boolean;
  loading: boolean;
  error: string | null;
  /** The fields without which it was not saved, until they are filled in. */
  missing: string[];
  scope: Scope;
  spec: Spec;
  /** What the user may do with this record (a new one: `write` is creating it). */
  rights: Rights;
  update: (name: string, value: unknown) => void;
  save: () => Promise<number | null>;
  discard: () => void;
  reload: () => Promise<void>;
  remove: () => Promise<void>;
  /** Others changed the record while the user is editing it: saving will show what. */
  stale: boolean;
  /** Text is being typed that no field has committed yet (fields do when they lose the focus). */
  typing: (on: boolean, field?: string) => void;
  conflict: Conflict | null;
  /** Answer a conflict: save the user's fields over the newer version (`mine`: the record's
   * id once saved), take the newer version instead (`theirs`), or go on editing (`null`). */
  resolve: (choice: "mine" | "theirs" | null) => Promise<number | null>;
  /** What the lines shown in the form ask of it. */
  link: RecordLink;
}

/** The totals of a record's lines, by field, among its values (`{"subtotal:sum": 120}`). */
export const TOTALS = "__totals";

/** Whether a change of a field is worth a question: it changes others, or a total shown. */
export function asksChange(name: string, fields: Fields, spec: Spec): boolean {
  return Boolean(fields[name]?.on_change || spec[name]?.totals?.some((total) => !total.endsWith(":max")));
}

/** The version of the records, asked with the fields; the server checks it when saving. */
const VERSION = "__version";

/** The fields `onchange` computes and returns: those of the spec but the display name and
 * file contents (which the form never holds, only their size). */
export function onchangeNames(spec: Spec, fields: Fields): string[] {
  return Object.keys(spec).filter((name) => name !== "display_name" && fields[name]?.type !== "binary");
}

type Related = { spec: Spec; models: Record<string, Fields> };

/** The rows a default puts in a new form: those that exist (ids) are read, the others (their
 * values) are new rows. */
async function defaultRows(value: unknown[], info: Fields[string], name: string, { spec, models }: Related): Promise<Row[]> {
  const columns = spec[name]?.fields ?? { display_name: {} };
  const relation = info.relation ?? "";
  const ids = value.filter((row) => typeof row === "number");
  const read = ids.length ? await call<Row[]>(relation, "read_spec", { ids, args: [columns] }) : [];
  const made = value.filter((row): row is Values => typeof row === "object" && row !== null);
  const fields = models[relation] ?? {};
  const rows = await Promise.all(
    made.map(async (given, index): Promise<Row> => {
      const row: Row = { id: 0, __key: `default_${name}_${index}`, __state: "new" };
      for (const column of Object.keys(columns)) {
        const type = fields[column]?.type;
        if (type) row[column] = type.endsWith("2many") ? [] : type === "boolean" ? false : null;
      }
      return { ...row, ...(await withNames(given, fields, {}, { spec: columns, models })) };
    }),
  );
  return [...read, ...rows];
}

/** What a change of a form's record (or a line) brings with it, asked of the server: the values
 * of `spec` that `changed` changes, given the unsaved `values`. With no `changed`: the
 * defaults of a new record, or what the values already change on a saved one. */
export async function askChange(
  of: { model: string; id: number | null; fields: Fields; models: Record<string, Fields>; spec: Spec; context: Record<string, unknown>; parent?: LineParent },
  values: Record<string, unknown>,
  changed: string[],
  current: Values = {},
): Promise<Values> {
  const { model, id, fields, models, spec, context, parent } = of;
  const totals = Object.fromEntries(Object.entries(spec).flatMap(([name, { totals }]) => (totals ? [[name, totals]] : [])));
  const counted = Object.keys(totals).length > 0;
  const result = await call<{ value: Values; totals?: Values }>(model, "onchange", {
    ids: id ? [id] : [],
    args: [values, changed, onchangeNames(spec, fields), ...(parent || counted ? [parent ?? null] : []), ...(counted ? [totals] : [])],
    context,
  });
  const found = await withNames(result.value, fields, current, { spec, models });
  if (result.totals) found[TOTALS] = result.totals;
  // computed fields come always: only those that are another than shown are a change
  return Object.fromEntries(Object.entries(found).filter(([name, value]) => !(name in current) || JSON.stringify(value ?? null) !== JSON.stringify(current[name] ?? null)));
}

/** Whether `given`, the ids of an answer, are other records than the untouched rows `shown`. */
function otherRecords(shown: unknown, given: unknown): boolean {
  const rows = (Array.isArray(shown) ? shown : []) as (number | Row)[];
  const ids = Array.isArray(given) ? given : [];
  if (rows.some((row) => typeof row === "object" && row.__state) || ids.some((id) => typeof id !== "number")) return false;
  const has = new Set(rows.map((row) => (typeof row === "object" ? row.id : row)));
  return ids.length !== has.size || ids.some((id) => !has.has(id));
}

/** Many2one values that onchange returned as ids → `{id, display_name}`. */
async function withNames(values: Values, fields: Fields, current: Values, related: Related): Promise<Values> {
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
      // the rows being edited stay as they are; a set of records (tags) is what the server says
      if (current[name] !== undefined && (info.type === "one2many" || !otherRecords(current[name], value))) continue;
      if (!Array.isArray(value) || value.length === 0) result[name] = [];
      else {
        pending.push(
          defaultRows(value, info, name, related).then((rows) => {
            result[name] = rows;
          }),
        );
      }
    } else {
      result[name] = value;
    }
  }
  await Promise.all(pending);
  return result;
}

/** An empty value for each of `names` a new record has no default for. */
export function blanks(values: Values, names: string[], fields: Fields): Values {
  for (const name of names) {
    if (!(name in values)) values[name] = fields[name]?.type.endsWith("2many") ? [] : false;
  }
  return values;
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

/** What a record still misses, for the user to fill in. */
export function missingText(names: string[], arch: ArchNode, fields: Fields): string {
  const labels = new Map(fieldNodes(arch).map((node) => [node.attrs.name as string, node.attrs.string as string | undefined]));
  return t("To fill in: {string}.", { string: names.map((name) => labels.get(name) ?? fields[name].string).join(", ") });
}

export function useFormRecord(options: {
  model: string;
  id: number | null;
  arch: ArchNode;
  /** What the user has before them, when that is not all of `arch` (the columns of a list). */
  shown?: ArchNode;
  fields: Fields;
  models: Record<string, Fields>;
  context: Record<string, unknown>;
  access?: Access;
  /** The values the caller has already read: the first load asks for nothing. */
  initial?: Values;
}): FormRecord {
  const { model, id, arch, fields, models, context, access = FULL_ACCESS } = options;
  const session = useSession();
  const spec = useMemo(() => {
    const read = readSpec(arch, fields, models);
    // whether the record is archived, for the form's menu
    if (id !== null && fields.active?.store && !("active" in read)) read.active = {};
    return read;
  }, [arch, fields, models, id]);
  const [values, setValues] = useState<Values>(options.initial ?? {});
  const [saved, setSaved] = useState<Values>(options.initial ?? {});
  const given = useRef(options.initial);
  const [dirty, setDirty] = useState<Set<string>>(new Set());
  /** Something was typed in the field in use, which is an edit once the field is left. */
  const [inField, setInField] = useState(false);
  const [loading, setLoading] = useState(!options.initial);
  const [error, setError] = useState<string | null>(null);
  const [asked, setAsked] = useState(false); // a save was: say what is still missing
  const [recordId, setRecordId] = useState<number | null>(id);
  const shown = useRef(id); // the record a reload reads: known at once after a save
  const valuesRef = useRef(values);
  valuesRef.current = values;
  const savedRef = useRef(saved);
  savedRef.current = saved;
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;
  // Edits race with loads and saves in flight: `edits` counts them and `editedAt` keeps the
  // count of each field's last edit, so a response never discards what was typed meanwhile.
  const edits = useRef(0);
  const editedAt = useRef(new Map<string, number>());
  const loads = useRef(0); // only the latest load applies
  const changes = useRef(new Set<Promise<unknown>>()); // onchange calls in flight: save waits
  const turns = useRef(new Turns()); // one of them after the other
  const version = useRef<string | null>(null); // of the record as the form knows it
  const [reads, setReads] = useState(0);
  const [stale, setStale] = useState(false);
  const staleRef = useRef(stale);
  staleRef.current = stale;
  const typingRef = useRef(false);
  const typingIn = useRef<string | null>(null); // the field typed in, before it is entered
  const [conflict, setConflict] = useState<(Conflict & { values: Values }) | null>(null);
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
    for (const name of names) {
      merged[name] = valuesRef.current[name];
      if (fields[name]?.type.endsWith("2many") && TOTALS in valuesRef.current) merged[TOTALS] = valuesRef.current[TOTALS];
    }
    return merged;
  };

  /** The fields of a row read from the server, its version kept aside. */
  const take = ({ [VERSION]: found, ...row }: Values): Values => {
    version.current = typeof found === "string" ? found : null;
    setStale(false);
    setConflict(null);
    setAsked(false);
    sent.current.clear();
    setReads((count) => count + 1);
    return row;
  };

  const loadRights = useCallback(
    async (of: number): Promise<Rights | null> => (perRecord ? call<Rights>(model, "record_access", { ids: [of], context, together: true }) : null),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [model, perRecord, contextKey],
  );

  /** Read a record (the form's own; `null`: the defaults of a new one). */
  const load = useCallback(async (id: number | null) => {
    const seq = ++loads.current;
    if (shown.current !== id) turns.current = new Turns(); // those of another record
    shown.current = id;
    if (id && given.current) {
      given.current = undefined;
      setRecordId(id);
      const rights = await loadRights(id).catch(() => null);
      if (rights && seq === loads.current) setOwn(rights);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      if (id) {
        const [[found], rights] = await Promise.all([
          call<Values[]>(model, "read_spec", { ids: [id], args: [{ ...spec, [VERSION]: {} }], context, together: true }),
          loadRights(id),
        ]);
        if (seq !== loads.current) return;
        if (!found) throw new Error(t("This record no longer exists."));
        if (rights) setOwn(rights);
        // editing began while this was on its way, and it brings another value of a field being
        // edited: keep the version the user saw, so the save shows what changed
        const known = savedRef.current;
        if (version.current !== null && known.id === id && found[VERSION] !== version.current) {
          const differs = (name: string) => JSON.stringify(found[name] || null) !== JSON.stringify(known[name] || null);
          if (typingRef.current || [...dirtyRef.current].some(differs)) {
            setStale(true);
            return;
          }
        }
        const row = take(found);
        // edits not saved yet survive a reload (the form stays dirty)
        const pending = dirtyRef.current;
        setValues(pending.size ? keepEdits(row, pending) : row);
        setSaved(row);
      } else {
        const names = onchangeNames(spec, fields);
        await turns.current.ask("", async () => {
          const defaults = await askChange({ model, id: null, fields, models, spec, context }, {}, []);
          if (seq !== loads.current) return;
          blanks(defaults, names, fields);
          // what was typed before the defaults arrived stays, and asks its questions now
          valuesRef.current = keepEdits(defaults, editedAt.current.keys());
          setValues(valuesRef.current);
          setSaved({});
          dirtyRef.current = new Set(Object.keys(defaults).filter((name) => name !== TOTALS));
          setDirty(dirtyRef.current);
        });
        if (seq !== loads.current) return;
      }
      setRecordId(id);
    } catch (err) {
      if (seq === loads.current) setError(err instanceof Error ? err.message : String(err));
    } finally {
      if (seq === loads.current) setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model, specKey, contextKey, loadRights]);
  // a button that saves a new record reads it again once its call has ended: that record, with
  // the fields asked for by then, not what its click knew
  const latest = useRef(load);
  latest.current = load;
  const reload = useCallback(() => latest.current(shown.current), []);

  // changed elsewhere: reload, keeping the user's edits when Ora did it for them. What others
  // changed waits for the save while the user is editing, so nothing is overwritten unseen.
  useEffect(
    () => onRecordsChanged((models, ids) => {
      if (!id || !models.includes(model) || (ids && !ids.includes(id))) return;
      if (ids !== undefined && (dirtyRef.current.size || typingRef.current)) setStale(true);
      else load(id);
    }),
    [id, model, load],
  );

  useEffect(() => {
    if (id !== null && id === justSaved.current) {
      justSaved.current = null; // the form already shows the row save returned
      return;
    }
    load(id);
  }, [load, id]);

  const pending = useCallback((work: Promise<unknown>) => {
    const tracked: Promise<unknown> = work.catch(() => undefined).finally(() => changes.current.delete(tracked));
    changes.current.add(tracked);
  }, []);
  // what the server last computed for the lines of a field: edits that write the same do not ask
  const sent = useRef(new Map<string, string>());

  const update = useCallback(
    (name: string, value: unknown) => {
      const next = { ...valuesRef.current, [name]: value };
      valuesRef.current = next;
      editedAt.current.set(name, ++edits.current);
      setValues(next);
      dirtyRef.current = new Set(dirtyRef.current).add(name);
      setDirty(dirtyRef.current);
      if (!asksChange(name, fields, spec)) return;
      const started = edits.current;
      const { current: queue } = turns;
      const change = queue
        .ask(name, async () => {
          if (turns.current !== queue) return; // discarded, or another record
          const now = valuesRef.current;
          const given = unsavedValues(recordId, now, onchangeNames(spec, fields), fields, models, name);
          if (fields[name].type === "one2many") {
            const lines = JSON.stringify(given[name] ?? null);
            if (sent.current.get(name) === lines) return;
            sent.current.set(name, lines);
          }
          const changed = await askChange({ model, id: recordId, fields, models, spec, context }, given, [name], now);
          if (turns.current !== queue) return;
          delete changed[name];
          // what was entered while it computed stays, and so does what is being typed
          for (const other of Object.keys(changed)) {
            if ((editedAt.current.get(other) ?? 0) > started || other === typingIn.current) delete changed[other];
          }
          if (Object.keys(changed).length === 0) return;
          // the refs too: a save waiting for this call sends what it changed
          valuesRef.current = { ...valuesRef.current, ...changed };
          setValues(valuesRef.current);
          dirtyRef.current = new Set([...dirtyRef.current, ...Object.keys(changed).filter((other) => other !== TOTALS)]);
          setDirty(dirtyRef.current);
        })
        .catch((err) => setError(err instanceof Error ? err.message : String(err)));
      pending(change);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [fields, models, model, recordId, spec, contextKey, pending],
  );

  const scopeOf = (of: Values): Scope => ({
    values: { ...normalize(of), id: recordId ?? false },
    context,
    uid: session.uid,
    today: today(session.tz),
  });
  /** What the user has to fill in before a save. The server fills some fields of new records
   * itself (a number, a code), and says which of them it cannot. */
  const unfilled = (of: Values): string[] => {
    const scope = scopeOf(of);
    const own = (node: ArchNode) => evalFlag(node.attrs.required, scope) || fields[node.attrs.name]?.custom;
    const form = options.shown ?? arch;
    const known = recordId === null ? new Set(fieldNodes(form).filter(own).map((node) => node.attrs.name)) : null;
    return missingFields(form, fields, of, scope).filter((name) => !known || known.has(name));
  };

  const save = useCallback(async (): Promise<number | null> => {
    setError(null);
    // a change still being computed (Save clicked right after an edit) is saved with it
    while (changes.current.size) await Promise.allSettled([...changes.current]);
    const names = dirtyRef.current;
    if (recordId && names.size === 0) return recordId;
    if (unfilled(valuesRef.current).length) {
      setAsked(true);
      return null;
    }
    try {
      const started = edits.current;
      const payload = writeValues(valuesRef.current, names, fields, models, recordId !== null);
      const [found] = await call<Values[]>(model, "save", {
        ids: recordId ? [recordId] : [],
        args: [payload, { ...spec, [VERSION]: {} }, ...(recordId && version.current ? [version.current] : [])],
        context,
      });
      const row = take(found);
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
      shown.current = row.id;
      setRecordId(row.id);
      return row.id as number;
    } catch (err) {
      if (err instanceof RpcError && err.type === "ConflictError") {
        const { user, values: theirs } = err.data as { user: string | null; values: Values };
        const changes = Object.keys(spec)
          .filter((name) => name !== "display_name" && fields[name] && JSON.stringify(theirs[name] || null) !== JSON.stringify(savedRef.current[name] || null))
          .map((name) => ({ name, value: theirs[name], edited: dirtyRef.current.has(name) }));
        if (changes.length) {
          setConflict({ user, changes, values: theirs });
          return null;
        }
        version.current = theirs[VERSION]; // nothing the form shows: save over it
        return save();
      }
      setError(err instanceof Error ? err.message : String(err));
      return null;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model, recordId, spec, arch, options.shown, fields, models, contextKey, loadRights]);

  const resolve = useCallback(
    async (choice: "mine" | "theirs" | null) => {
      setConflict(null);
      if (!conflict || !choice) return null;
      const row = take(conflict.values);
      const kept = choice === "mine" ? keepEdits(row, dirtyRef.current) : row;
      if (choice === "theirs") {
        dirtyRef.current = new Set();
        setDirty(dirtyRef.current);
      }
      valuesRef.current = kept;
      savedRef.current = row;
      setValues(kept);
      setSaved(row);
      return choice === "mine" ? save() : null;
    },
    [conflict, save],
  );

  const typing = useCallback(
    (on: boolean, field?: string) => {
      typingRef.current = on;
      setInField(on);
      typingIn.current = on ? (field ?? null) : null;
      if (!on && staleRef.current && !dirtyRef.current.size) reload(); // nothing was typed after all
    },
    [reload],
  );

  const discard = useCallback(() => {
    if (!recordId || stale) {
      turns.current = new Turns();
      dirtyRef.current = new Set();
      setDirty(dirtyRef.current);
      reload();
      return;
    }
    turns.current = new Turns();
    setValues(saved);
    valuesRef.current = saved;
    sent.current.clear();
    setAsked(false);
    dirtyRef.current = new Set();
    setDirty(dirtyRef.current);
    setError(null);
  }, [recordId, saved, stale, reload]);

  const remove = useCallback(async () => {
    if (recordId) await call(model, "unlink", { ids: [recordId], context });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model, recordId, contextKey]);

  const link = useMemo<RecordLink>(() => ({ pending, reload, reads }), [pending, reload, reads]);

  const scope: Scope = useMemo(
    () => scopeOf(values),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [values, recordId, contextKey, session.uid, session.tz],
  );

  // the values a new record starts with are not the user's
  useUnsaved(inField || (dirty.size > 0 && (recordId !== null || editedAt.current.size > 0)));

  const missing = asked ? unfilled(values) : [];
  return {
    id: recordId,
    values,
    dirty: dirty.size > 0 && !(recordId === null && loading),
    loading,
    error: error ?? (missing.length ? missingText(missing, options.shown ?? arch, fields) : null),
    missing,
    scope,
    spec,
    rights: {
      write: recordId === null ? access.create : access.write === "some" ? own.write : access.write,
      unlink: recordId !== null && (access.unlink === "some" ? own.unlink : access.unlink),
    },
    update,
    save,
    discard,
    reload,
    remove,
    stale,
    typing,
    conflict,
    resolve,
    link,
  };
}
