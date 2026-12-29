// SPDX-License-Identifier: Apache-2.0
/** A window action: search, view switcher, and the view of the current type. In the shell,
 * the breadcrumbs and the search go to the top bar (`useShellSlots`). */

import { t } from "@modora/i18n";
import {
  type Action,
  actionRef,
  call,
  FULL_ACCESS,
  loadReports,
  loadViews,
  bus,
  onRecordsChanged,
  studioOff,
  useFollowRecords,
  usePresence,
  screen,
  today,
  useKept,
  useSession,
  useShellSlots,
  viewsShowing,
  viewTypes,
  type OnAction,
} from "@modora/core";
import { evalAttr, type Scope } from "@modora/expr";
import { BarChartIcon, Button, CalendarIcon, CheckCircleIcon, ChevronDownIcon, ClockIcon, ColumnsIcon, DashboardIcon, DownloadIcon, KanbanIcon, ListIcon, Menu, type MenuEntry, MoreIcon, PivotIcon, PlusIcon, SegmentedControl, SettingsIcon, UploadIcon, PhoneTrail, usePhone, ViewSkeleton } from "@modora/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Fragment, lazy, type ReactNode, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ActivityView } from "./activity";
import { andDomains } from "./arch";
import { CalendarView } from "./calendar";
import { Presence } from "./conflict";
import { DashboardView } from "./dashboard";
import { DeveloperDetails, useDeveloper } from "./developer";
import { ExportDialog, ImportDialog } from "./exchange";
import { FormView } from "./form";
import { GraphView } from "./graph";
import { KanbanView } from "./kanban";
import { type ListCommand, ListView } from "./list";
import { PivotView } from "./pivot";
import { type Favorite, SearchView, type SearchState } from "./search";
import { RecordServicesProvider } from "./services";
import { shownIds } from "./shown";

/** A breadcrumb before the action's own: an action or record opened earlier. */
export interface Breadcrumb {
  label: string;
  onClick: () => void;
}

export interface ActionViewProps {
  action: Action;
  /** Breadcrumbs of the actions opened before this one. */
  breadcrumbs?: Breadcrumb[];
  view: string | null;
  recordId: number | null;
  onNavigate: (state: { view: string; id: number | null }) => void;
  /** Open an action, on some of its records when `drill` names them. */
  onAction: OnAction;
}

/** The editor of a form, loaded when somebody customizes one. */
const FormStudio = lazy(() => import("./studio/form-studio"));
/** The editor of a list or board and its search. */
const ScreenStudio = lazy(() => import("./studio/screen-studio"));

const LABELS: Record<string, string> = { list: t("List"), kanban: t("Kanban"), form: t("Form"), pivot: t("Pivot"), graph: t("Graph"), calendar: t("Calendar"), activity: t("Activities"), dashboard: t("Dashboard") };
const ICONS: Record<string, typeof ListIcon> = { list: ListIcon, kanban: KanbanIcon, pivot: PivotIcon, graph: BarChartIcon, calendar: CalendarIcon, activity: ClockIcon, dashboard: DashboardIcon };
/** Views that show records, where a new one can be made; the others show groups. */
const OF_RECORDS = new Set(["list", "kanban", "calendar"]);

const NO_GROUPS: string[] = [];

/** The `search_defaults` of an action's context: names of the search view's filters and
 * group-bys active when the action opens. */
function searchDefaults(context: Record<string, unknown> | null): string[] {
  const names = context?.search_defaults;
  return Array.isArray(names) ? names.filter((name): name is string => typeof name === "string") : [];
}

export function ActionView({ action, breadcrumbs = [], view, recordId, onNavigate, onAction }: ActionViewProps) {
  const session = useSession();
  const client = useQueryClient();
  const slots = useShellSlots();
  const [developer] = useDeveloper();
  const phone = usePhone();
  const [pagerSlot, setPagerSlot] = useState<HTMLElement | null>(null);
  // the records of the list or board page the form was opened from, for the form's pager
  const [browse, setBrowse] = useKept<number[]>("browse", []);
  const model = action.res_model ?? "";
  const types = viewTypes(action);
  const multi = types.filter((t) => t !== "form");
  // what a new record starts with, from the place it was asked for (a day of a calendar)
  const [defaults, setDefaults] = useKept<Record<string, unknown> | null>("new", null);
  // the records behind a number of a pivot or graph, in the list
  const [drill, setDrill] = useKept<{ conditions: unknown[]; label: string } | null>("drill", null);
  const analysis = ["pivot", "graph", "dashboard"].some((type) => types.includes(type));
  // (a dashboard has no search: its tiles are of several models)
  const current = view && (types.includes(view) || ((view === "list" || view === "form") && analysis)) ? view : action.res_id ? "form" : (types[0] ?? "list");
  const viewId = action.view_id ?? null;
  const descriptions = useQuery({
    queryKey: ["views", model, types, viewId],
    queryFn: () => loadViews(model, [...new Set([...types, ...(analysis ? ["list"] : []), "form", "search"])], viewId ? { [types[0]]: viewId } : {}),
    // another view is offered: the screen stays as it is until its description is here
    placeholderData: (before, query) => (query?.queryKey[1] === model && query.queryKey[3] === viewId ? before : undefined),
    structuralSharing: false, // views may hold each other
    staleTime: Number.POSITIVE_INFINITY,
  });
  const favorites = useQuery({
    queryKey: ["favorites", model, action.id],
    queryFn: () =>
      call<Favorite[]>("sys.saved_search", "get_saved", { args: [model, action.id], together: true }).catch(() => [] as Favorite[]),
    staleTime: Number.POSITIVE_INFINITY,
    enabled: !!model,
  });
  const reports = useQuery({
    queryKey: ["reports", model],
    queryFn: () => loadReports(model),
    staleTime: Number.POSITIVE_INFINITY,
    enabled: !!model,
  });
  const scope: Scope = useMemo(
    () => ({ context: action.context ?? {}, uid: session.uid, today: today(session.tz) }),
    [action.context, session.uid, session.tz],
  );
  const actionDomain = useMemo(() => {
    const domain = evalAttr(action.domain, scope);
    return Array.isArray(domain) ? domain : [];
  }, [action.domain, scope]);
  // `null` until the search view has said what is searched at first: the records wait for it
  const [search, setSearch] = useKept<SearchState | null>("search", null);
  const [title, setTitle] = useState("");
  // what Ora sees: this action, and its open record
  const openId = current === "form" ? (recordId ?? action.res_id ?? null) : null;
  useEffect(() => {
    screen.set({ action: action.name, model, id: openId, ids: [], label: openId ? title : undefined });
  }, [action.name, model, openId, title]);
  useEffect(() => () => screen.set({}), []);
  // lists and kanbans reload when others, or Ora, changed records of the model
  useFollowRecords(model, () => shownIds(client, model, openId));
  const others = usePresence(model, openId, session.uid);
  useEffect(
    () => onRecordsChanged((models) => {
      if (models.includes(model)) client.invalidateQueries({ queryKey: ["records", model] });
    }),
    [client, model],
  );
  // somebody changed screens in the studio: every open page shows it
  useEffect(
    () => bus.subscribe("broadcast", (message) => {
      if (message.type !== "views/changed") return;
      client.invalidateQueries(viewsShowing((message.payload as { model: string }).model));
      client.invalidateQueries({ queryKey: ["action"] }); // the views it offers
    }),
    [client],
  );
  const [customizing, setCustomizing] = useState(false);
  useEffect(() => setCustomizing(false), [current, recordId]);
  const [exchange, setExchange] = useState<"import" | "export" | null>(null);
  const [adding, setAdding] = useState(0); // rows added to an editable list
  // what the menu of a phone asks of the list
  const [command, setCommand] = useState<{ name: ListCommand; at: number } | null>(null);
  // what a new record of the column on a phone's screen starts with
  const startsWith = useRef<Record<string, unknown> | null>(null);
  const setStartsWith = useCallback((values: Record<string, unknown> | null) => void (startsWith.current = values), []);
  const [applied, setApplied] = useState(0); // settings pages: a fresh form after each save
  const [last, setLast] = useKept("view", multi[0] ?? "list"); // the view a form returns to
  useEffect(() => {
    if (current !== "form") setLast(current);
  }, [current, setLast]);
  // Field descriptions by model, built once per loaded description: views key their record
  // loads on them, so a new object on every render would reload the form (and lose edits).
  const fieldsOf = useMemo(
    () =>
      Object.fromEntries(
        Object.entries(descriptions.data?.models ?? {}).map(([name, m]) => [name, m.fields]),
      ),
    [descriptions.data],
  );
  // The form keeps its state when a new record it saved gets its id in the URL; opening
  // another record (or a new one) mounts a fresh form.
  const savedInto = useRef<number | null>(null);
  const form = useRef({ id: recordId, key: 0 });
  if (form.current.id !== recordId) {
    const same = recordId !== null && recordId === savedInto.current;
    form.current = { id: recordId, key: same ? form.current.key : form.current.key + 1 };
    savedInto.current = null;
  }

  if (descriptions.error) {
    return <div className="md-error" role="alert">{(descriptions.error as Error).message}</div>;
  }
  if (!descriptions.data || (current !== "form" && favorites.isPending)) return <ViewSkeleton kind={current} />;
  const { views } = descriptions.data;
  const fields = fieldsOf[model] ?? {};
  const access = descriptions.data.models[model]?.access ?? FULL_ACCESS;
  const settings = current === "form" && views.form?.arch.attrs.settings === true;
  const context = { ...(action.context ?? {}), ...search?.context };
  const drilled = current === "list" ? drill : null;
  const domain = andDomains(actionDomain, search?.domain, drilled?.conditions);
  const groupBy = drilled ? NO_GROUPS : (search?.groupBy ?? NO_GROUPS);
  const formContext = defaults ? { ...context, ...Object.fromEntries(Object.entries(defaults).map(([name, value]) => [`default_${name}`, value])) } : context;
  const openNew = (values: Record<string, unknown> | null = null) => {
    setDefaults(values);
    onNavigate({ view: "form", id: null });
  };
  const openDrill = (conditions: unknown[], label: string) => {
    setDrill({ conditions, label });
    onNavigate({ view: "list", id: null });
  };
  const open = (id: number, ids?: number[]) => {
    setDefaults(null);
    if (ids) setBrowse(ids);
    onNavigate({ view: "form", id });
  };
  const at = recordId !== null ? browse.indexOf(recordId) : -1;
  const pager = at >= 0 && browse.length > 1 ? { index: at, count: browse.length, onMove: (delta: number) => {
    const next = browse[at + delta];
    if (next !== undefined) onNavigate({ view: "form", id: next });
  } } : undefined;
  const back = () => onNavigate({ view: last, id: null });
  // an editable list adds the record as a row (its groups, and phones, open the form)
  const inList = current === "list" && Boolean(views.list?.arch.attrs.editable) && !groupBy.length && !phone;
  const Analysis = current === "pivot" ? PivotView : GraphView;

  const customizable = session.studio && !settings && !customizing && !studioOff();
  const details = developer ? <DeveloperDetails model={model} view={views[current]?.id} action={action.id} label={t("this screen")} onAction={onAction} /> : null;
  const onForm = current === "form" && !settings;
  const before = breadcrumbs.at(-1);
  // a phone's top bar has room for the title: the step before it is the way back
  const crumbs: ReactNode = phone ? (
    <PhoneTrail title={onForm ? (recordId ? title : t("New")) : action.name} back={onForm ? { label: action.name, onClick: back } : before}>
      {onForm ? <Presence others={others} /> : null}
      {details}
    </PhoneTrail>
  ) : (
    <nav className="md-breadcrumbs" aria-label={t("Breadcrumbs")}>
      {breadcrumbs.map((crumb, i) => (
        <Fragment key={i}>
          <button type="button" className="md-crumb" onClick={crumb.onClick}>
            {crumb.label}
          </button>
          <span className="md-crumb-sep" aria-hidden="true">/</span>
        </Fragment>
      ))}
      {onForm ? (
        <>
          <button type="button" className="md-crumb" onClick={back}>
            {action.name}
          </button>
          <span className="md-crumb-sep" aria-hidden="true">/</span>
          <span className="md-crumb-here" aria-current="page">{recordId ? title : t("New")}</span>
          <Presence others={others} />
        </>
      ) : (
        <h1 className="md-crumb-here">{action.name}</h1>
      )}
      {customizable ? (
        <button type="button" className="md-icon-button md-customize" aria-label={t("Customize this screen")} title={t("Customize this screen")} onClick={() => setCustomizing(true)}>
          <SettingsIcon size={16} />
        </button>
      ) : null}
      {details}
    </nav>
  );
  const searchBox: ReactNode =
    current !== "form" && current !== "dashboard" && !customizing ? (
      <SearchView
        key={model}
        arch={views.search.arch}
        fields={fields}
        scope={scope}
        defaults={searchDefaults(action.context)}
        onChange={setSearch}
        drill={drilled ? { label: drilled.label, onRemove: () => setDrill(null) } : undefined}
        favorites={{
          model,
          actionId: action.id,
          items: favorites.data ?? [],
          canShare: session.is_admin,
          onSaved: () => client.invalidateQueries({ queryKey: ["favorites", model, action.id] }),
        }}
      />
    ) : null;

  const makes = OF_RECORDS.has(current) && access.create && views[current]?.arch.attrs.create !== false;
  const imports = current === "list" && access.create && views.list?.arch.attrs.create !== false;
  const showView = (type: string) => {
    setDrill(null);
    onNavigate({ view: type, id: null });
  };
  const ask = (name: ListCommand) => () => setCommand({ name, at: Date.now() });
  const Icon = ICONS[current] ?? ListIcon;
  // a phone's toolbar: which view, how many records, everything else in a menu, and New
  const extras: MenuEntry[] = [
    ...(current === "list" ? [{ label: t("Choose records"), icon: CheckCircleIcon, onSelect: ask("choose") }, ...(groupBy.length ? [] : [{ label: t("Sort"), icon: ListIcon, onSelect: ask("sort") }]), { label: t("Columns"), icon: ColumnsIcon, onSelect: ask("columns") }] : []),
    ...(imports ? [{ label: t("Import"), icon: UploadIcon, onSelect: () => setExchange("import") }] : []),
    ...(current === "list" ? [{ label: t("Export"), icon: DownloadIcon, onSelect: () => setExchange("export") }] : []),
    ...(customizable ? [{ label: t("Customize this screen"), icon: SettingsIcon, onSelect: () => setCustomizing(true) }] : []),
  ];
  const phoneToolbar = (
    <div className="md-phone-toolbar">
      {multi.length > 1 ? (
        <Menu
          label={t("Views")}
          align="start"
          trigger={
            <button type="button" className="md-view-pick" aria-label={`View: ${LABELS[current] ?? current}`}>
              <Icon />
              {LABELS[current] ?? current}
              <ChevronDownIcon size={18} />
            </button>
          }
          entries={[{ type: "radio", value: current, options: multi.map((type) => ({ value: type, label: LABELS[type] ?? type, icon: ICONS[type] })), onChange: showView }]}
        />
      ) : null}
      <div className="md-control-pager" ref={setPagerSlot} />
      {extras.length ? (
        <Menu
          label={t("More")}
          entries={extras}
          trigger={
            <button type="button" className="md-icon-button" aria-label={t("More")}>
              <MoreIcon />
            </button>
          }
        />
      ) : null}
      {makes ? <Button variant="primary" icon={PlusIcon} className="md-round-new" aria-label={t("New")} onClick={() => openNew(startsWith.current)} /> : null}
    </div>
  );

  return (
    <RecordServicesProvider onAction={onAction}>
    <div className="md-action">
      {slots.crumbs ? createPortal(crumbs, slots.crumbs) : null}
      {searchBox && slots.search ? createPortal(searchBox, slots.search) : null}
      {(current !== "form" && !customizing) || !slots.crumbs ? (
        <div className="md-control-panel">
          {slots.crumbs ? null : crumbs}
          {searchBox && !slots.search ? searchBox : null}
          {current !== "form" && !customizing && phone ? phoneToolbar : null}
          {current !== "form" && !customizing && !phone ? (
            <div className="md-control-actions">
              {makes ? (
                <Button variant="primary" icon={PlusIcon} onClick={() => (inList ? setAdding((n) => n + 1) : openNew())}>
                  {t("New")}
                </Button>
              ) : null}
              {current === "list" ? (
                <div className="md-exchange" role="group" aria-label={t("Import and export")}>
                  {imports ? (
                    <Button variant="quiet" icon={UploadIcon} onClick={() => setExchange("import")}>
                      {t("Import")}
                    </Button>
                  ) : null}
                  <Button variant="quiet" icon={DownloadIcon} onClick={() => setExchange("export")}>
                    {t("Export")}
                  </Button>
                </div>
              ) : null}
            </div>
          ) : null}
          {current !== "form" && !customizing && !phone ? (
            <div className="md-control-end">
              <div className="md-control-pager" ref={setPagerSlot} />
              {multi.length > 1 ? (
                <SegmentedControl
                  className="md-switcher"
                  label={t("Views")}
                  value={current}
                  options={multi.map((type) => ({ value: type, label: LABELS[type] ?? type, icon: ICONS[type], iconOnly: Boolean(ICONS[type]) }))}
                  onChange={showView}
                />
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
      {exchange === "export" ? (
        <ExportDialog
          model={model}
          title={action.name}
          fields={fields}
          initial={(views.list?.arch.children ?? []).filter((n) => n.tag === "field").map((n) => n.attrs.name as string)}
          domain={domain}
          context={context}
          onClose={() => setExchange(null)}
        />
      ) : exchange === "import" ? (
        <ImportDialog
          model={model}
          title={action.name}
          context={context}
          onClose={() => setExchange(null)}
          onDone={() => client.invalidateQueries({ queryKey: ["records", model] })}
        />
      ) : null}
      {settings ? (
        <FormView
          key={`settings-${applied}`}
          model={model}
          id={null}
          arch={views.form.arch}
          fields={fields}
          models={fieldsOf}
          context={context}
          onAction={onAction}
          onSaved={() => setApplied((n) => n + 1)}
        />
      ) : customizing && current !== "form" ? (
        <Suspense fallback={<ViewSkeleton kind="list" />}>
          <ScreenStudio
            model={model}
            type={current}
            types={types}
            viewIds={Object.fromEntries(Object.entries(views).map(([type, one]) => [type, one.id]))}
            models={fieldsOf}
            domain={actionDomain}
            context={context}
            scope={scope}
            onClose={() => setCustomizing(false)}
          />
        </Suspense>
      ) : customizing ? (
        <Suspense fallback={<ViewSkeleton kind="form" />}>
          <FormStudio model={model} viewId={views.form.id} recordId={recordId} models={fieldsOf} context={formContext} onClose={() => setCustomizing(false)} />
        </Suspense>
      ) : current === "form" ? (
        <FormView
          key={form.current.key}
          model={model}
          id={recordId}
          arch={views.form.arch}
          fields={fields}
          models={fieldsOf}
          context={formContext}
          access={access}
          onBack={back}
          onTitle={setTitle}
          pager={pager}
          recordActions={descriptions.data.models[model]?.record_actions}
          onCustomize={customizable ? () => setCustomizing(true) : undefined}
          link={recordId ? `/web/${actionRef(action)}/${recordId}` : undefined}
          onAction={onAction}
          reports={reports.data}
          onSaved={(id) => {
            client.invalidateQueries({ queryKey: ["records", model] });
            // records that change other models' views (custom fields): describe them again
            if (action.context?.invalidate_views) client.invalidateQueries({ queryKey: ["views"] });
            if (!id) back();
            else if (id !== recordId) {
              if (recordId === null) savedInto.current = id;
              onNavigate({ view: "form", id });
            }
          }}
        />
      ) : current === "dashboard" ? (
        <DashboardView model={model} arch={views.dashboard.arch} models={fieldsOf} domain={actionDomain} context={context} onDrill={openDrill} onOpen={open} onAction={onAction} />
      ) : !search ? (
        <ViewSkeleton kind={current} />
      ) : current === "kanban" ? (
        <KanbanView
          model={model}
          arch={views.kanban.arch}
          fields={fields}
          models={fieldsOf}
          domain={domain}
          context={context}
          access={access}
          groupBy={groupBy}
          viewId={views.kanban.id}
          onColumn={setStartsWith}
          recName={descriptions.data.models[model]?.rec_name}
          onOpen={open}
          onAction={onAction}
          onNew={openNew}
        />
      ) : current === "calendar" ? (
        <CalendarView
          model={model}
          arch={views.calendar.arch}
          fields={fields}
          models={fieldsOf}
          domain={domain}
          context={context}
          access={access}
          recName={descriptions.data.models[model]?.rec_name}
          onOpen={open}
          onNew={openNew}
          onStart={setStartsWith}
        />
      ) : current === "activity" ? (
        <ActivityView
          model={model}
          arch={views.activity.arch}
          fields={fields}
          models={fieldsOf}
          domain={domain}
          context={context}
          onOpen={open}
          pagerTarget={pagerSlot}
        />
      ) : current === "pivot" || current === "graph" ? (
        <Analysis
          model={model}
          arch={views[current].arch}
          fields={fields}
          domain={domain}
          context={context}
          groupBy={groupBy}
          title={action.name}
          onDrill={openDrill}
        />
      ) : (
        <ListView
          model={model}
          arch={views.list.arch}
          fields={fields}
          models={fieldsOf}
          domain={domain}
          context={context}
          access={access}
          groupBy={groupBy}
          viewId={views.list.id}
          batchActions={descriptions.data.models[model]?.batch_actions}
          recordActions={descriptions.data.models[model]?.record_actions}
          adding={adding}
          command={command}
          onAction={onAction}
          onOpen={open}
          pagerTarget={pagerSlot}
        />
      )}
    </div>
    </RecordServicesProvider>
  );
}
