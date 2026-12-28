// SPDX-License-Identifier: Apache-2.0
/** *Customize* on a list or a board (ARCHITECTURE §6.6): the columns or the card, and the
 * search above it, each in its own draft. The screen itself shows what they make. */

import type { ArchNode, Fields } from "@modora/core";
import type { Scope } from "@modora/expr";
import { Button, CloseIcon, Field as Labelled, GripIcon, IconButton, PlusIcon, SegmentedControl, Select, TextInput } from "@modora/ui";
import { type DragEvent, type KeyboardEvent, type ReactNode, useMemo, useRef, useState } from "react";
import { type CustomFilter, CustomFilterDialog, filterDomain, filterLabel, labelled } from "../custom-filter";
import { KanbanView } from "../kanban";
import { ListView } from "../list";
import { SearchView } from "../search";
import { type EditorProps, HIDDEN_FIELDS, LoadStudio, StudioTop, useDraft } from "./draft";
import { ButtonDialog } from "./button";
import { everyPlaced, freshName, type Item, keyOf, layoutOf, newNode, type Operation, type Placed, reorder } from "./layout";
import { NewFieldDialog } from "./new-field";
import { KIND_NAMES, PartSettings } from "./settings";

export type ScreenType = "list" | "kanban" | "search";

export interface ScreenStudioProps {
  model: string;
  /** The view on the screen; for those the studio does not change, only the search is. */
  type: string;
  viewIds: Record<ScreenType, number | null>;
  models: Record<string, Fields>;
  domain: unknown[];
  context: Record<string, unknown>;
  scope: Scope;
  onClose: () => void;
}

const WHAT: Record<ScreenType, string> = { list: "list", kanban: "board", search: "search" };
const NO_ACCESS = { create: false, write: false, unlink: false };
const NOT_SHOWN = new Set(["json", "html", "binary"]);
const nothing = () => {};

interface Section {
  title: string;
  tags: string[];
}

const SECTIONS: Record<ScreenType, Section[]> = {
  list: [{ title: "Columns", tags: ["field"] }, { title: "Buttons of each row", tags: ["button"] }],
  kanban: [{ title: "On the card", tags: ["field"] }],
  search: [
    { title: "Searched as you type", tags: ["field"] },
    { title: "Filters", tags: ["filter", "separator"] },
    { title: "Groupings", tags: ["group_by"] },
  ],
};

export default function ScreenStudio(props: ScreenStudioProps) {
  const own = props.type === "list" || props.type === "kanban" ? props.type : null;
  const [editing, setEditing] = useState<ScreenType>(own ?? "search");
  return (
    <LoadStudio key={editing} model={props.model} type={editing} viewId={props.viewIds[editing] ?? null} onClose={props.onClose}>
      {(editor) => (
        <Editor
          {...props}
          {...editor}
          editing={editing}
          choices={own ? [{ value: own, label: own === "list" ? "Columns" : "Card" }, { value: "search", label: "Search" }] : null}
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

function Editor({ model, viewIds, models, domain, context, scope, onClose, loaded, onLoaded, editing, choices, onEdit }: ScreenStudioProps & EditorProps & EditingProps) {
  const what = WHAT[editing];
  const studio = useDraft({ model, type: editing, viewId: viewIds[editing] ?? null, what, loaded, onLoaded, onClose });
  const { draft, act } = studio;
  const { fields } = loaded;
  const [chosen, setChosen] = useState<string | null>(null);
  const [dragged, setDragged] = useState<Placed | null>(null);
  const [over, setOver] = useState<{ key: string; position: "before" | "after" } | null>(null);
  const [making, setMaking] = useState<"field" | "button" | null>(null);
  const [filtering, setFiltering] = useState<Placed | "new" | null>(null);
  const [text, setText] = useState("");
  const panel = useRef<HTMLElement>(null);

  const root = useMemo(() => layoutOf(draft.arch), [draft.arch]);
  const parts = useMemo(() => everyPlaced(root).slice(1), [root]);
  const selected = parts.find((one) => one.item && keyOf(one.item) === chosen) ?? null;
  const all = useMemo(() => ({ ...models, [model]: fields }), [models, model, fields]);

  const labelOf = (item: Item | null, node?: ArchNode): string => {
    const own = node?.attrs.string;
    if (typeof own === "string" && own) return own;
    const name = item?.tag === "group_by" ? (node?.attrs.field as string) : item?.tag === "field" ? item.name : undefined;
    return (name && (fields[name]?.string ?? name)) || (KIND_NAMES[item?.tag ?? node?.tag ?? ""] ?? item?.name ?? "");
  };
  const of = (section: Section) => parts.filter((one) => section.tags.includes(one.node.tag));
  const sectionOf = (placed: Placed) => SECTIONS[editing].find((one) => one.tags.includes(placed.node.tag)) as Section;

  // ------------------------------------------------------------ changes
  const addition = (node: ArchNode): Operation[] => {
    const same = parts.filter((one) => one.node.tag === node.tag && one.item);
    const last = same[same.length - 1];
    const at = last?.item ? { target: last.item, position: "after" as const } : { target: { tag: editing }, position: "inside" as const };
    return [{ op: "add", node, ...at }];
  };
  const add = (node: ArchNode, label: string) => void act(addition(node), `${label} added`);
  const focusOn = (item: Item) => requestAnimationFrame(() => panel.current?.querySelector<HTMLElement>(`[data-part="${CSS.escape(keyOf(item))}"]`)?.focus());
  const step = (placed: Placed, delta: -1 | 1, focus = true) =>
    act(reorder(of(sectionOf(placed)), placed, delta), `${labelOf(placed.item, placed.node)} moved ${delta < 0 ? "up" : "down"}`).then((ok) => {
      if (ok && focus && placed.item) focusOn(placed.item);
    });
  const remove = ({ item, node }: Placed) => {
    if (item) void act([{ op: "remove", item }], `${labelOf(item, node)} removed`).then((ok) => ok && setChosen(null));
  };
  const change = (item: Item, set: Record<string, unknown>, label: string) => void act([{ op: "change", item, set }], `${label} changed`);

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
          void act([{ op: "move", item: dragged.item, target: item, position }], `${labelOf(dragged.item, dragged.node)} moved`);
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
          {node.attrs.optional === "hide" ? <span className="md-studio-mark">Offered</span> : null}
        </button>
        <IconButton icon={CloseIcon} label={`Remove ${label}`} onClick={() => remove(placed)} />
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
  const removed = draft.operations.flatMap((one) => (one.op === "remove" ? [one] : []));
  const adding = (tag: string): ReactNode =>
    tag === "filter" ? (
      <button type="button" className="md-studio-chip" onClick={() => setFiltering("new")}>
        <PlusIcon size={14} /> New filter…
      </button>
    ) : tag === "group_by" ? (
      <Select aria-label="Add a grouping" value={null} placeholder="Add a grouping…" options={groupable} onChange={(name) => name && add(newNode("group_by", { field: name }), fields[name]?.string ?? name)} />
    ) : tag === "button" ? (
      <button type="button" className="md-studio-chip" onClick={() => setMaking("button")}>
        <PlusIcon size={14} /> New button…
      </button>
    ) : editing === "search" ? (
      <Select aria-label="Add a searched field" value={null} placeholder="Add a field…" options={available} onChange={(name) => name && add(newNode("field", { name }), fields[name]?.string ?? name)} />
    ) : null;

  // ------------------------------------------------------------ the screen
  const limited: ArchNode = { ...draft.arch, attrs: { ...draft.arch.attrs, limit: 10 } };
  const shown = { model, fields, models: all, domain, context, access: NO_ACCESS, groupBy: [], viewId: -1, onOpen: nothing };
  const preview =
    editing === "list" ? (
      <div inert><ListView key={String(draft.arch.attrs.default_order)} {...shown} arch={limited} /></div>
    ) : editing === "kanban" ? (
      <div inert><KanbanView {...shown} arch={limited} /></div>
    ) : (
      <>
        <SearchView key={JSON.stringify(draft.arch)} arch={draft.arch} fields={fields} scope={scope} onChange={nothing} />
        <p className="md-field-hint">Open it to try the filters and groupings. Nothing is searched here.</p>
      </>
    );

  const item: Item = { tag: editing };
  const settings = draft.arch.attrs;
  return (
    <div className="md-studio" onKeyDown={(event) => event.key === "Escape" && !event.defaultPrevented && setChosen(null)}>
      <StudioTop title={`Customize this ${choices ? WHAT[choices[0].value] : what}`} what={what} studio={studio} onOriginal={() => setChosen(null)}>
        {choices ? (
          <SegmentedControl size="sm" label="What to customize" value={editing} options={choices} onChange={(next) => void studio.mayLeave().then((yes) => yes && onEdit(next))} />
        ) : null}
      </StudioTop>
      <div className="md-studio-body">
        <div className="md-studio-canvas" role="region" aria-label="Preview">{preview}</div>
        <aside ref={panel} className="md-studio-panel md-glass" aria-label="Parts and settings">
          {selected?.item ? (
            <>
              <div className="md-studio-panel-top">
                <Button size="sm" onClick={() => setChosen(null)}>Back</Button>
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
                label={labelOf(selected.item, selected.node)}
                onChange={(set) => change(selected.item as Item, set, labelOf(selected.item, selected.node))}
                onRules={selected.node.tag === "filter" ? () => setFiltering(selected) : undefined}
                onRestore={() => void act([{ op: "restore", item: selected.item as Item }], `${labelOf(selected.item, selected.node)} is as its module has it`)}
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
                  {of(section).length ? null : <p className="md-field-hint">Nothing yet.</p>}
                  {adding(section.tags[0])}
                </section>
              ))}
              {editing !== "search" ? (
                <>
                  <h3>{editing === "list" ? "This list" : "This board"}</h3>
                  <OrderInput fields={fields} value={String(settings.default_order ?? "")} onChange={(order) => change(item, { default_order: order }, "The order")} />
                  {editing === "kanban" ? (
                    <Labelled label="Columns by">
                      <Select value={(settings.default_group_by as string) || null} placeholder="As usual" options={labelled(fields, (name, field) => field.groupable && name !== "id")} onChange={(name) => change(item, { default_group_by: name }, "The columns")} />
                    </Labelled>
                  ) : null}
                  <h3>Fields not shown</h3>
                  <div className="md-studio-new">
                    <button type="button" className="md-studio-chip" disabled={!loaded.custom} title={loaded.custom ? undefined : "These records take no new fields"} onClick={() => setMaking("field")}>
                      <PlusIcon size={14} /> New field…
                    </button>
                  </div>
                  {available.length > 8 ? <TextInput aria-label="Find a field" placeholder="Find a field" block value={text} onChange={(event) => setText(event.target.value)} /> : null}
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
                  <h3>Removed</h3>
                  <ul className="md-studio-fields" aria-label="Removed">
                    {removed.map((one) => (
                      <li key={keyOf(one.item)}>
                        <span>{labelOf(one.item)}{one.item.tag === "field" ? "" : ` ${one.item.name ?? ""}`}</span>
                        <Button size="sm" variant="quiet" onClick={() => void act([{ op: "restore", item: one.item }], `${labelOf(one.item)} is back`)}>Bring back</Button>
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
            void act(addition(newNode("button", { name, ...made })), `${made.string ?? ""} added`).then((ok) => ok && setChosen(`button:${name}`));
          }}
        />
      ) : null}
      {making === "field" ? (
        <NewFieldDialog
          model={model}
          relations={loaded.relations}
          onClose={() => setMaking(null)}
          onMade={(name, next) => {
            setMaking(null);
            onLoaded({ ...loaded, fields: next });
            add(newNode("field", { name }), next[name]?.string ?? name);
          }}
        />
      ) : null}
      {filtering ? (
        <CustomFilterDialog
          fields={fields}
          title={filtering === "new" ? "New filter" : "What the filter finds"}
          filter={filtering === "new" ? undefined : (studio.setOf(filtering.item as Item).rules as CustomFilter | undefined)}
          onClose={() => setFiltering(null)}
          onApply={(rules) => {
            const found = { domain: filterDomain(rules, fields), rules };
            if (filtering === "new") add(newNode("filter", { string: filterLabel(rules, fields), ...found }), "The filter");
            else change(filtering.item as Item, found, "The filter");
            setFiltering(null);
          }}
        />
      ) : null}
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
      <Labelled label="Sorted by" hint={more.length ? `Then by ${more.join(", ")}` : undefined}>
        <Select value={options.some((one) => one.value === name) ? name : null} placeholder="As usual" options={options} onChange={(next) => onChange(next && `${next}${down ? " desc" : ""}`)} />
      </Labelled>
      {name ? (
        <SegmentedControl size="sm" label="Direction" value={down ? "desc" : "asc"} options={[{ value: "asc", label: "Lowest first" }, { value: "desc", label: "Highest first" }]} onChange={(next) => onChange([`${name}${next === "desc" ? " desc" : ""}`, ...more].join(", "))} />
      ) : null}
    </div>
  );
}
