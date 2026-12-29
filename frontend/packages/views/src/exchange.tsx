// SPDX-License-Identifier: Apache-2.0
/**
 * Import and export dialogs of list views (PLAN P7.7).
 *
 * Export: choose fields and a format; the server sends a CSV or XLSX file of the records
 * the list shows (`POST /web/export/<format>`). Import: upload a CSV or spreadsheet into a
 * `sys.import` wizard, check the suggested column mapping on a preview, test it (nothing is
 * written), then import; errors come back with their row numbers.
 */

import { plural, t } from "@modora/i18n";
import { call, downloadFile, type Fields } from "@modora/core";
import { Button, Checkbox, Dialog as GlassDialog, Field, Select, TextInput } from "@modora/ui";
import { type ReactNode, useEffect, useState } from "react";

function Dialog({ title, onClose, children, actions }: { title: string; onClose: () => void; children: ReactNode; actions?: ReactNode }) {
  return (
    <GlassDialog open onOpenChange={(open) => !open && onClose()} title={title} size="xl" actions={actions}>
      {children}
    </GlassDialog>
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
    <Dialog
      title={t("Export {title}", { title })}
      onClose={onClose}
      actions={
        <>
          <Select
            aria-label={t("Format")}
            block={false}
            value={format}
            options={[
              { value: "xlsx", label: t("Excel (XLSX)") },
              { value: "csv", label: "CSV" }, // not shown
            ]}
            onChange={(next) => next && setFormat(next as "xlsx" | "csv")}
          />
          <Button variant="primary" loading={busy} disabled={!chosen.length} onClick={run}>
            {t("Export")}
          </Button>
        </>
      }
    >
      <div className="md-export-lists">
        {lists.length ? (
          <Select
            aria-label={t("Saved field lists")}
            block={false}
            value={null}
            placeholder={t("Saved lists…")}
            options={lists.map((list) => ({ value: String(list.id), label: list.name }))}
            onChange={(id) => {
              const list = lists.find((l) => String(l.id) === id);
              if (list) setChosen((list.field_names ?? []).filter((name) => fields[name]));
            }}
          />
        ) : null}
        <TextInput aria-label={t("List name")} placeholder={t("Name of this list")} value={listName} onChange={(event) => setListName(event.target.value)} />
        <Button disabled={!listName.trim() || !chosen.length} onClick={saveList}>
          {t("Save list")}
        </Button>
      </div>
      <div className="md-export-fields" role="group" aria-label={t("Fields to export")}>
        {choices.map(([name, field]) => (
          <Checkbox key={name} label={field.string ?? name} checked={chosen.includes(name)} onChange={() => toggle(name)} />
        ))}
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
              { value: `${field.name}/id`, label: t("{string} (external id)", { string: field.string }) },
            ]
          : [{ value: field.name, label: field.string }],
      )
    : [];
  const errors = result?.messages.filter((m) => m.type === "error") ?? [];

  return (
    <Dialog
      title={t("Import {title}", { title })}
      onClose={onClose}
      actions={
        preview ? (
          <>
            <Button loading={busy} onClick={() => execute(true)}>
              {t("Test")}
            </Button>
            <Button variant="primary" loading={busy} onClick={() => execute(false)}>
              {t("Import")}
            </Button>
          </>
        ) : undefined
      }
    >
      <Field label={t("CSV or spreadsheet file")}>
        <input
          type="file"
          className="md-file-input"
          accept=".csv,.txt,.xlsx,.xls,.ods"
          aria-label={t("File to import")}
          onChange={(e) => e.target.files?.[0] && load(e.target.files[0])}
        />
      </Field>
      {preview ? (
        <>
          <p className="md-muted">{plural(preview.count, "1 row to import. Check which field each column fills.", "{count} rows to import. Check which field each column fills.")}</p>
          <div className="md-import-preview">
            <table>
              <thead>
                <tr>
                  {preview.headers.map((header, i) => (
                    <th key={i}>
                      <div>{header}</div>
                      <Select
                        aria-label={t("Field for {header}", { header })}
                        value={mapping[i] ?? null}
                        placeholder={t("— skip —")}
                        options={options}
                        onChange={(next) => setMapping((m) => m.map((v, j) => (j === i ? next : v)))}
                      />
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
              ? t("Everything looks fine: {created} record(s) would be created and {updated} updated.", { created: result.created, updated: result.updated })
              : t("{created} record(s) created and {updated} updated.", { created: result.created, updated: result.updated })}
          </div>
        )
      ) : null}
      {error ? <div className="md-error" role="alert">{error}</div> : null}
    </Dialog>
  );
}
