// SPDX-License-Identifier: Apache-2.0
/**
 * Import and export dialogs of list views (PLAN P7.7).
 *
 * Export: choose fields and a format; the server sends a CSV or XLSX file of the records
 * the list shows (`POST /web/export/<format>`). Import: upload a CSV or spreadsheet into a
 * `sys.import` wizard, check the suggested column mapping on a preview, test it (nothing is
 * written), then import; errors come back with their row numbers.
 */

import { call, downloadFile, type Fields } from "@modora/core";
import { type ReactNode, useEffect, useRef, useState } from "react";

function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open && typeof dialog.showModal === "function") dialog.showModal();
  }, []);
  return (
    <dialog
      ref={ref}
      className="md-dialog md-dialog-wide"
      aria-label={title}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
    >
      <div className="md-dialog-head">
        <div>
          <h2>{title}</h2>
        </div>
        <button type="button" className="md-button" aria-label="Close" onClick={onClose}>
          ×
        </button>
      </div>
      <div className="md-dialog-body">{children}</div>
    </dialog>
  );
}

export interface ExportDialogProps {
  model: string;
  title: string;
  fields: Fields;
  /** Fields checked at first (the list's columns). */
  initial: string[];
  domain: unknown[];
  context?: Record<string, unknown>;
  onClose: () => void;
}

/** A saved list of fields to export (`sys.saved_search` of kind `export`). */
interface ExportList {
  id: number;
  name: string;
  field_names: string[] | null;
}

export function ExportDialog({ model, title, fields, initial, domain, onClose }: ExportDialogProps) {
  const choices = Object.entries(fields)
    .filter(([, field]) => field.type !== "binary")
    .sort((a, b) => (a[1].string ?? a[0]).localeCompare(b[1].string ?? b[0]));
  const [chosen, setChosen] = useState<string[]>(initial.filter((name) => fields[name]));
  const [format, setFormat] = useState<"xlsx" | "csv">("xlsx");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [lists, setLists] = useState<ExportList[]>([]);
  const [listName, setListName] = useState("");
  const loadLists = () =>
    call<ExportList[]>("sys.saved_search", "get_saved", { args: [model, null, "export"] })
      .then(setLists)
      .catch(() => setLists([]));
  useEffect(() => {
    loadLists();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [model]);
  const saveList = async () => {
    try {
      await call("sys.saved_search", "create", {
        args: [{ name: listName.trim(), kind: "export", model, field_names: chosen }],
      });
      setListName("");
      await loadLists();
    } catch (err) {
      setError((err as Error).message);
    }
  };
  const toggle = (name: string) => setChosen((names) => (names.includes(name) ? names.filter((n) => n !== name) : [...names, name]));

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      await downloadFile(
        `/web/export/${format}`,
        { model, fields: chosen, headers: chosen.map((name) => fields[name]?.string ?? name), domain },
        `${title}.${format}`,
      );
      onClose();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog title={`Export ${title}`} onClose={onClose}>
      <div className="md-export-lists">
        {lists.length ? (
          <select
            aria-label="Saved field lists"
            value=""
            onChange={(event) => {
              const list = lists.find((l) => String(l.id) === event.target.value);
              if (list) setChosen((list.field_names ?? []).filter((name) => fields[name]));
            }}
          >
            <option value="">Saved lists…</option>
            {lists.map((list) => (
              <option key={list.id} value={list.id}>
                {list.name}
              </option>
            ))}
          </select>
        ) : null}
        <input
          className="md-input"
          aria-label="List name"
          placeholder="Name of this list"
          value={listName}
          onChange={(event) => setListName(event.target.value)}
        />
        <button type="button" className="md-button" disabled={!listName.trim() || !chosen.length} onClick={saveList}>
          Save list
        </button>
      </div>
      <div className="md-export-fields" role="group" aria-label="Fields to export">
        {choices.map(([name, field]) => (
          <label key={name} className="md-check">
            <input type="checkbox" checked={chosen.includes(name)} onChange={() => toggle(name)} />
            {field.string ?? name}
          </label>
        ))}
      </div>
      <div className="md-dialog-actions">
        <select aria-label="Format" value={format} onChange={(e) => setFormat(e.target.value as "xlsx" | "csv")}>
          <option value="xlsx">Excel (XLSX)</option>
          <option value="csv">CSV</option>
        </select>
        <button type="button" className="md-button md-primary" disabled={busy || !chosen.length} onClick={run}>
          Export
        </button>
      </div>
      {error ? <div className="md-error" role="alert">{error}</div> : null}
    </Dialog>
  );
}

interface Preview {
  headers: string[];
  rows: unknown[][];
  count: number;
  fields: { name: string; string: string; type: string; required: boolean; relation?: string | null }[];
  mapping: (string | null)[];
}

interface ImportResult {
  ids: number[];
  created: number;
  updated: number;
  dry_run?: boolean;
  messages: { row: number | null; field: string | null; type: string; message: string }[];
}

export interface ImportDialogProps {
  model: string;
  title: string;
  context?: Record<string, unknown>;
  onClose: () => void;
  /** After a successful import. */
  onDone: () => void;
}

function base64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1] ?? "");
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

export function ImportDialog({ model, title, context, onClose, onDone }: ImportDialogProps) {
  const [wizard, setWizard] = useState<number | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [mapping, setMapping] = useState<(string | null)[]>([]);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = async (file: File) => {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const id = await call<number>("sys.import", "create", {
        args: [{ res_model: model, file: await base64(file), file_name: file.name }],
        context,
      });
      const ids = Array.isArray(id) ? (id as number[]) : [id];
      setWizard(ids[0]);
      const found = await call<Preview>("sys.import", "preview", { ids: [ids[0]], context });
      setPreview(found);
      setMapping(found.mapping);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const execute = async (dryRun: boolean) => {
    if (wizard === null) return;
    setBusy(true);
    setError(null);
    try {
      const done = await call<ImportResult>("sys.import", "execute", { ids: [wizard], args: [mapping], kwargs: { dry_run: dryRun }, context });
      setResult(done);
      if (!dryRun && !done.messages.some((m) => m.type === "error")) onDone();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const options = preview
    ? preview.fields.flatMap((field) =>
        field.relation
          ? [
              { value: field.name, label: field.string },
              { value: `${field.name}/id`, label: `${field.string} (external id)` },
            ]
          : [{ value: field.name, label: field.string }],
      )
    : [];
  const errors = result?.messages.filter((m) => m.type === "error") ?? [];

  return (
    <Dialog title={`Import ${title}`} onClose={onClose}>
      <label className="md-field">
        <span>CSV or spreadsheet file</span>
        <input type="file" accept=".csv,.txt,.xlsx,.xls,.ods" aria-label="File to import" onChange={(e) => e.target.files?.[0] && load(e.target.files[0])} />
      </label>
      {preview ? (
        <>
          <p className="md-muted">{preview.count} row(s) to import. Check which field each column fills.</p>
          <div className="md-import-preview">
            <table>
              <thead>
                <tr>
                  {preview.headers.map((header, i) => (
                    <th key={i}>
                      <div>{header}</div>
                      <select
                        aria-label={`Field for ${header}`}
                        value={mapping[i] ?? ""}
                        onChange={(e) => setMapping((m) => m.map((v, j) => (j === i ? e.target.value || null : v)))}
                      >
                        <option value="">— skip —</option>
                        {options.map((option) => (
                          <option key={option.value} value={option.value}>
                            {option.label}
                          </option>
                        ))}
                      </select>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {preview.rows.map((row, r) => (
                  <tr key={r}>
                    {preview.headers.map((_h, c) => (
                      <td key={c}>{row[c] === null || row[c] === undefined ? "" : String(row[c])}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="md-dialog-actions">
            <button type="button" className="md-button" disabled={busy} onClick={() => execute(true)}>
              Test
            </button>
            <button type="button" className="md-button md-primary" disabled={busy} onClick={() => execute(false)}>
              Import
            </button>
          </div>
        </>
      ) : null}
      {result ? (
        errors.length ? (
          <ul className="md-error md-import-errors" role="alert">
            {errors.map((m, i) => (
              <li key={i}>
                {m.row ? `Row ${m.row}: ` : ""}
                {m.message}
              </li>
            ))}
          </ul>
        ) : (
          <div className="md-success" role="status">
            {result.dry_run
              ? `Everything looks fine: ${result.created} record(s) would be created and ${result.updated} updated.`
              : `${result.created} record(s) created and ${result.updated} updated.`}
          </div>
        )
      ) : null}
      {error ? <div className="md-error" role="alert">{error}</div> : null}
    </Dialog>
  );
}
