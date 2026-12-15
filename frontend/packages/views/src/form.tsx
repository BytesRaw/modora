// SPDX-License-Identifier: Apache-2.0
/** The form view interpreter. */

import { type Action, type ArchNode, call, type Fields, type ReportAction, reportUrl, useSession } from "@modora/core";
import * as Popover from "@radix-ui/react-popover";
import { evalAttr, evalFlag } from "@modora/expr";
import { type ReactNode, useEffect, useState } from "react";
import { Chatter } from "./chatter";
import { toWrite } from "./arch";
import { Field } from "./field";
import { type FormRecord, useFormRecord } from "./record";

export interface FormViewProps {
  model: string;
  id: number | null;
  arch: ArchNode;
  fields: Fields;
  models: Record<string, Fields>;
  context: Record<string, unknown>;
  /** After every save (with the record's id) and after a delete (id `null`). */
  onSaved?: (id: number | null) => void;
  /** A button's method returned an action, or an action button was clicked. */
  onAction?: (action: Action | string) => void;
  onBack?: () => void;
  /** The record's name changed (for breadcrumbs). */
  onTitle?: (title: string) => void;
  /** Reports of the model, offered in the Print menu of saved records. */
  reports?: ReportAction[];
  /** Shown in a dialog (a relation's record): no chatter, no Print or Delete, and the
   * dialog carries the title. */
  embedded?: boolean;
}

interface Ctx {
  props: FormViewProps;
  record: FormRecord;
  runButton: (node: ArchNode) => void;
}

function Label({ node, fields }: { node: ArchNode; fields: Fields }) {
  const name = node.attrs.name ?? node.attrs.for;
  const field = fields[name];
  return (
    <label className={`md-label${field?.required ? " md-required" : ""}`} htmlFor={`f-${name}`} title={field?.help ?? undefined}>
      {node.attrs.string ?? field?.string ?? name}
    </label>
  );
}

/** Field types whose value can become a default from the field menu (`sys.field_default`). */
const DEFAULTABLE = new Set(["char", "text", "html", "selection", "integer", "float", "monetary", "boolean", "date", "datetime", "many2one"]);

/** The menu of a form field: make its current value the default for new records (for the
 * user, or for everyone for administrators), or clear that default. */
function FieldMenu({ node, ctx }: { node: ArchNode; ctx: Ctx }) {
  const session = useSession();
  const [done, setDone] = useState<string | null>(null);
  const name = node.attrs.name as string;
  const field = ctx.props.fields[name];
  if (!field || !DEFAULTABLE.has(field.type) || field.readonly || ctx.props.arch.attrs.settings) return null;
  const label = node.attrs.string ?? field.string ?? name;
  const run = async (method: "set_default" | "clear_default", scope: "user" | "all") => {
    const value = toWrite(ctx.record.values[name], field.type, undefined, ctx.props.models);
    const args = method === "set_default" ? [ctx.props.model, name, value, scope] : [ctx.props.model, name, scope];
    try {
      await call("sys.field_default", method, { args });
      setDone(method === "set_default" ? "Saved as the default." : "Default cleared.");
    } catch (err) {
      setDone(err instanceof Error ? err.message : String(err));
    }
  };
  return (
    <Popover.Root onOpenChange={() => setDone(null)}>
      <Popover.Trigger className="md-field-menu" aria-label="Field options" title={`Options of ${label}`}>
        ⋮
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content className="md-popover" align="start" sideOffset={4}>
          <div className="md-panel" role="menu" aria-label={`${label} menu`}>
            <button type="button" role="menuitem" className="md-menu-item" onClick={() => run("set_default", "user")}>
              Use this value as my default
            </button>
            {session.is_admin ? (
              <button type="button" role="menuitem" className="md-menu-item" onClick={() => run("set_default", "all")}>
                Use this value as everyone's default
              </button>
            ) : null}
            <button type="button" role="menuitem" className="md-menu-item" onClick={() => run("clear_default", "user")}>
              Clear my default
            </button>
            {done ? <p className="md-subtle" role="status">{done}</p> : null}
          </div>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

function renderField(node: ArchNode, ctx: Ctx) {
  const { props, record } = ctx;
  return (
    <Field
      node={node}
      model={props.model}
      id={record.id}
      values={record.values}
      fields={props.fields}
      models={props.models}
      scope={record.scope}
      mode="form"
      onChange={record.update}
    />
  );
}

function renderGroup(node: ArchNode, ctx: Ctx): ReactNode {
  const nested = node.children.length > 0 && node.children.every((c) => c.tag === "group" || evalFlag(c.attrs.invisible, ctx.record.scope));
  const title = node.attrs.string ? <h3 className="md-group-title">{node.attrs.string}</h3> : null;
  if (nested) {
    return (
      <div className="md-group md-group-columns" data-name={node.attrs.name} id={node.attrs.name && node.attrs.string ? `settings-${node.attrs.name}` : undefined}>
        {title}
        <div className="md-columns">{node.children.map((child, i) => renderNode(child, ctx, i))}</div>
      </div>
    );
  }
  return (
    <div className="md-group" data-name={node.attrs.name}>
      {title}
      <div className="md-grid">
        {node.children.map((child, i) => {
          if (evalFlag(child.attrs.invisible, ctx.record.scope)) return null;
          if (child.tag === "field") {
            const type = ctx.props.fields[child.attrs.name]?.type;
            const wide = type === "one2many" || (type === "many2many" && child.children.length > 0);
            return child.attrs.nolabel || wide ? (
              <div key={i} className="md-cell md-wide" id={`f-${child.attrs.name}`}>
                {wide && !child.attrs.nolabel ? <Label node={child} fields={ctx.props.fields} /> : null}
                {renderField(child, ctx)}
              </div>
            ) : (
              <div key={i} className="md-row">
                <div className="md-label-cell">
                  <Label node={child} fields={ctx.props.fields} />
                  <FieldMenu node={child} ctx={ctx} />
                </div>
                <div className="md-cell" id={`f-${child.attrs.name}`}>
                  {renderField(child, ctx)}
                </div>
              </div>
            );
          }
          return (
            <div key={i} className="md-cell md-wide">
              {renderNode(child, ctx, i)}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function Notebook({ node, ctx }: { node: ArchNode; ctx: Ctx }) {
  const pages = node.children.filter((page) => !evalFlag(page.attrs.invisible, ctx.record.scope));
  const [active, setActive] = useState(0);
  const current = pages[Math.min(active, pages.length - 1)];
  return (
    <div className="md-notebook">
      <div role="tablist" className="md-tabs">
        {pages.map((page, i) => (
          <button
            key={page.attrs.name ?? i}
            type="button"
            role="tab"
            aria-selected={page === current}
            className={page === current ? "md-active" : undefined}
            onClick={() => setActive(i)}
          >
            {page.attrs.string}
          </button>
        ))}
      </div>
      {current ? (
        <div role="tabpanel" className="md-page">
          {current.children.map((child, i) => renderNode(child, ctx, i))}
        </div>
      ) : null}
    </div>
  );
}

function renderNode(node: ArchNode, ctx: Ctx, key: number): ReactNode {
  if (evalFlag(node.attrs.invisible, ctx.record.scope)) return null;
  switch (node.tag) {
    case "field":
      return (
        <div key={key} className="md-inline-field" id={`f-${node.attrs.name}`}>
          {renderField(node, ctx)}
        </div>
      );
    case "group":
      return <div key={key}>{renderGroup(node, ctx)}</div>;
    case "notebook":
      return <Notebook key={key} node={node} ctx={ctx} />;
    case "separator":
      return (
        <div key={key} className="md-separator">
          {node.attrs.string ? <h3>{node.attrs.string}</h3> : <hr />}
        </div>
      );
    case "label":
      return <Label key={key} node={node} fields={ctx.props.fields} />;
    case "button":
      return (
        <button
          key={key}
          type="button"
          className={`md-button ${node.attrs.class ?? ""}`}
          title={node.attrs.help}
          onClick={() => ctx.runButton(node)}
        >
          {node.attrs.icon ? <span aria-hidden="true">{node.attrs.icon} </span> : null}
          {node.attrs.string ?? node.attrs.name}
        </button>
      );
    case "header":
      return (
        <div key={key} className="md-form-header">
          {node.children.map((child, i) => renderNode(child, ctx, i))}
        </div>
      );
    case "chatter":
      return ctx.record.id && !ctx.props.embedded ? (
        <Chatter key={key} model={ctx.props.model} id={ctx.record.id as number} context={ctx.props.context} />
      ) : null;
    case "sheet":
      return (
        <div key={key} className={`md-sheet ${node.attrs.class ?? ""}`}>
          {node.children.map((child, i) => renderNode(child, ctx, i))}
        </div>
      );
    default:
      return (
        <div key={key} className={node.attrs.class} data-name={node.attrs.name}>
          {node.children.map((child, i) => renderNode(child, ctx, i))}
        </div>
      );
  }
}

/** The titled groups of a settings page's sheet: its sections, listed above the form. */
function SettingsSections({ arch }: { arch: ArchNode }) {
  const sheet = arch.children.find((node) => node.tag === "sheet");
  const sections = (sheet?.children ?? []).filter((node) => node.tag === "group" && node.attrs.string);
  if (sections.length < 2) return null;
  return (
    <nav className="md-settings-nav" aria-label="Sections">
      {sections.map((node) => (
        <a key={node.attrs.name} href={`#settings-${node.attrs.name}`}>
          {node.attrs.string}
        </a>
      ))}
    </nav>
  );
}

/** A settings page (`<form settings>`): always a new record of a transient model, saved then
 * applied by its `execute` method; `onSaved` follows (the page then shows a fresh form). */
function SettingsForm(props: FormViewProps) {
  const record = useFormRecord(props);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const apply = async () => {
    setBusy(true);
    setNotice(null);
    try {
      const id = await record.save();
      if (!id) return;
      const result = await call<unknown>(props.model, "execute", { ids: [id], context: props.context });
      if (result && typeof result === "object" && "type" in (result as object)) {
        props.onAction?.(result as Action);
        return;
      }
      props.onSaved?.(id);
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };
  if (record.loading && !Object.keys(record.values).length) return <div className="md-loading">Loading…</div>;
  const ctx: Ctx = { props, record, runButton: () => undefined };
  return (
    <form
      className="md-form md-settings"
      aria-label={props.arch.attrs.string ?? "Settings"}
      onSubmit={(event) => {
        event.preventDefault();
        apply();
      }}
    >
      <div className="md-form-bar">
        <SettingsSections arch={props.arch} />
        <div className="md-form-buttons">
          <button type="submit" className="md-button md-primary" disabled={busy}>
            Save
          </button>
          <button type="button" className="md-button" disabled={busy} onClick={() => record.discard()}>
            Discard
          </button>
        </div>
      </div>
      {record.error || notice ? (
        <div className="md-error" role="alert">
          {record.error ?? notice}
        </div>
      ) : null}
      {props.arch.children.map((child, i) => renderNode(child, ctx, i))}
    </form>
  );
}

export function FormView(props: FormViewProps) {
  if (props.arch.attrs.settings === true) return <SettingsForm {...props} />;
  return <RecordForm {...props} />;
}

function RecordForm(props: FormViewProps) {
  const record = useFormRecord(props);
  const [busy, setBusy] = useState(false);
  const title = record.values.display_name || (record.id ? "" : "New");
  const { onTitle } = props;
  useEffect(() => onTitle?.(title), [title, onTitle]);

  // a button's failure (e.g. a UserError), shown until the next button or save
  const [notice, setNotice] = useState<string | null>(null);
  const save = async () => {
    setBusy(true);
    setNotice(null);
    const id = await record.save();
    setBusy(false);
    if (id) props.onSaved?.(id);
    return id;
  };

  const runButton = async (node: ArchNode) => {
    if (node.attrs.confirm && !window.confirm(node.attrs.confirm)) return;
    setNotice(null);
    const id = await save();
    if (!id) return;
    if (node.attrs.type === "action") {
      props.onAction?.(node.attrs.name);
      return;
    }
    const context = evalAttr(node.attrs.context, record.scope);
    let failure: string | null = null;
    try {
      const result = await call<unknown>(props.model, node.attrs.name, {
        ids: [id],
        context: { ...props.context, ...(context && typeof context === "object" ? (context as object) : {}) },
      });
      if (result && typeof result === "object" && "type" in (result as object)) {
        props.onAction?.(result as Action);
      }
    } catch (err) {
      failure = err instanceof Error ? err.message : String(err);
    } finally {
      await record.reload();
    }
    setNotice(failure); // after the reload, which clears the record's own error
  };

  if (record.loading && !Object.keys(record.values).length) return <div className="md-loading">Loading…</div>;
  const ctx: Ctx = { props, record, runButton };
  return (
    <form
      className="md-form"
      aria-label={props.arch.attrs.string ?? "Form"}
      onSubmit={(event) => {
        event.preventDefault();
        save();
      }}
    >
      <div className="md-form-bar">
        {props.embedded ? <span /> : <h2 className="md-form-title">{title}</h2>}
        <div className="md-form-buttons">
          {record.dirty || !record.id ? (
            <>
              <button type="submit" className="md-button md-primary" disabled={busy}>
                Save
              </button>
              <button type="button" className="md-button" onClick={() => (record.id ? record.discard() : props.onBack?.())}>
                Discard
              </button>
            </>
          ) : null}
          {record.id && !record.dirty && !props.embedded && props.reports?.length ? (
            <details className="md-print">
              <summary className="md-button">Print</summary>
              <div className="md-print-menu" role="menu">
                {props.reports.map((report) => (
                  <a
                    key={report.id}
                    role="menuitem"
                    href={reportUrl(report.report, [record.id as number])}
                    target="_blank"
                    rel="noopener"
                  >
                    {report.name}
                  </a>
                ))}
              </div>
            </details>
          ) : null}
          {record.id && !props.embedded && props.arch.attrs.delete !== false ? (
            <button
              type="button"
              className="md-button md-danger"
              onClick={async () => {
                if (!window.confirm("Delete this record?")) return;
                await record.remove();
                props.onSaved?.(null);
              }}
            >
              Delete
            </button>
          ) : null}
        </div>
      </div>
      {record.error || notice ? (
        <div className="md-error" role="alert">
          {record.error ?? notice}
        </div>
      ) : null}
      {props.arch.children.map((child, i) => renderNode(child, ctx, i))}
    </form>
  );
}
