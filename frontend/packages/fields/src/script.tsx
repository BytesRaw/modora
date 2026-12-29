// SPDX-License-Identifier: Apache-2.0
/** The code of a script (`widget="script"`): an editor with line numbers, what the code can
 * use, and *Try it*, which runs it on chosen records, tells what would change and undoes it. */

import { rich, t } from "@modora/i18n";
import { call, type FieldInfo } from "@modora/core";
import { Button, TextArea } from "@modora/ui";
import { type KeyboardEvent, useEffect, useRef, useState } from "react";
import { labelOf } from "./basic";
import { formatValue } from "./format";
import { Many2manyTagsField } from "./relational";
import { useRecordServices } from "./services";
import type { FieldProps, Row } from "./types";

interface Change {
  kind: "create" | "write" | "unlink";
  model: string;
  label: string;
  id: number;
  name: string | null;
  fields: { name: string; label: string; old: string; new: string }[];
}

interface Trial {
  state: "done" | "failed";
  error: string | null;
  output: string[];
  changes: Change[];
  counts: { kind: Change["kind"]; label: string; count: number }[];
}

const KINDS = { create: t("Created"), write: t("Changed"), unlink: t("Deleted") };
const HELP: [string, string][] = [
  ["records", t("the records it runs on")],
  ["env", "every other model: env[\"contact.contact\"].search([...])"],
  ["log(...)", t("a line in the run log")],
  ["UserError(...)", t("raise it to stop with a message for the user")],
  ["today(), now()", t("the date where you are, and the time in UTC")],
  [t("date, datetime, timedelta, Decimal"), t("as in Python")],
];

/** Text of a fixed width with line numbers. Tab indents; Escape first lets it leave the field. */
export function CodeArea({ value, onChange, onCommit, label, name, invalid, readOnly }: {
  value: string;
  onChange?: (value: string) => void;
  onCommit?: () => void;
  label: string;
  name?: string;
  invalid?: boolean;
  readOnly?: boolean;
}) {
  const leaving = useRef(false);
  const lines = value.split("\n").length;
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Escape") {
      leaving.current = true;
      return;
    }
    const indents = event.key === "Tab" && !event.shiftKey && !leaving.current;
    leaving.current = false;
    if (readOnly || (!indents && event.key !== "Enter") || event.ctrlKey || event.metaKey) return;
    const area = event.currentTarget;
    const { selectionStart: start, selectionEnd: end } = area;
    let text = "    ";
    if (event.key === "Enter") {
      const before = area.value.slice(0, start);
      const line = before.slice(before.lastIndexOf("\n") + 1);
      text = `\n${/^ */.exec(line)?.[0] ?? ""}${/:\s*$/.test(line) ? "    " : ""}`;
    }
    event.preventDefault();
    // at once, caret included: what is typed next must come after it. The event tells React.
    area.setRangeText(text, start, end, "end");
    area.dispatchEvent(new Event("input", { bubbles: true }));
  };
  return (
    <div className="md-codearea" data-invalid={invalid || undefined}>
      <pre className="md-codearea-lines" aria-hidden="true">
        {Array.from({ length: lines }, (_, index) => index + 1).join("\n")}
      </pre>
      <TextArea
        className="md-codearea-text"
        name={name}
        aria-label={label}
        value={value}
        rows={Math.max(12, lines + 1)}
        wrap="off"
        spellCheck={false}
        autoCapitalize="off"
        autoCorrect="off"
        readOnly={readOnly}
        invalid={invalid}
        onChange={(event) => onChange?.(event.target.value)}
        onBlur={onCommit}
        onKeyDown={onKeyDown}
      />
    </div>
  );
}

export function ScriptField(props: FieldProps) {
  const { value, readonly, onChange, name, invalid, record } = props;
  const stored = typeof value === "string" ? value : "";
  const [code, setCode] = useState(stored);
  const typed = useRef(stored); // what this field passed on: not to be taken for a new value
  useEffect(() => {
    if (stored !== typed.current) setCode(stored);
    typed.current = stored;
  }, [stored]);
  const commit = useRef(() => {});
  commit.current = () => {
    if (readonly || code === stored) return;
    typed.current = code;
    onChange(code || false);
  };
  // Tab indents here, so Save must not wait for the focus to leave
  useEffect(() => {
    const timer = setTimeout(() => commit.current(), 400);
    return () => clearTimeout(timer);
  }, [code]);
  const scripts = record.model === "sys.script";
  const allowed = record.values.allowed !== false;
  return (
    <div className="md-script">
      {scripts && !allowed ? (
        <p className="md-script-off" role="status">
          {rich("Scripts are off on this server. Its operator turns them on with {code} in the server's configuration. Until then nothing here runs.", { code: <code>{t("allow_scripts = true")}</code> })}</p>
      ) : null}
      <CodeArea
        name={name}
        label={labelOf(props)}
        value={code}
        invalid={invalid}
        readOnly={readonly}
        onChange={setCode}
        onCommit={() => commit.current()}
      />
      {scripts ? (
        <>
          <details className="md-script-help">
            <summary>{t("What a script can use")}</summary>
            <dl className="md-details">
              {HELP.map(([term, text]) => (
                <div key={term}>
                  <dt>
                    <code>{term}</code>
                  </dt>
                  <dd>{text}</dd>
                </div>
              ))}
            </dl>
          </details>
          {allowed && !readonly ? <TryIt {...props} code={code} /> : null}
        </>
      ) : null}
    </div>
  );
}

/** The versions of a script, newest first; each opens, to be compared or restored. */
export function ScriptVersionsField({ value, models, field }: FieldProps) {
  const services = useRecordServices();
  const versions: Row[] = Array.isArray(value) ? value : [];
  const date = models[field.relation ?? ""]?.create_date ?? ({ type: "datetime" } as FieldInfo);
  if (!versions.length) return <p className="md-readout md-readout-empty">{t("Saved versions are listed here.")}</p>;
  return (
    <ul className="md-script-versions" aria-label={t("Versions")}>
      {versions.map((version, index) => (
        <li key={version.id}>
          <button type="button" className="md-readout-link md-relation-link" onClick={() => services?.openRecord(field.relation ?? "", version.id)}>
            {rich("Version {number}", { number: version.number })}
          </button>
          <span>
            {[version.create_uid?.display_name, formatValue(date, version.create_date), index === 0 ? t("in use") : ""].filter(Boolean).join(", ")}
          </span>
        </li>
      ))}
    </ul>
  );
}

function TryIt({ code, record, ...props }: FieldProps & { code: string }) {
  const model = typeof record.values.model === "string" ? record.values.model : null;
  const [chosen, setChosen] = useState<Row[]>([]);
  const [trial, setTrial] = useState<Trial | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setChosen([]);
    setTrial(null);
  }, [model]);
  const run = async () => {
    setBusy(true);
    setError(null);
    setTrial(null);
    try {
      setTrial(
        await call<Trial>("sys.script", "try_code", {
          args: [code, model, chosen.map((row) => row.id)],
          kwargs: { time_limit: Number(record.values.time_limit) || 10 },
        }),
      );
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : String(problem));
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="md-script-try" aria-label={t("Try it")}>
      <h3>{t("Try it")}</h3>
      <p>{t("Runs the code above and undoes everything it did: nothing is saved, sent or queued.")}</p>
      {model ? (
        <Many2manyTagsField
          {...props}
          record={record}
          name="try_records"
          field={{ type: "many2many", string: "Records to try it on", relation: model } as FieldInfo}
          attrs={{ placeholder: t("Records to try it on…") }}
          value={chosen}
          readonly={false}
          required={false}
          invalid={false}
          domain={[]}
          context={{}}
          onChange={setChosen}
        />
      ) : null}
      <Button onClick={() => void run()} loading={busy} disabled={Boolean(model) && !chosen.length}>
        {t("Try it")}
      </Button>
      {error ? (
        <p className="md-error" role="alert">
          {error}
        </p>
      ) : null}
      {trial ? <TrialResult trial={trial} /> : null}
    </section>
  );
}

function TrialResult({ trial }: { trial: Trial }) {
  const total = trial.counts.reduce((sum, row) => sum + row.count, 0);
  return (
    <div className="md-script-result" role="status">
      {trial.state === "failed" ? <p className="md-error">{trial.error}</p> : null}
      {trial.output.length ? <pre className="md-script-output">{trial.output.join("\n")}</pre> : null}
      {trial.state === "done" ? (
        <p>{trial.counts.length ? t("It would have: {label}.", { label: trial.counts.map((row) => `${KINDS[row.kind].toLowerCase()} ${row.count} × ${row.label}`).join(", ") }) : t("It would change nothing.")}</p>
      ) : null}
      {trial.changes.map((change) => (
        <div key={`${change.model}-${change.id}`} className="md-script-change">
          <strong>
            {KINDS[change.kind]}: {change.name || `${change.label} ${change.id}`}
          </strong>
          {change.fields.length ? (
            <table>
              <thead>
                <tr>
                  <th scope="col">{t("Field")}</th>
                  <th scope="col">{t("Before")}</th>
                  <th scope="col">{t("After")}</th>
                </tr>
              </thead>
              <tbody>
                {change.fields.map((field) => (
                  <tr key={field.name}>
                    <th scope="row">{field.label}</th>
                    <td>{field.old || "–"}</td>
                    <td>{field.new || "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
        </div>
      ))}
      {total > trial.changes.length && trial.state === "done" ? <p>{t("Only the first records are listed.")}</p> : null}
    </div>
  );
}
