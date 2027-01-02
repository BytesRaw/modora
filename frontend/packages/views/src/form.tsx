// SPDX-License-Identifier: Apache-2.0
/** The form view interpreter. */

import { locale, t } from "@modora/i18n";
import { type Access, type Action, actionOf, type ArchNode, call, countRelated, type Fields, type FormToolProps, type OnAction, type RecordAction, registry, type ReportAction, reportUrl, runMessage, runRecordAction, useSession, useShellSlots } from "@modora/core";
import { evalAttr, evalFlag } from "@modora/expr";
import {
  ActionSheet,
  ArchiveIcon,
  Button,
  ChevronLeftIcon,
  ChevronRightIcon,
  type ButtonVariant,
  CopyIcon,
  iconFor,
  InfoIcon,
  LinkIcon,
  Menu,
  type MenuEntry,
  MoreIcon,
  Popover,
  PrintIcon,
  RefreshIcon,
  SettingsIcon,
  StatBar,
  StatButton,
  Tabs,
  TrashIcon,
  useAboveKeyboard,
  useConfirm,
  usePhone,
  useToast,
  ViewSkeleton,
} from "@modora/ui";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ComponentType, type MouseEvent, type ReactNode, useEffect, useId, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { Chatter, threadQuery } from "./chatter";
import { toWrite } from "./arch";
import { ConflictDialog } from "./conflict";
import { RecordDetails } from "./details";
import { useDeveloper, WithDetails } from "./developer";
import { Field } from "./field";
import { type FormRecord, useFormRecord } from "./record";
import { buttonQuestion, variantOf } from "./buttons";
import { useRunning } from "./running";

export interface FormViewProps {
  model: string;
  id: number | null;
  arch: ArchNode;
  fields: Fields;
  models: Record<string, Fields>;
  context: Record<string, unknown>;
  /** What the user may do with the model's records: without it, everything. */
  access?: Access;
  /** After every save (with the record's id) and after a delete (id `null`). */
  onSaved?: (id: number | null) => void;
  /** A button's method returned an action, or an action button was clicked. */
  onAction?: OnAction;
  onBack?: () => void;
  /** The record's name changed (for breadcrumbs). */
  onTitle?: (title: string) => void;
  /** The record's place among the records the form was opened from: the pager moves to the
   * one before or after (`delta` -1 or 1), saving unsaved changes first. */
  pager?: { index: number; count: number; onMove: (delta: number) => void };
  /** Actions made in Settings, in the form's menu for the records they are for. */
  recordActions?: RecordAction[];
  /** Change the form's view in the studio, offered in the menu of a phone. */
  onCustomize?: () => void;
  /** The record's address, for *Copy link*. */
  link?: string;
  /** Reports of the model, offered in the Print menu of saved records. */
  reports?: ReportAction[];
  /** Shown in a dialog (a relation's record): no chatter, no Print or Delete, and the
   * dialog carries the title. */
  embedded?: boolean;
}

export interface Ctx {
  props: FormViewProps;
  record: FormRecord;
  /** The user may not change this record, or the view does not let anyone. */
  readonly?: boolean;
  /** An administrator turned the developer details on. */
  developer?: boolean;
  runButton: (node: ArchNode) => void;
  /** The button whose call has not ended yet: it shows so. */
  running: ArchNode | null;
  /** Something runs or is being saved: no button takes a click. */
  waiting: boolean;
  /** Fields that have to be filled in. */
  missing?: Set<string>;
  /** The head of the sheet: the record's title and its related-record buttons. */
  head?: ReactNode;
}

function ViewButton({ node, ctx, fallback }: { node: ArchNode; ctx: Ctx; fallback?: ButtonVariant }) {
  const icon = typeof node.attrs.icon === "string" ? node.attrs.icon : "";
  // an icon name of the library, or a short text (a symbol) shown before the label
  const Icon = /^[a-z][a-z-]*$/.test(icon) ? iconFor(icon, "doc") : undefined;
  return (
    <Button variant={variantOf(node, fallback)} icon={Icon} title={node.attrs.help} loading={ctx.running === node} disabled={ctx.waiting} onClick={() => ctx.runButton(node)}>
      {icon && !Icon ? <span aria-hidden="true">{icon} </span> : null}
      {node.attrs.string ?? node.attrs.name}
    </Button>
  );
}

/** The related-record buttons of a form (`stat_buttons`): an icon, a count and a label. */
export function StatButtons({ node, ctx }: { node: ArchNode; ctx: Ctx }) {
  const { record } = ctx;
  const shown = node.children.filter((child) => child.tag === "stat_button" && !evalFlag(child.attrs.invisible, record.scope));
  const counted = shown.filter((child) => child.attrs.counts).map(actionOf);
  // of the models they count as well: a change of theirs asks again
  const counts = useQuery({
    queryKey: ["records", ctx.props.model, "counts", record.id, counted, record.link?.reads],
    queryFn: () => countRelated(counted, record.id as number),
    enabled: counted.length > 0 && record.id !== null,
    placeholderData: keepPreviousData,
  });
  if (!shown.length) return null;
  return (
    <StatBar>
      {shown.map((child, i) => {
        const count = child.attrs.count as string | undefined;
        const value = child.attrs.counts ? counts.data?.[actionOf(child)] : count ? record.values[count] : undefined;
        return (
          <StatButton
            key={child.attrs.name ?? i}
            icon={iconFor(child.attrs.icon as string | undefined, "doc")}
            value={count || child.attrs.counts ? (typeof value === "number" ? value.toLocaleString(locale()) : value === undefined ? null : String(value ?? 0)) : undefined}
            label={child.attrs.string ?? child.attrs.name}
            title={child.attrs.help}
            loading={ctx.running === child}
            disabled={ctx.waiting}
            onClick={() => ctx.runButton(child)}
          />
        );
      })}
    </StatBar>
  );
}

/** The `stat_buttons` node of a form's sheet, if any. */
export function statButtonsOf(arch: ArchNode): ArchNode | undefined {
  const sheet = arch.children.find((node) => node.tag === "sheet");
  return sheet?.children.find((node) => node.tag === "stat_buttons");
}

function Label({ node, ctx }: { node: ArchNode; ctx: Ctx }) {
  const name = node.attrs.name ?? node.attrs.for;
  const field = ctx.props.fields[name];
  // of the model, or of this view while its condition holds
  const required = field?.required || evalFlag(node.attrs.required, ctx.record.scope);
  return (
    <label className={`md-label${required ? " md-required" : ""}`} htmlFor={`f-${name}`} title={field?.help ?? undefined}>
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
  if (!field || !DEFAULTABLE.has(field.type) || field.readonly || ctx.readonly || ctx.props.arch.attrs.settings) return null;
  const label = node.attrs.string ?? field.string ?? name;
  const run = async (method: "set_default" | "clear_default", scope: "user" | "all") => {
    const value = toWrite(ctx.record.values[name], field.type, undefined, ctx.props.models);
    const args = method === "set_default" ? [ctx.props.model, name, value, scope] : [ctx.props.model, name, scope];
    try {
      await call("sys.field_default", method, { args });
      setDone(method === "set_default" ? t("Saved as the default.") : t("Default cleared."));
    } catch (err) {
      setDone(err instanceof Error ? err.message : String(err));
    }
  };
  const item = (text: string, onClick: () => void) => (
    <button type="button" role="menuitem" className="md-dropmenu-item" onClick={onClick}>
      <span className="md-dropmenu-text">{text}</span>
    </button>
  );
  return (
    <Popover
      label={t("{label} menu", { label })}
      className="md-dropmenu md-field-options"
      onOpenChange={() => setDone(null)}
      trigger={
        <button type="button" className="md-field-menu" aria-label={t("Field options")} title={t("Options of {label}", { label })}>
          <MoreIcon size={16} />
        </button>
      }
    >
      <div role="menu" aria-label={t("{label} menu", { label })}>
        {item(t("Use this value as my default"), () => run("set_default", "user"))}
        {session.is_admin ? item(t("Use this value as everyone's default"), () => run("set_default", "all")) : null}
        {item(t("Clear my default"), () => run("clear_default", "user"))}
      </div>
      {done ? <p className="md-field-options-done" role="status">{done}</p> : null}
    </Popover>
  );
}

function renderField(node: ArchNode, ctx: Ctx) {
  const { props, record } = ctx;
  const name = node.attrs.name as string;
  const field = (
    <Field
      node={node}
      model={props.model}
      id={record.id}
      values={record.values}
      fields={props.fields}
      models={props.models}
      scope={record.scope}
      mode="form"
      readonly={ctx.readonly}
      invalid={ctx.missing?.has(name)}
      link={{ ...record.link, onAction: props.onAction }}
      onChange={record.update}
    />
  );
  if (!ctx.developer || !props.fields[name]) return field;
  return (
    <WithDetails model={props.model} field={name} label={node.attrs.string ?? props.fields[name].string} onAction={props.onAction}>
      {field}
    </WithDetails>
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
                {wide && !child.attrs.nolabel ? <Label node={child} ctx={ctx} /> : null}
                {renderField(child, ctx)}
              </div>
            ) : (
              <div key={i} className="md-row">
                <div className="md-label-cell">
                  <Label node={child} ctx={ctx} />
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
  const [active, setActive] = useState("0");
  const index = Math.min(Number(active), pages.length - 1);
  const current = pages[index];
  if (!current) return null;
  return (
    <Tabs
      className="md-notebook"
      label={node.attrs.string ?? t("Pages")}
      value={String(index)}
      tabs={pages.map((page, i) => ({ value: String(i), label: page.attrs.string ?? page.attrs.name ?? `${i + 1}` }))}
      onChange={setActive}
    >
      <div className="md-page">{current.children.map((child, i) => renderNode(child, ctx, i))}</div>
    </Tabs>
  );
}

export function renderNode(node: ArchNode, ctx: Ctx, key: number): ReactNode {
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
      return <Label key={key} node={node} ctx={ctx} />;
    case "button":
      return <ViewButton key={key} node={node} ctx={ctx} />;
    case "header":
      // a page form shows its header in the floating bars; a dialog's form, here
      return ctx.props.embedded ? (
        <div key={key} className="md-form-header">
          {node.children.map((child, i) => renderNode(child, ctx, i))}
        </div>
      ) : null;
    case "stat_buttons":
      return null; // in the head of the sheet
    case "chatter":
      return ctx.record.id && !ctx.props.embedded ? (
        <Chatter key={key} model={ctx.props.model} id={ctx.record.id as number} context={ctx.props.context} />
      ) : null;
    case "sheet":
      return (
        <div key={key} className={`md-sheet ${node.attrs.class ?? ""}`}>
          {ctx.head}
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

/** Go to a section of the page. The address stays as it is: a change of it opens a screen anew,
 * which would show the form from its top and lose what was typed. */
function toSection(event: MouseEvent, id: string) {
  if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return; // a tab, a window
  event.preventDefault();
  const section = document.getElementById(id);
  const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  if (!section) return;
  section.scrollIntoView?.({ block: "start", behavior: still ? "auto" : "smooth" });
  section.tabIndex = -1;
  section.focus({ preventScroll: true }); // the next Tab goes on from there
}

/** The titled groups of a settings page's sheet: its sections, listed above the form. */
function SettingsSections({ arch }: { arch: ArchNode }) {
  const sheet = arch.children.find((node) => node.tag === "sheet");
  const sections = (sheet?.children ?? []).filter((node) => node.tag === "group" && node.attrs.string);
  if (sections.length < 2) return null;
  return (
    <nav className="md-settings-nav" aria-label={t("Sections")}>
      {sections.map((node) => (
        <a key={node.attrs.name} href={`#settings-${node.attrs.name}`} onClick={(event) => toSection(event, `settings-${node.attrs.name}`)}>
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
  const [developer] = useDeveloper();
  const phone = usePhone();
  const slots = useShellSlots();
  const formId = useId();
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
  const { running, runButton } = useFormButtons(props, record, record.save, setNotice);
  if (record.loading && !Object.keys(record.values).length) return <ViewSkeleton kind="form" />;
  const ctx: Ctx = { props, record, developer, runButton, running, waiting: busy || running !== null, missing: new Set(record.missing) };
  const discard = (
    <Button variant="quiet" disabled={ctx.waiting} onClick={() => record.discard()}>
      {t("Discard")}
    </Button>
  );
  const saves = (
    <Button type="submit" form={formId} variant="primary" loading={busy} disabled={running !== null}>
      {t("Save")}
    </Button>
  );
  const onBar = phone && slots.actions;
  return (
    <form
      id={formId}
      className="md-form md-settings"
      aria-label={props.arch.attrs.string ?? t("Settings")}
      onSubmit={(event) => {
        event.preventDefault();
        apply();
      }}
    >
      <div className="md-form-bar md-glass md-capsule">
        <SettingsSections arch={props.arch} />
        {onBar ? null : (
          <div className="md-form-buttons">
            {saves}
            {discard}
          </div>
        )}
      </div>
      {onBar && record.dirty
        ? createPortal(
            <div className="md-phone-actions md-phone-saving">
              {discard}
              {saves}
            </div>,
            slots.actions as HTMLElement,
          )
        : null}
      {record.error || notice ? (
        <div className="md-error" role="alert">
          {record.error ?? notice}
        </div>
      ) : null}
      {props.arch.children.map((child, i) => renderNode(child, ctx, i))}
    </form>
  );
}

/** The buttons of a form: a click saves the record, calls the button's method (or opens its
 * action) and reads the record again. One at a time: `running` is the button that works, and
 * no other click is taken until its call has ended. `setNotice` gets what went wrong. */
function useFormButtons(props: FormViewProps, record: FormRecord, save: () => Promise<number | null>, setNotice: (text: string | null) => void) {
  const confirm = useConfirm();
  const { running, run } = useRunning<ArchNode>();
  const press = async (node: ArchNode) => {
    setNotice(null);
    const id = await save();
    if (!id) return;
    if (node.attrs.type === "action") {
      try {
        if ((await props.onAction?.(actionOf(node), { from: { model: props.model, id } })) === true) await record.reload();
      } catch (err) {
        setNotice(err instanceof Error ? err.message : String(err));
      }
      return;
    }
    const context = evalAttr(node.attrs.context, record.scope);
    let failure: string | null = null;
    let left = false; // the page starts anew somewhere else: this record may be gone
    try {
      const result = await call<unknown>(props.model, node.attrs.name, {
        ids: [id],
        context: { ...props.context, ...(context && typeof context === "object" ? (context as object) : {}) },
      });
      if (result && typeof result === "object" && "type" in (result as object)) {
        await props.onAction?.(result as Action);
        left = (result as Action).target === "main";
      }
    } catch (err) {
      failure = err instanceof Error ? err.message : String(err);
    } finally {
      if (!left) await record.reload();
    }
    setNotice(failure); // after the reload, which clears the record's own error
  };
  const runButton = async (node: ArchNode) => {
    if (node.attrs.confirm && !(await confirm(buttonQuestion(node)))) return;
    await run(node, () => press(node));
  };
  return { running, runButton };
}

export function FormView(props: FormViewProps) {
  if (props.arch.attrs.settings === true) return <SettingsForm {...props} />;
  return <RecordForm {...props} />;
}

/** Ask for the thread of the record a form opens along with the record, in one request, rather
 * than once the record is there to show it under. */
function useThread({ model, id, arch, context, embedded }: FormViewProps): void {
  const client = useQueryClient();
  const shows = !embedded && arch.children.some((node) => node.tag === "chatter" && !node.attrs.invisible);
  useEffect(() => {
    if (id && shows) void client.prefetchQuery(threadQuery({ model, id, context }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [client, model, id, shows]);
}

function RecordForm(props: FormViewProps) {
  const record = useFormRecord(props);
  useThread(props);
  const [developer] = useDeveloper();
  const confirm = useConfirm();
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const title = record.values.display_name || (record.id ? "" : ((props.arch.attrs.string as string | undefined) ?? t("New")));
  useSyncExternalStore(registry.formTools.subscribe, registry.formTools.snapshot);
  const { onTitle } = props;
  useEffect(() => onTitle?.(title), [title, onTitle]);

  // a button's failure (e.g. a UserError), shown until the next button or save
  const [notice, setNotice] = useState<string | null>(null);
  const [details, setDetails] = useState(false);
  // which actions are for this record, as it is now
  const conditional = !props.embedded && record.id !== null && (props.recordActions ?? []).some((action) => action.in_form && action.conditional);
  const matching = useQuery({
    queryKey: ["records", props.model, "matching-actions", record.id, record.dirty ? null : record.values],
    queryFn: () => call<number[]>("sys.action", "matching_actions", { args: [props.model, record.id as number] }),
    enabled: conditional && !record.dirty && !record.loading,
    placeholderData: keepPreviousData,
  });
  const save = async () => {
    setBusy(true);
    setNotice(null);
    const id = await record.save();
    setBusy(false);
    if (id) props.onSaved?.(id);
    return id;
  };

  const { running, runButton } = useFormButtons(props, record, save, setNotice);
  const waiting = busy || running !== null;
  // on a phone the actions are in the bar at the bottom (without a shell, in the page)
  const bar = useShellSlots().actions;
  const phone = usePhone() && !props.embedded;
  const formId = useId();
  useAboveKeyboard(phone);

  if (record.loading && !Object.keys(record.values).length) return <ViewSkeleton kind="form" />;
  const { embedded } = props;
  const stats = statButtonsOf(props.arch);
  const head = (
    <div className="md-sheet-head">
      {embedded || (phone && bar) ? null : <h2 className="md-form-title">{title}</h2>}
      {stats && !evalFlag(stats.attrs.invisible, record.scope) ? <StatButtons node={stats} ctx={{ props, record, runButton, running, waiting }} /> : null}
    </div>
  );
  // `edit=False` is about saved records: such a view may still be the one that creates them
  const readonly = !record.rights.write || (Boolean(record.id) && props.arch.attrs.edit === false);
  const hasSheet = props.arch.children.some((node) => node.tag === "sheet");
  const ctx: Ctx = { props, record, readonly, developer, runButton, running, waiting, missing: new Set(record.missing), head: hasSheet ? head : undefined };
  // `create: false`: a page of buttons, nothing to save on its own
  const unsaved = !readonly && (record.id ? record.dirty : props.arch.attrs.create !== false);
  const discard = () => (record.id ? record.discard() : props.onBack?.());
  const remove = async () => {
    const name = record.values.display_name;
    const deleted = await confirm({
      title: name ? t("Delete “{name}”?", { name }) : t("Delete this record?"),
      message: t("This cannot be undone."),
      confirmLabel: t("Delete"),
      tone: "danger",
      action: () => record.remove(),
    });
    if (!deleted) return;
    toast.show({ message: name ? t("“{name}” deleted", { name }) : t("Record deleted"), tone: "success" });
    props.onSaved?.(null);
  };
  // actions made in Settings
  const run = async (action: RecordAction) => {
    if (action.confirm && !(await confirm({ title: action.confirm, confirmLabel: action.name, tone: "primary" }))) return;
    setNotice(null);
    const id = record.dirty ? await save() : record.id;
    if (!id) return;
    setBusy(true);
    let failure: string | null = null;
    try {
      const done = await runRecordAction(action.id, [id], props.context);
      if (done.state === "failed") failure = done.error;
      else toast.show({ message: done.error ? runMessage(action.name, done) : t("{action}: done", { action: action.name }), tone: done.error ? undefined : "success" });
      if (done.action) props.onAction?.(done.action);
    } catch (err) {
      failure = err instanceof Error ? err.message : String(err);
    } finally {
      await record.reload();
      setBusy(false);
    }
    setNotice(failure);
    if (!failure) props.onSaved?.(id);
  };
  // what every record can do, by the user's rights
  const attempt = async (run: () => Promise<unknown>, done: string) => {
    setNotice(null);
    setBusy(true);
    try {
      await run();
      toast.show({ message: done, tone: "success" });
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };
  const duplicate = () =>
    attempt(async () => {
      const id = record.dirty ? await save() : record.id;
      if (!id) throw new Error(t("Save the record first."));
      const [copy] = await call<number[]>(props.model, "copy", { ids: [id], context: props.context });
      props.onSaved?.(copy);
    }, t("Duplicated: this is the copy"));
  const setActive = (active: boolean) =>
    attempt(async () => {
      await call(props.model, "write", { ids: [record.id as number], args: [{ active }], context: props.context });
      await record.reload();
      props.onSaved?.(record.id);
    }, active ? t("Restored") : t("Archived"));
  const link = props.link;
  const copyLink = () => {
    if (!link) return;
    const url = `${window.location.origin}${link}`;
    const written = navigator.clipboard?.writeText(url) ?? Promise.reject(new Error(t("no clipboard")));
    written.then(
      () => toast.show({ message: t("Link copied"), tone: "success" }),
      () => toast.show({ message: url }), // no clipboard without https: shown to copy by hand
    );
  };
  const archivable = record.id && !readonly && props.fields.active?.store && !props.fields.active.readonly && record.values.active !== undefined;
  const made = (props.recordActions ?? []).filter((action) => action.in_form && (!action.conditional || matching.data?.includes(action.id)));
  const more: MenuEntry[] =
    record.id && !embedded
      ? [
          ...made.map((action) => ({ label: action.name, disabled: waiting, onSelect: () => void run(action) })),
          ...(made.length ? [{ type: "separator" as const }] : []),
          ...(props.access?.create !== false && props.arch.attrs.create !== false ? [{ label: t("Duplicate"), icon: CopyIcon, disabled: waiting, onSelect: () => void duplicate() }] : []),
          ...(archivable
            ? [
                record.values.active
                  ? { label: t("Archive"), icon: ArchiveIcon, disabled: waiting || record.dirty, onSelect: () => void setActive(false) }
                  : { label: t("Restore"), icon: RefreshIcon, disabled: waiting || record.dirty, onSelect: () => void setActive(true) },
              ]
            : []),
          ...(link ? [{ label: t("Copy link"), icon: LinkIcon, onSelect: copyLink }] : []),
          { label: t("Record details"), icon: InfoIcon, onSelect: () => setDetails(true) },
        ]
      : [];
  const header = props.arch.children.find((node) => node.tag === "header" && !evalFlag(node.attrs.invisible, record.scope));
  const visible = (header?.children ?? []).filter((child) => !evalFlag(child.attrs.invisible, record.scope));
  const commands = visible.filter((child) => child.tag !== "field");
  const statuses = visible.filter((child) => child.tag === "field");
  const reports = record.id && !record.dirty ? (props.reports ?? []) : [];
  const deletable = record.rights.unlink && props.arch.attrs.delete !== false;
  const tools = record.id && !embedded ? registry.formTools.keys().sort() : [];
  const printed = reports.map((report) => ({
    label: report.name,
    onSelect: () => void window.open(reportUrl(report.report, [record.id as number]), "_blank", "noopener"),
  }));
  const { pager } = props;
  const move = async (delta: number) => {
    if (unsaved && !(await save())) return; // the record stays open with its error
    pager?.onMove(delta);
  };
  const pagerBar =
    pager && !embedded ? (
      <div className="md-form-pager md-glass md-capsule" role="group" aria-label={t("Pager")}>
        <span className="md-form-pager-count">
          {pager.index + 1} / {pager.count}
        </span>
        <button
          type="button"
          className="md-icon-button"
          aria-label={t("Previous record")}
          title={t("Previous record")}
          disabled={pager.index === 0 || waiting}
          onClick={() => move(-1)}
        >
          <ChevronLeftIcon />
        </button>
        <button
          type="button"
          className="md-icon-button"
          aria-label={t("Next record")}
          title={t("Next record")}
          disabled={pager.index >= pager.count - 1 || waiting}
          onClick={() => move(1)}
        >
          <ChevronRightIcon />
        </button>
      </div>
    ) : null;
  const toolButtons = tools.map((name) => {
    const Tool = registry.formTools.get(name) as ComponentType<FormToolProps>;
    return <Tool key={name} model={props.model} id={record.id as number} label={title} />;
  });
  const buttons = commands.filter((child) => child.tag === "button");
  // the form's first button, unless another is marked as the main one; never one that destroys
  const main = buttons.find((child) => variantOf(child) === "primary") ?? buttons.find((child) => variantOf(child) !== "danger");
  const others: MenuEntry[] = [
    ...more.slice(0, made.length),
    ...printed.map((entry) => ({ ...entry, icon: PrintIcon })),
    ...more.slice(made.length),
    ...(props.onCustomize ? [{ label: t("Customize this screen"), icon: SettingsIcon, onSelect: props.onCustomize }] : []),
    ...(deletable ? [{ label: t("Delete"), icon: TrashIcon, danger: true, disabled: waiting, onSelect: () => void remove() }] : []),
  ];
  const secondary = commands.filter((child) => child !== main);
  const phoneBar =
    phone && bar
      ? createPortal(
          unsaved ? (
            <div className="md-phone-actions md-phone-saving" role="toolbar" aria-label={t("Unsaved changes")}>
              <Button variant="quiet" disabled={waiting} onClick={discard}>
                {t("Discard")}
              </Button>
              <Button type="submit" form={formId} variant="primary" loading={busy && !running} disabled={waiting}>
                {t("Save")}
              </Button>
            </div>
          ) : secondary.length || others.length || toolButtons.length || main ? (
            <div className="md-phone-actions" role="toolbar" aria-label={t("Actions")}>
              {secondary.length || others.length || toolButtons.length ? (
                <ActionSheet
                  trigger={
                    <button type="button" className={main ? "md-icon-button" : "md-btn md-btn-quiet"} aria-label={t("More actions")}>
                      <MoreIcon />
                      {main ? null : <span>{t("More actions")}</span>}
                    </button>
                  }
                  entries={others}
                >
                  {secondary.map((child, i) => renderNode(child, ctx, i))}
                  {toolButtons}
                </ActionSheet>
              ) : null}
              {main ? <ViewButton node={main} ctx={ctx} /> : null}
            </div>
          ) : null,
          bar,
        )
      : null;
  return (
    <form
      id={formId}
      className={`md-form${embedded ? " md-form-embedded" : ""}${unsaved && !embedded ? " md-form-unsaved" : ""}`}
      aria-label={props.arch.attrs.string ?? t("Form")}
      onSubmit={(event) => {
        event.preventDefault();
        save();
      }}
      onInput={(event) => record.typing(true, (event.target as HTMLInputElement).name)}
      onBlur={() => record.typing(false)}
    >
      {embedded ? (
        <div className="md-form-bar">
          <span />
          {unsaved ? (
            <div className="md-form-buttons">
              <Button type="submit" variant="primary" loading={busy && !running} disabled={waiting}>
                {t("Save")}
              </Button>
              <Button variant="quiet" disabled={waiting} onClick={discard}>
                {t("Discard")}
              </Button>
            </div>
          ) : null}
        </div>
      ) : phone && bar ? (
        statuses.length || pagerBar ? (
          <div className="md-form-line">
            {statuses.map((child, i) => renderNode(child, ctx, i))}
            {pagerBar}
          </div>
        ) : null
      ) : commands.length || statuses.length || reports.length || deletable || tools.length || more.length || pagerBar ? (
        <div className="md-form-actions">
          {commands.length || reports.length || deletable || tools.length || more.length ? (
          <div className="md-form-commands md-glass md-capsule" role="toolbar" aria-label={t("Actions")}>
            {commands.map((child, i) => (child.tag === "button" ? <ViewButton key={i} node={child} ctx={ctx} fallback="quiet" /> : renderNode(child, ctx, i)))}
            {reports.length ? (
              <Menu
                label={t("Print")}
                align="start"
                trigger={
                  <Button variant="quiet" icon={PrintIcon} className="md-print" aria-haspopup="menu">
                    {t("Print")}
                  </Button>
                }
                entries={printed}
              />
            ) : null}
            {toolButtons}
            {deletable ? (
              <Button variant="quiet" icon={TrashIcon} className="md-form-delete" disabled={waiting} onClick={remove}>
                {t("Delete")}
              </Button>
            ) : null}
            {more.length ? (
              <Menu
                label={t("More")}
                entries={more}
                trigger={
                  <button type="button" className="md-icon-button md-form-more" aria-label={t("More")} title={t("More")}>
                    <MoreIcon />
                  </button>
                }
              />
            ) : null}
          </div>
          ) : null}
          {statuses.length ? (
            <div className="md-form-status md-glass md-capsule">{statuses.map((child, i) => renderNode(child, ctx, i))}</div>
          ) : null}
          {pagerBar}
        </div>
      ) : null}
      {details && record.id ? <RecordDetails model={props.model} id={record.id} onClose={() => setDetails(false)} /> : null}
      <ConflictDialog record={record} fields={props.fields} arch={props.arch} onSaved={(id) => props.onSaved?.(id)} />
      {record.stale && !record.conflict ? (
        <div className="md-notice" role="status">
          {t("Someone changed this record while you were editing it. Saving will show you what changed.")}
        </div>
      ) : null}
      {record.error || notice ? (
        <div className="md-error" role="alert">
          {record.error ?? notice}
        </div>
      ) : !record.id && readonly ? (
        <div className="md-error" role="alert">
          {t("You are not allowed to create these records.")}
        </div>
      ) : null}
      <div className="md-form-body">
        {hasSheet ? null : head}
        {props.arch.children.map((child, i) => renderNode(child, ctx, i))}
      </div>
      {phoneBar}
      {unsaved && !embedded && !(phone && bar) ? (
        <div className="md-save-bar md-glass md-capsule" role="region" aria-label={t("Unsaved changes")}>
          <span className="md-save-text">{record.id ? t("Unsaved changes") : t("New record")}</span>
          <Button variant="quiet" disabled={waiting} onClick={discard}>
            {t("Discard")}
          </Button>
          <Button type="submit" variant="primary" loading={busy && !running} disabled={waiting}>
            {t("Save")}
          </Button>
        </div>
      ) : null}
    </form>
  );
}
