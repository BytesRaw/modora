// SPDX-License-Identifier: Apache-2.0
/** *Customize* on every view but forms (ARCHITECTURE §6.6): the columns, the card, the dates,
 * groupings or tiles, and the search above it, each in its own draft. The screen itself shows
 * what they make. Beside a list, other views of its records are added. */

import { t } from "@modora/i18n";
import { type ArchNode, call, type Fields, ScreenMemoryContext } from "@modora/core";
import type { Scope } from "@modora/expr";
import { Button, CloseIcon, Field as Labelled, GripIcon, IconButton, PlusIcon, SegmentedControl, Select, Switch, TextInput, ViewSkeleton } from "@modora/ui";
import { useQueries } from "@tanstack/react-query";
import { type DragEvent, type KeyboardEvent, type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { CalendarView } from "../calendar";
import { type CustomFilter, CustomFilterDialog, filterDomain, filterLabel, labelled } from "../custom-filter";
import { DashboardView } from "../dashboard";
import { GraphView } from "../graph";
import { KanbanView } from "../kanban";
import { ListView } from "../list";
import { PivotView } from "../pivot";
import { SearchView } from "../search";
import { type EditorProps, HIDDEN_FIELDS, LoadStudio, StudioTop, type StudioDraft, StudioTrail, useDraft } from "./draft";
import { ButtonDialog, useChoices } from "./button";
import { everyPlaced, freshName, inPlace, type Item, keyOf, layoutOf, newNode, type Operation, type Placed, reorder } from "./layout";
import { NewFieldDialog } from "./new-field";
import { KIND_NAMES, PartSettings, type ScreenType } from "./settings";
import { isMeasure, NewTileDialog, TILE_NAMES, TileSettings, type TileType } from "./tiles";

export interface ScreenStudioProps {
  model: string;
  /** The view on the screen; for those the studio does not change, only the search is. */
  type: string;
  viewIds: Partial<Record<ScreenType, number | null>>;
  /** The types of views that the screen offers. */
  types?: string[];
  models: Record<string, Fields>;
  domain: unknown[];
  context: Record<string, unknown>;
  scope: Scope;
  onClose: () => void;
}

const WHAT: Record<ScreenType, string> = { list: t("list"), kanban: t("board"), search: t("search"), calendar: t("calendar"), pivot: t("pivot table"), graph: t("chart"), dashboard: t("dashboard") };
const PART: Record<ScreenType, string> = { list: t("Columns"), kanban: t("Card"), search: t("Search"), calendar: t("Calendar"), pivot: t("Pivot table"), graph: t("Chart"), dashboard: t("Dashboard") };
/** The views that can be added beside a list, in words. */
const MORE: [ScreenType, string][] = [["kanban", t("A board")], ["calendar", t("A calendar")], ["pivot", t("A pivot table")], ["graph", t("A chart")]];
const NO_ACCESS = { create: false, write: false, unlink: false };
const NOT_SHOWN = new Set(["json", "html", "binary"]);
const nothing = () => {};

interface Section {
  title: string;
  tags: string[];
  /** Of the fields of a pivot or chart: those with this role. */
  role?: string;
}

const SECTIONS: Record<ScreenType, Section[]> = {
  list: [{ title: t("Columns"), tags: ["field"] }, { title: t("Buttons of each row"), tags: ["button"] }],
  kanban: [{ title: t("On the card"), tags: ["field"] }],
  search: [
    { title: t("Searched as you type"), tags: ["field"] },
    { title: t("Filters"), tags: ["filter", "separator"] },
    { title: t("Groupings"), tags: ["group_by"] },
  ],
  calendar: [{ title: t("On each entry"), tags: ["field"] }],
  pivot: [
    { title: t("Rows"), tags: ["field"], role: "row" },
    { title: t("Columns"), tags: ["field"], role: "column" },
    { title: t("Numbers"), tags: ["field"], role: "measure" },
  ],
  graph: [
    { title: t("Grouped by"), tags: ["field"], role: "group" },
    { title: t("Numbers"), tags: ["field"], role: "measure" },
  ],
  dashboard: [
    { title: t("Numbers"), tags: ["kpi"] },
    { title: t("Charts and lists"), tags: ["tile"] },
  ],
};
/** The role of a field that names none. */
const USUAL_ROLE: Partial<Record<ScreenType, string>> = { pivot: "row", graph: "group" };
/** Views whose fields are chosen from a list of those not shown. */
const SHOWS_FIELDS = new Set<ScreenType>(["list", "kanban", "calendar"]);

export default function ScreenStudio(props: ScreenStudioProps) {
  const own = props.type !== "search" && props.type in WHAT ? (props.type as ScreenType) : null;
  const [editing, setEditing] = useState<ScreenType>(own ?? "search");
  const choices = [...new Set([...(own ? [own] : []), editing, "search" as const])];
  return (
    <LoadStudio key={editing} model={props.model} type={editing} viewId={props.viewIds[editing] ?? null} onClose={props.onClose}>
      {(editor) => (
        <Editor
          {...props}
          {...editor}
          editing={editing}
          choices={own && own !== "dashboard" ? choices.map((value) => ({ value, label: PART[value] })) : null}
          onEdit={setEditing}
        />
      )}
    </LoadStudio>
  );
}

interface EditingProps {
  editing: ScreenType;
  choices: { value: ScreenType; label: string }[] | null;
  onEdit: (type: ScreenType) => void;
}

function Editor({ model, viewIds, types, models, domain, context, scope, onClose, loaded, onLoaded, editing, choices, onEdit }: ScreenStudioProps & EditorProps & EditingProps) {
  const what = WHAT[editing];
  const studio = useDraft({ model, type: editing, viewId: viewIds[editing] ?? null, what, loaded, onLoaded, onClose });
  const [started, setStarted] = useState(0);
  // a view the screen does not offer yet was asked for: it is offered from now on
  const isNew = types !== undefined && editing !== "search" && !types.includes(editing);
  const asked = useRef(false);
  useEffect(() => {
    if (!isNew || asked.current) return;
    asked.current = true;
    if (!studio.setOf({ tag: editing }).offered) void studio.act([{ op: "change", item: { tag: editing }, set: { offered: true } }], t("The {what} is offered", { what }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const [tile, setTile] = useState<string | null>(null);
  const holder = tile ? studio.draft.arch.children.find((one) => one.tag === "tile" && one.attrs.name === tile) : undefined;
  const inner = holder?.children[0];
  const tileFields = useFieldsOf(editing === "dashboard" ? studio.draft.arch.children.map((one) => (one.attrs.model as string | undefined) ?? model) : [], { ...models, [model]: loaded.fields });
  if (holder && inner) {
    const about = (holder.attrs.model as string | undefined) ?? model;
    return (
      <div className="md-studio">
        <StudioTop title={t("Customize this dashboard")} what="dashboard" studio={studio} onOriginal={() => setTile(null)} />
        <StudioTrail>
          <button type="button" className="md-link" onClick={() => setTile(null)}>{t("The dashboard")}</button>
          <span><strong>{holder.attrs.string as string}: {TILE_NAMES[inner.tag as TileType]}</strong></span>
        </StudioTrail>
        {tileFields[about] ? (
          <ScreenParts
            key={tile}
            studio={studio}
            arch={inner}
            place={`tile:${tile}/${inner.tag}`}
            editing={inner.tag as ScreenType}
            model={about}
            fields={tileFields[about]}
            custom={false}
            relations={loaded.relations}
            models={tileFields}
            domain={Array.isArray(holder.attrs.domain) ? holder.attrs.domain : NONE}
            context={context}
            scope={scope}
            viewId={-1}
            onFields={nothing}
          />
        ) : (
          <ViewSkeleton kind="list" />
        )}
      </div>
    );
  }
  return (
    <div className="md-studio">
      <StudioTop title={t("Customize this {what}", { what: choices ? WHAT[choices[0].value] : what })} what={what} studio={studio} onOriginal={() => setStarted(started + 1)}>
        {choices ? (
          <SegmentedControl size="sm" label={t("What to customize")} value={editing} options={choices} onChange={(next) => void studio.mayLeave().then((yes) => yes && onEdit(next))} />
        ) : null}
      </StudioTop>
      <ScreenParts
        key={started}
        studio={studio}
        arch={studio.draft.arch}
        editing={editing}
        model={model}
        fields={loaded.fields}
        custom={loaded.custom}
        relations={loaded.relations}
        models={tileFields}
        domain={domain}
        context={context}
        scope={scope}
        viewId={-1}
        onFields={(fields) => onLoaded({ ...loaded, fields })}
        offers={types !== undefined && MORE.some(([type]) => type === editing) && (isNew || "offered" in studio.setOf({ tag: editing }))}
        more={types && (editing === "list" || editing === "kanban") ? MORE.filter(([type]) => !types.includes(type) && type !== editing) : undefined}
        onMore={(type) => void studio.mayLeave().then((yes) => yes && onEdit(type))}
        onTile={setTile}
      />
    </div>
  );
}

const NONE: unknown[] = [];

/** `known` with the fields of the other `models`, as they arrive. */
function useFieldsOf(models: string[], known: Record<string, Fields>): Record<string, Fields> {
  const missing = [...new Set(models)].filter((model) => !known[model]);
  const found = useQueries({
    queries: missing.map((model) => ({ queryKey: ["studio", "fields", model], queryFn: () => call<Fields>(model, "fields_get", {}), staleTime: 60_000 })),
  });
  return { ...known, ...Object.fromEntries(missing.flatMap((model, i) => (found[i]?.data ? [[model, found[i].data]] : []))) };
}

export interface ScreenPartsProps {
  studio: StudioDraft;
  /** The view that is changed. */
  arch: ArchNode;
  /** Where it is, when a field holds it: a view of its lines. */
  place?: string;
  editing: ScreenType;
  model: string;
  fields: Fields;
  custom: boolean;
  relations: [string, string][];
  models: Record<string, Fields>;
  /** The records shown as an example. */
  domain: unknown[];
  context: Record<string, unknown>;
  scope: Scope;
  viewId: number | null;
  /** The model has a new field. */
  onFields: (fields: Fields) => void;
  /** Whether it says here that the view is offered beside the lists of its records. */
  offers?: boolean;
  /** Views the records do not have yet, to be added. */
  more?: [ScreenType, string][];
  onMore?: (type: ScreenType) => void;
  /** Goes to the view in a tile of a dashboard. */
  onTile?: (name: string) => void;
}

/** The view as it would be, and its parts in their order. */
export function ScreenParts({ studio, arch, place, editing, model, fields, custom, relations, models, domain, context, scope, viewId, onFields, offers, more, onMore, onTile }: ScreenPartsProps) {
  const { draft, act } = studio;
  const [chosen, setChosen] = useState<string | null>(null);
  const [dragged, setDragged] = useState<Placed | null>(null);
  const [over, setOver] = useState<{ key: string; position: "before" | "after" } | null>(null);
  const [making, setMaking] = useState<"field" | "button" | "kpi" | "tile" | null>(null);
  const [filtering, setFiltering] = useState<Placed | "new" | null>(null);
  const [text, setText] = useState("");
  const panel = useRef<HTMLElement>(null);
  const choices = useChoices(model, editing === "dashboard");

  const root = useMemo(() => layoutOf(arch, place), [arch, place]);
  const parts = useMemo(() => everyPlaced(root).slice(1), [root]);
  const selected = parts.find((one) => one.item && keyOf(one.item) === chosen) ?? null;
  const all = useMemo(() => ({ ...models, [model]: fields }), [models, model, fields]);

  const labelOf = (item: Item | null, node?: ArchNode): string => {
    const own = node?.attrs.string;
    if (typeof own === "string" && own) return own;
    const name = item?.tag === "group_by" ? (node?.attrs.field as string) : item?.tag === "field" ? item.name : undefined;
    return (name && (fields[name]?.string ?? name)) || (KIND_NAMES[item?.tag ?? node?.tag ?? ""] ?? item?.name ?? "");
  };
  const isIn = (section: Section, node: ArchNode) => section.tags.includes(node.tag) && (!section.role || (node.attrs.role ?? USUAL_ROLE[editing]) === section.role);
  const of = (section: Section) => parts.filter((one) => isIn(section, one.node));
  const sectionOf = (placed: Placed) => SECTIONS[editing].find((one) => isIn(one, placed.node)) as Section;

  // ------------------------------------------------------------ changes
  const addition = (node: ArchNode): Operation[] => {
    const same = parts.filter((one) => one.node.tag === node.tag && one.item);
    const last = same[same.length - 1];
    const at = last?.item ? { target: last.item, position: "after" as const } : { target: inPlace({ tag: editing }, place), position: "inside" as const };
    return [{ op: "add", node, ...at }];
  };
  const add = (node: ArchNode, label: string) => void act(addition(node), t("{label} added", { label }));
  const focusOn = (item: Item) => requestAnimationFrame(() => panel.current?.querySelector<HTMLElement>(`[data-part="${CSS.escape(keyOf(item))}"]`)?.focus());
  const step = (placed: Placed, delta: -1 | 1, focus = true) =>
    act(reorder(of(sectionOf(placed)), placed, delta), delta < 0 ? t("{part} moved up", { part: labelOf(placed.item, placed.node) }) : t("{part} moved down", { part: labelOf(placed.item, placed.node) })).then((ok) => {
      if (ok && focus && placed.item) focusOn(placed.item);
    });
  const remove = ({ item, node }: Placed) => {
    if (item) void act([{ op: "remove", item }], t("{part} removed", { part: labelOf(item, node) })).then((ok) => ok && setChosen(null));
  };
  const change = (item: Item, set: Record<string, unknown>, label: string) => void act([{ op: "change", item, set }], t("{label} changed", { label }));

  const row = (placed: Placed, i: number) => {
    const { item, node } = placed;
    const label = labelOf(item, node);
    if (!item) {
      return node.tag === "separator" ? <li key={i} className="md-studio-row"><hr /></li> : <li key={i} className="md-studio-row md-subtle">{label}</li>;
    }
    const key = keyOf(item);
    const positionOn = (event: DragEvent<HTMLElement>) => {
      if (!dragged || dragged === placed || sectionOf(dragged) !== sectionOf(placed)) return null;
      const box = event.currentTarget.getBoundingClientRect();
      return event.clientY < box.top + box.height / 2 ? ("before" as const) : ("after" as const);
    };
    return (
      <li
        key={key}
        className="md-studio-row"
        draggable
        data-drop={over?.key === key ? over.position : undefined}
        data-dragged={dragged === placed || undefined}
        onDragStart={(event) => {
          event.dataTransfer.effectAllowed = "move";
          event.dataTransfer.setData("text/plain", ""); // some browsers start no drag without data
          setDragged(placed);
        }}
        onDragEnd={() => {
          setDragged(null);
          setOver(null);
        }}
        onDragOver={(event) => {
          const position = positionOn(event);
          if (!position) return;
          event.preventDefault();
          if (over?.key !== key || over.position !== position) setOver({ key, position });
        }}
        onDrop={(event) => {
          const position = positionOn(event);
          if (!position || !dragged?.item) return;
          event.preventDefault();
          void act([{ op: "move", item: dragged.item, target: item, position }], t("{part} moved", { part: labelOf(dragged.item, dragged.node) }));
          setDragged(null);
          setOver(null);
        }}
      >
        <button
          type="button"
          className="md-studio-handle"
          data-part={key}
          aria-label={`${label}, ${(KIND_NAMES[item.tag] ?? item.tag).toLowerCase()}`}
          aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown Delete"
          onClick={() => setChosen(key)}
          onKeyDown={(event: KeyboardEvent) => {
            if (event.altKey && (event.key === "ArrowUp" || event.key === "ArrowDown")) {
              event.preventDefault();
              void step(placed, event.key === "ArrowUp" ? -1 : 1);
            } else if (event.key === "Delete" || event.key === "Backspace") {
              event.preventDefault();
              remove(placed);
            }
          }}
        >
          <GripIcon size={14} />
          <span>{label}</span>
          {node.attrs.optional === "hide" ? <span className="md-studio-mark">{t("Offered")}</span> : null}
        </button>
        <IconButton icon={CloseIcon} label={t("Remove {label}", { label })} onClick={() => remove(placed)} />
      </li>
    );
  };

  // ------------------------------------------------------------ what can be added
  const placed = useMemo(() => new Set(parts.map((one) => `${one.node.tag}:${one.node.attrs.field ?? one.node.attrs.name}`)), [parts]);
  const available = useMemo(
    () => labelled(fields, (name, field) => !HIDDEN_FIELDS.has(name) && !placed.has(`field:${name}`) && !NOT_SHOWN.has(field.type) && (editing !== "search" || field.searchable !== false)),
    [fields, placed, editing],
  );
  const groupable = useMemo(() => labelled(fields, (name, field) => field.groupable && name !== "id" && !placed.has(`group_by:${name}`)), [fields, placed]);
  const typed = text.trim().toLowerCase();
  const matching = available.filter((one) => one.label.toLowerCase().includes(typed));
  const removed = draft.operations.flatMap((one) => (one.op === "remove" && one.item.in === place ? [one] : []));
  const ofRole = (role: string) => labelled(fields, (name, field) => name !== "id" && !placed.has(`field:${name}`) && (role === "measure" ? isMeasure(name, field) : field.groupable));
  const adding = ({ tags: [tag], role, title }: Section): ReactNode =>
    role ? (
      <Select
        aria-label={t("Add to {title}", { title: title.toLowerCase() })}
        value={null}
        placeholder={role === "measure" ? t("Add a number…") : t("Add a grouping…")}
        options={ofRole(role)}
        onChange={(name) => name && add(newNode("field", { name, role }), fields[name]?.string ?? name)}
      />
    ) : tag === "kpi" || tag === "tile" ? (
      <button type="button" className="md-studio-chip" onClick={() => setMaking(tag)}>
        <PlusIcon size={14} /> {tag === "kpi" ? t("New number…") : t("New chart or list…")}
      </button>
    ) : tag === "filter" ? (
      <button type="button" className="md-studio-chip" onClick={() => setFiltering("new")}>
        <PlusIcon size={14} /> {t("New filter…")}
      </button>
    ) : tag === "group_by" ? (
      <Select aria-label={t("Add a grouping")} value={null} placeholder={t("Add a grouping…")} options={groupable} onChange={(name) => name && add(newNode("group_by", { field: name }), fields[name]?.string ?? name)} />
    ) : tag === "button" ? (
      <button type="button" className="md-studio-chip" onClick={() => setMaking("button")}>
        <PlusIcon size={14} /> {t("New button…")}
      </button>
    ) : editing === "search" ? (
      <Select aria-label={t("Add a searched field")} value={null} placeholder={t("Add a field…")} options={available} onChange={(name) => name && add(newNode("field", { name }), fields[name]?.string ?? name)} />
    ) : null;

  // ------------------------------------------------------------ the screen
  const limited: ArchNode = { ...arch, attrs: { ...arch.attrs, limit: 10 } };
  const shown = { model, fields, models: all, domain, context, access: NO_ACCESS, groupBy: [], viewId, onOpen: nothing };
  const preview =
    editing === "list" ? (
      <div inert><ListView key={String(arch.attrs.default_order)} {...shown} arch={limited} /></div>
    ) : editing === "kanban" ? (
      <div inert><KanbanView {...shown} arch={limited} /></div>
    ) : editing === "calendar" ? (
      <div inert><CalendarView key={String(arch.attrs.date_start)} {...shown} arch={arch} onNew={nothing} /></div>
    ) : editing === "pivot" ? (
      <div inert><PivotView key={JSON.stringify(arch)} {...shown} arch={arch} title={t("Preview")} onDrill={nothing} /></div>
    ) : editing === "graph" ? (
      <div inert><GraphView key={JSON.stringify(arch)} {...shown} arch={arch} title={t("Preview")} onDrill={nothing} /></div>
    ) : editing === "dashboard" ? (
      <div inert><DashboardView {...shown} arch={arch} onDrill={nothing} onAction={nothing} /></div>
    ) : (
      <>
        <SearchView key={JSON.stringify(arch)} arch={arch} fields={fields} scope={scope} onChange={nothing} />
        <p className="md-field-hint">{t("Open it to try the filters and groupings. Nothing is searched here.")}</p>
      </>
    );

  const inLines = place !== undefined && !place.startsWith("tile:");
  const item: Item = inPlace({ tag: editing }, place);
  /** What a number, chart or list of a dashboard is about. */
  const tileOf = ({ node }: Placed) => {
    if (!selected?.item || (node.tag !== "kpi" && node.tag !== "tile")) return null;
    const about = (node.attrs.model as string | undefined) ?? model;
    const chosenItem = selected.item;
    return (
      <TileSettings
        node={node}
        set={studio.setOf(chosenItem)}
        about={choices.data?.models.find(([name]) => name === about)?.[1] ?? about}
        fields={all[about] ?? {}}
        onChange={(set) => change(chosenItem, set, labelOf(chosenItem, node))}
        onInside={() => onTile?.(chosenItem.name as string)}
      />
    );
  };
  const settings = arch.attrs;
  return (
    <div className="md-contents" onKeyDown={(event) => event.key === "Escape" && !event.defaultPrevented && setChosen(null)}>
      <div className="md-studio-body">
        <div className="md-studio-canvas" role="region" aria-label={t("Preview")}>
          {/* it neither reads nor changes what the screen remembers */}
          <ScreenMemoryContext.Provider value={null}>{preview}</ScreenMemoryContext.Provider>
        </div>
        <aside ref={panel} className="md-studio-panel md-glass" aria-label={t("Parts and settings")}>
          {selected?.item ? (
            <>
              <div className="md-studio-panel-top">
                <Button size="sm" onClick={() => setChosen(null)}>{t("Back")}</Button>
              </div>
              <PartSettings
                key={chosen}
                view={editing}
                placed={selected}
                item={selected.item}
                model={model}
                fields={fields}
                models={all}
                set={studio.setOf(selected.item)}
                written={draft.expressions[keyOf(selected.item)] ?? {}}
                changed={studio.isChanged(selected.item)}
                lines={tileOf(selected)}
                label={labelOf(selected.item, selected.node)}
                onChange={(set) => change(selected.item as Item, set, labelOf(selected.item, selected.node))}
                onRules={selected.node.tag === "filter" ? () => setFiltering(selected) : undefined}
                onRestore={() => void act([{ op: "restore", item: selected.item as Item }], t("{part} is as its module has it", { part: labelOf(selected.item, selected.node) }))}
                onRemove={() => remove(selected)}
                onStep={(delta) => void step(selected, delta, false)}
                canStep={(delta) => reorder(of(sectionOf(selected)), selected, delta) !== null}
              />
            </>
          ) : (
            <>
              {SECTIONS[editing].map((section, i) => (
                <section key={section.title} aria-label={section.title}>
                  {i ? <h3>{section.title}</h3> : <h2>{section.title}</h2>}
                  <ul className="md-studio-rows" aria-label={section.title}>{of(section).map(row)}</ul>
                  {of(section).length ? null : <p className="md-field-hint">{section.role === "measure" ? t("None: it counts the records.") : t("Nothing yet.")}</p>}
                  {adding(section)}
                </section>
              ))}
              {editing === "calendar" ? <CalendarInput fields={fields} attrs={settings} onChange={(set) => change(item, set, t("The calendar"))} /> : null}
              {editing === "graph" ? <GraphInput attrs={settings} onChange={(set) => change(item, set, t("The chart"))} /> : null}
              {offers ? (
                <Switch label={t("Offered beside the list")} checked={Boolean(studio.setOf(item).offered)} onChange={(on) => change(item, { offered: on || null }, t("The offer"))} />
              ) : null}
              {more?.length ? (
                <section aria-label={t("Other views")}>
                  <h3>{t("Other views of these records")}</h3>
                  <div className="md-studio-new">
                    {more.map(([type, label]) => (
                      <button key={type} type="button" className="md-studio-chip" onClick={() => onMore?.(type)}>
                        <PlusIcon size={14} /> {label}…
                      </button>
                    ))}
                  </div>
                </section>
              ) : null}
              {SHOWS_FIELDS.has(editing) ? (
                <>
                  {editing === "calendar" ? null : <h3>{editing === "list" ? t("This list") : place ? t("These cards") : t("This board")}</h3>}
                  {editing === "calendar" ? null : inLines ? <LinesInput list={editing === "list"} attrs={settings} onChange={(set) => change(item, set, t("The lines"))} /> : <OrderInput fields={fields} value={String(settings.default_order ?? "")} onChange={(order) => change(item, { default_order: order }, t("The order"))} />}
                  {editing === "kanban" && !place ? (
                    <Labelled label={t("Columns by")}>
                      <Select value={(settings.default_group_by as string) || null} placeholder={t("As usual")} options={labelled(fields, (name, field) => field.groupable && name !== "id")} onChange={(name) => change(item, { default_group_by: name }, t("The columns"))} />
                    </Labelled>
                  ) : null}
                  <h3>Fields not shown</h3>
                  <div className="md-studio-new">
                    <button type="button" className="md-studio-chip" disabled={!custom} title={custom ? undefined : t("These records take no new fields")} onClick={() => setMaking("field")}>
                      <PlusIcon size={14} /> {t("New field…")}
                    </button>
                  </div>
                  {available.length > 8 ? <TextInput aria-label={t("Find a field")} placeholder={t("Find a field")} block value={text} onChange={(event) => setText(event.target.value)} /> : null}
                  <ul className="md-studio-fields" aria-label="Fields not shown">
                    {matching.map((one) => (
                      <li key={one.value}>
                        <button type="button" className="md-studio-chip" onClick={() => add(newNode("field", { name: one.value }), one.label)}>
                          <PlusIcon size={14} /> {one.label}
                        </button>
                      </li>
                    ))}
                  </ul>
                </>
              ) : null}
              {removed.length ? (
                <>
                  <h3>{t("Removed")}</h3>
                  <ul className="md-studio-fields" aria-label={t("Removed")}>
                    {removed.map((one) => (
                      <li key={keyOf(one.item)}>
                        <span>{labelOf(one.item)}{one.item.tag === "field" ? "" : ` ${one.item.name ?? ""}`}</span>
                        <Button size="sm" variant="quiet" onClick={() => void act([{ op: "restore", item: one.item }], t("{part} is back", { part: labelOf(one.item) }))}>{t("Bring back")}</Button>
                      </li>
                    ))}
                  </ul>
                </>
              ) : null}
            </>
          )}
        </aside>
      </div>
      {making === "button" ? (
        <ButtonDialog
          model={model}
          fields={fields}
          models={all}
          onClose={() => setMaking(null)}
          onApply={(made) => {
            setMaking(null);
            // names of buttons that were removed are taken as well
            const names = draft.operations.flatMap((one) => (one.op === "add" ? [String(one.node.attrs.name ?? "")] : []));
            const name = freshName("button", [...names, ...parts.map((one) => String(one.node.attrs.name ?? ""))]);
            void act(addition(newNode("button", { name, ...made })), t("{string} added", { string: made.string ?? "" })).then((ok) => ok && setChosen(keyOf(inPlace({ tag: "button", name }, place))));
          }}
        />
      ) : null}
      {making === "kpi" || making === "tile" ? (
        <NewTileDialog
          model={model}
          kind={making}
          name={freshName(making, [...draft.operations.flatMap((one) => (one.op === "add" ? [String(one.node.attrs.name ?? "")] : [])), ...parts.map((one) => String(one.node.attrs.name ?? ""))])}
          onClose={() => setMaking(null)}
          onAdd={(node) => {
            setMaking(null);
            void act(addition(node), t("{string} added", { string: node.attrs.string })).then((ok) => ok && setChosen(keyOf({ tag: node.tag, name: node.attrs.name as string })));
          }}
        />
      ) : null}
      {making === "field" ? (
        <NewFieldDialog
          model={model}
          relations={relations}
          onClose={() => setMaking(null)}
          onMade={(name, next) => {
            setMaking(null);
            onFields(next);
            add(newNode("field", { name }), next[name]?.string ?? name);
          }}
        />
      ) : null}
      {filtering ? (
        <CustomFilterDialog
          fields={fields}
          title={filtering === "new" ? t("New filter") : t("What the filter finds")}
          filter={filtering === "new" ? undefined : (studio.setOf(filtering.item as Item).rules as CustomFilter | undefined)}
          onClose={() => setFiltering(null)}
          onApply={(rules) => {
            const found = { domain: filterDomain(rules, fields), rules };
            if (filtering === "new") add(newNode("filter", { string: filterLabel(rules, fields), ...found }), "The filter");
            else change(filtering.item as Item, found, t("The filter"));
            setFiltering(null);
          }}
        />
      ) : null}
    </div>
  );
}

const CHARTS = [{ value: "bar", label: t("Bars") }, { value: "line", label: t("Lines") }, { value: "pie", label: t("Pie") }];

function GraphInput({ attrs, onChange }: { attrs: Record<string, unknown>; onChange: (set: Record<string, unknown>) => void }) {
  return (
    <div className="md-studio-order">
      <h3>{t("This chart")}</h3>
      <SegmentedControl size="sm" label={t("Drawn as")} value={(attrs.type as string) ?? "bar"} options={CHARTS} onChange={(type) => onChange({ type })} />
      <Switch label={t("Stacked")} checked={attrs.stacked !== false} onChange={(stacked) => onChange({ stacked })} />
      <Switch label={t("Each adds to the one before")} checked={attrs.cumulative === true} onChange={(cumulative) => onChange({ cumulative })} />
    </div>
  );
}

/** When the entries of a calendar are, and their colours. */
function CalendarInput({ fields, attrs, onChange }: { fields: Fields; attrs: Record<string, unknown>; onChange: (set: Record<string, unknown>) => void }) {
  const text = (name: string) => (attrs[name] as string | undefined) || null;
  const start = text("date_start");
  const type = start ? fields[start]?.type : undefined;
  const pick = (types: string[]) => labelled(fields, (name, field) => field.store && types.includes(field.type) && name !== "id");
  const stops = type ? pick([type]).filter((one) => one.value !== start) : [];
  return (
    <div className="md-studio-order">
      <h3>{t("This calendar")}</h3>
      <Labelled label={t("Starts at")}>
        <Select
          value={start}
          options={pick(["date", "datetime"])}
          // the end is a day like the start, or a time like it
          onChange={(name) => name && onChange(fields[name].type === type ? { date_start: name } : { date_start: name, date_stop: "", all_day: "" })}
        />
      </Labelled>
      <Labelled label={t("Ends at")}>
        <Select value={text("date_stop")} placeholder={t("Nothing: it is one moment")} options={stops} onChange={(name) => onChange({ date_stop: name ?? "" })} />
      </Labelled>
      {type === "datetime" ? (
        <Labelled label={t("All day when")}>
          <Select value={text("all_day")} placeholder={t("Never")} options={pick(["boolean"])} onChange={(name) => onChange({ all_day: name ?? "" })} />
        </Labelled>
      ) : null}
      <Labelled label={t("Coloured by")}>
        <Select value={text("color")} placeholder={t("Nothing")} options={pick(["selection", "many2one"])} onChange={(name) => onChange({ color: name ?? "" })} />
      </Labelled>
    </div>
  );
}

/** What may be done with the lines of a field where they are shown. */
function LinesInput({ list, attrs, onChange }: { list: boolean; attrs: Record<string, unknown>; onChange: (set: Record<string, unknown>) => void }) {
  return (
    <div className="md-studio-order">
      {list ? <Switch label={t("Changed in the list itself")} checked={Boolean(attrs.editable)} onChange={(on) => onChange({ editable: on ? "bottom" : null })} /> : null}
      <Switch label={t("Lines can be added")} checked={attrs.create !== false} onChange={(on) => onChange({ create: on ? null : false })} />
      <Switch label={t("Lines can be deleted")} checked={attrs.delete !== false} onChange={(on) => onChange({ delete: on ? null : false })} />
    </div>
  );
}

/** The order records come in before somebody sorts them. */
function OrderInput({ fields, value, onChange }: { fields: Fields; value: string; onChange: (order: string | null) => void }) {
  const [first = "", ...more] = value.split(",").map((one) => one.trim());
  const [name = "", direction = "asc"] = first.split(/\s+/);
  const down = direction.toLowerCase() === "desc";
  const options = labelled(fields, (one, field) => field.sortable && one !== "id");
  return (
    <div className="md-studio-order">
      <Labelled label={t("Sorted by")} hint={more.length ? t("Then by {more}", { more: more.join(", ") }) : undefined}>
        <Select value={options.some((one) => one.value === name) ? name : null} placeholder={t("As usual")} options={options} onChange={(next) => onChange(next && `${next}${down ? " desc" : ""}`)} />
      </Labelled>
      {name ? (
        <SegmentedControl size="sm" label={t("Direction")} value={down ? "desc" : "asc"} options={[{ value: "asc", label: t("Lowest first") }, { value: "desc", label: t("Highest first") }]} onChange={(next) => onChange([`${name}${next === "desc" ? " desc" : ""}`, ...more].join(", "))} />
      ) : null}
    </div>
  );
}
