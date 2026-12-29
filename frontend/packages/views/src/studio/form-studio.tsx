// SPDX-License-Identifier: Apache-2.0
/** *Customize* on a form (ARCHITECTURE §6.6): the form itself, with its parts to choose, drag
 * and change. What is done here is a draft, a list of operations; the server shows the form
 * they make (`preview`) and keeps them, as one version, on *Save*. */

import { isRtl, t } from "@modora/i18n";
import type { ArchNode, FieldInfo, Fields } from "@modora/core";
import { Button, CloseIcon, EyeIcon, GripIcon, IconButton, PlusIcon, Tabs, TextInput, ViewSkeleton } from "@modora/ui";
import { showsLines } from "@modora/fields";
import { Component, type DragEvent, type KeyboardEvent, type ReactNode, useMemo, useRef, useState } from "react";
import { fieldNodes } from "../arch";
import { labelled } from "../custom-filter";
import { Field } from "../field";
import { useFormRecord } from "../record";
import { type EditorProps, HIDDEN_FIELDS, LoadStudio, StudioTop, type StudioDraft, StudioTrail, useDraft } from "./draft";
import { everyPlaced, freshName, holdsGroups, inPlace, insertion, type Item, keyOf, layoutOf, newNode, type Operation, type Part, type Placed, placeAt, type Position, stepFrom } from "./layout";
import { ButtonDialog } from "./button";
import { LINE_VIEW_NAMES, LinesSettings, type LineType, useLineViews } from "./lines";
import { NewFieldDialog } from "./new-field";
import ScreenStudio, { ScreenParts } from "./screen-studio";
import { KIND_NAMES, PartSettings } from "./settings";

export interface FormStudioProps {
  model: string;
  /** The stored view, `null` for one made from the fields. */
  viewId: number | null;
  /** The record whose values are shown. */
  recordId: number | null;
  models: Record<string, Fields>;
  context: Record<string, unknown>;
  onClose: () => void;
}

const without = (node: ArchNode, ...names: string[]): ArchNode => ({ ...node, attrs: Object.fromEntries(Object.entries(node.attrs).filter(([name]) => !names.includes(name))) });

/** A widget that cannot show itself here leaves its name. */
class Guard extends Component<{ children: ReactNode; fallback: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}

/** A shared view that is changed where it is, from a field that shows its lines with it. */
interface Elsewhere {
  model: string;
  type: LineType;
  viewId: number | null;
}

export default function FormStudio(props: FormStudioProps) {
  const [elsewhere, setElsewhere] = useState<Elsewhere | null>(null);
  if (elsewhere) {
    const back = () => setElsewhere(null);
    const { model, type, viewId } = elsewhere;
    return type === "form" ? (
      <FormStudio key={model} {...props} model={model} viewId={viewId} recordId={null} context={NOTHING} onClose={back} />
    ) : (
      <ScreenStudio model={model} type={type} viewIds={{ list: null, kanban: null, search: null, [type]: viewId }} models={props.models} domain={NONE} context={NOTHING} scope={{ context: NOTHING }} onClose={back} />
    );
  }
  return (
    <LoadStudio model={props.model} type="form" viewId={props.viewId} onClose={props.onClose}>
      {(editor) => <Editor {...props} {...editor} onElsewhere={setElsewhere} />}
    </LoadStudio>
  );
}

const NOTHING = {};
const NONE: unknown[] = [];

/** A view of the lines of a field, held in place by the one before it. */
interface Level {
  field: string;
  type: LineType;
  model: string;
  label: string;
  /** The lines of the record shown. */
  ids: number[];
}

/** The view at the end of `levels` and those that are there: an undo may have taken one. */
function reach(arch: ArchNode, levels: Level[]): { arch: ArchNode; levels: Level[] } {
  let at = arch;
  for (const [index, { field, type }] of levels.entries()) {
    const next = fieldNodes(at).find((node) => node.attrs.name === field)?.children.find((child) => child.tag === type);
    if (!next) return { arch: at, levels: levels.slice(0, index) };
    at = next;
  }
  return { arch: at, levels };
}

/** The form, and the views of lines in it, in one draft. */
function Editor({ model, viewId, recordId, models, context, onClose, loaded, onLoaded, onElsewhere }: FormStudioProps & EditorProps & { onElsewhere: (view: Elsewhere) => void }) {
  const studio = useDraft({ model, type: "form", viewId, what: t("form"), loaded, onLoaded, onClose });
  const [wanted, setLevels] = useState<Level[]>([]);
  const { arch, levels } = useMemo(() => reach(studio.draft.arch, wanted), [studio.draft.arch, wanted]);
  const level = levels.at(-1);
  const place = levels.map(({ field, type }) => `${field}/${type}`).join("/") || undefined;
  const lines = useLineViews(level?.model ?? null);
  const known = level ? lines.data : loaded;
  const shared = {
    studio,
    arch,
    place,
    onInside: (next: Level) => setLevels([...levels, next]),
    onElsewhere: (view: Elsewhere) => void studio.mayLeave().then((yes) => yes && onElsewhere(view)),
    relations: loaded.relations,
    models,
  };
  return (
    <div className="md-studio">
      <StudioTop title={t("Customize this form")} what="form" studio={studio} onOriginal={() => setLevels([])} />
      {level ? (
        <StudioTrail key={place}>
          <button type="button" className="md-link" onClick={() => setLevels([])}>{t("The form")}</button>
          {levels.map((one, index) => (
            <span key={`${one.field}/${one.type}`}>
              {index < levels.length - 1 ? (
                <button type="button" className="md-link" onClick={() => setLevels(levels.slice(0, index + 1))}>{levelName(one)}</button>
              ) : (
                <strong>{levelName(one)}</strong>
              )}
            </span>
          ))}
        </StudioTrail>
      ) : null}
      {!known ? (
        <ViewSkeleton kind="form" />
      ) : level && level.type !== "form" ? (
        <ScreenParts
          key={place}
          {...shared}
          editing={level.type}
          model={level.model}
          fields={known.fields}
          custom={known.custom}
          domain={level.ids.length ? [["id", "in", level.ids]] : NONE}
          context={NOTHING}
          scope={{ context: NOTHING }}
          viewId={null}
          onFields={() => void lines.refetch()}
        />
      ) : (
        <FormParts
          key={place ?? ""}
          {...shared}
          model={level?.model ?? model}
          recordId={level ? (level.ids[0] ?? null) : recordId}
          context={level ? NOTHING : context}
          fields={known.fields}
          custom={known.custom}
          onFields={(fields) => (level ? void lines.refetch() : onLoaded({ ...loaded, fields }))}
        />
      )}
    </div>
  );
}

const levelName = (level: Level) => `${level.label}: ${LINE_VIEW_NAMES[level.type].toLowerCase()}`;

interface FormPartsProps {
  studio: StudioDraft;
  arch: ArchNode;
  /** Where the form is, when it is the one of a line. */
  place?: string;
  model: string;
  recordId: number | null;
  models: Record<string, Fields>;
  context: Record<string, unknown>;
  fields: Fields;
  custom: boolean;
  relations: [string, string][];
  /** The model has a new field. */
  onFields: (fields: Fields) => void;
  onInside: (level: Level) => void;
  onElsewhere: (view: Elsewhere) => void;
}

/** The parts of a form to choose and drag, and what can be added to it. */
function FormParts({ studio, arch, place, model, recordId, models, context, fields, custom, relations, onFields, onInside, onElsewhere }: FormPartsProps) {
  const { draft, setNotice, setOf, isChanged } = studio;
  const [chosen, setPart] = useState<string | null>(null);
  // where new parts go: the part chosen last, while the panel shows what can be added
  const [near, setNear] = useState<string | null>(null);
  const setChosen = (key: string | null) => {
    setPart(key);
    setNear(key);
  };
  const [making, setMaking] = useState<"field" | "button" | "stat_button" | null>(null);
  const [text, setText] = useState("");
  const [dragged, setDragged] = useState<Part | null>(null);
  const [over, setOver] = useState<{ key: string; position: Position } | null>(null);
  const [tabs, setTabs] = useState<Record<string, string>>({});
  const canvas = useRef<HTMLDivElement>(null);

  const root = useMemo(() => layoutOf(arch, place), [arch, place]);
  const parts = useMemo(() => everyPlaced(root), [root]);
  const byKey = useMemo(() => new Map(parts.flatMap((one) => (one.item ? [[keyOf(one.item), one] as const] : []))), [parts]);
  const selected = chosen ? (byKey.get(chosen) ?? null) : null;
  const beside = near ? (byKey.get(near) ?? null) : null;
  const removed = draft.operations.flatMap((one) => (one.op === "remove" && one.item.in === place ? [one] : []));
  const taken = useMemo(() => {
    const names = parts.map((one) => String(one.node.attrs.name ?? ""));
    const walk = (node: ArchNode) => {
      names.push(String(node.attrs.name ?? ""));
      node.children.forEach(walk);
    };
    for (const one of draft.operations) if (one.op === "add") walk(one.node);
    return names;
  }, [parts, draft.operations]);

  const labelOf = (item: Item | null, node?: ArchNode): string => {
    const own = node?.attrs.string;
    if (typeof own === "string" && own) return own;
    if (item?.tag === "field") return fields[item.name ?? ""]?.string ?? item.name ?? "";
    return KIND_NAMES[item?.tag ?? node?.tag ?? ""] ?? item?.name ?? "";
  };

  // ------------------------------------------------------------ the draft
  const act = async (operations: Operation[] | null, done: string, choose?: string | null): Promise<boolean> => {
    const ok = await studio.act(operations, done);
    if (ok && choose !== undefined) setChosen(choose);
    return ok;
  };
  const add = (node: ArchNode, label: string, operations = insertion(root, beside, node, taken)) => {
    const name = node.attrs.name as string | undefined;
    const page = operations?.find((one) => "target" in one && node.tag === "page");
    act(operations, t("{label} added", { label }), name ? keyOf(inPlace({ tag: node.tag, name }, place)) : null).then((ok) => {
      if (ok && page && name) setTabs((all) => ({ ...all, open: name }));
      if (!ok && !operations) setNotice(t("There is no place for this on the form. Add a group first."));
    });
  };
  const newPart = (tag: "group" | "page" | "separator"): ArchNode => {
    const name = freshName(tag, taken);
    if (tag === "page") return newNode("page", { name, string: t("New tab") }, [newNode("group", { name: freshName("group", taken) })]);
    return newNode(tag, tag === "group" ? { name, string: t("New group") } : { name });
  };
  const step = (placed: Placed, delta: -1 | 1) => {
    const to = stepFrom(root, placed, delta);
    if (!to || !placed.item) return;
    act(placeAt({ placed }, to.target, to.position, taken), delta < 0 ? t("{part} moved up", { part: labelOf(placed.item, placed.node) }) : t("{part} moved down", { part: labelOf(placed.item, placed.node) })).then((ok) => {
      // the part is somewhere else in the page now: the keyboard stays with it
      if (ok) requestAnimationFrame(() => canvas.current?.querySelector<HTMLElement>(`[data-part="${CSS.escape(keyOf(placed.item as Item))}"]`)?.focus());
    });
  };
  const remove = (placed: Placed) => {
    const { item } = placed;
    if (item) act([{ op: "remove", item }], t("{part} removed", { part: labelOf(item, placed.node) }), null);
  };

  // ------------------------------------------------------------ dragging
  /** Where the pointer is on a part: beside it, or into a group. */
  const positionOn = (placed: Placed, event: DragEvent<HTMLElement>): Position | null => {
    if (!dragged) return null;
    const box = event.currentTarget.getBoundingClientRect();
    const sideways = placed.node.tag === "page" || (placed.node.tag === "group" && placed.parent !== null && holdsGroups(placed.parent));
    const share = sideways ? (isRtl() ? box.right - event.clientX : event.clientX - box.left) / box.width : (event.clientY - box.top) / box.height;
    const beside: Position = share < 0.5 ? "before" : "after";
    const edge = share < 0.12 || share > 0.88;
    if (["header", "stat_buttons"].includes(placed.node.tag)) return placeAt(dragged, placed, "inside", taken) ? "inside" : null;
    const order: Position[] = placed.node.tag === "group" && !edge ? ["inside", beside] : [beside, "inside"];
    return order.find((position) => placeAt(dragged, placed, position, taken)) ?? null;
  };
  const dropOn = (placed: Placed) => {
    const key = placed.item ? keyOf(placed.item) : "";
    return {
      "data-drop": over?.key === key && key ? over.position : undefined,
      onDragOver: (event: DragEvent<HTMLElement>) => {
        const position = positionOn(placed, event);
        if (!position) return; // a part around it may take it
        event.preventDefault();
        event.stopPropagation();
        if (over?.key !== key || over.position !== position) setOver({ key, position });
      },
      onDrop: (event: DragEvent<HTMLElement>) => {
        const position = positionOn(placed, event);
        const part = dragged;
        if (!position || !part) return;
        event.preventDefault();
        event.stopPropagation();
        setDragged(null);
        setOver(null);
        const operations = placeAt(part, placed, position, taken);
        if ("node" in part) add(part.node, labelOf({ tag: part.node.tag, name: part.node.attrs.name }, part.node), operations);
        else act(operations, t("{part} moved", { part: labelOf(part.placed.item, part.placed.node) }), part.placed.item ? keyOf(part.placed.item) : undefined);
      },
    };
  };
  const drag = (part: Part) => ({
    draggable: true,
    onDragStart: (event: DragEvent<HTMLElement>) => {
      event.stopPropagation();
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", ""); // some browsers start no drag without data
      setDragged(part);
    },
    onDragEnd: () => {
      setDragged(null);
      setOver(null);
    },
  });

  // ------------------------------------------------------------ the form
  const record = useFormRecord({ model, id: recordId, arch, fields, models, context });
  /** The button that stands for a part: it chooses it, and takes the keys that move it. */
  const handle = (placed: Placed, label: string, className = "md-studio-handle") => {
    const { item } = placed;
    if (!item) return <span className={className}>{label}</span>;
    const key = keyOf(item);
    return (
      <button
        type="button"
        className={className}
        data-part={key}
        aria-pressed={chosen === key}
        aria-label={`${label}, ${(KIND_NAMES[item.tag] ?? item.tag).toLowerCase()}`}
        aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown Delete"
        onClick={(event) => {
          event.stopPropagation();
          setChosen(key);
        }}
        onKeyDown={(event: KeyboardEvent) => {
          if (event.altKey && (event.key === "ArrowUp" || event.key === "ArrowDown")) {
            event.preventDefault();
            setChosen(key);
            step(placed, event.key === "ArrowUp" ? -1 : 1);
          } else if (event.key === "Delete" || event.key === "Backspace") {
            event.preventDefault();
            remove(placed);
          }
        }}
      >
        <GripIcon size={14} />
        <span>{label}</span>
      </button>
    );
  };
  /** What the form hides now, or sometimes. */
  const hiddenMark = (placed: Placed) => {
    const { invisible } = placed.node.attrs;
    if (!invisible) return null;
    return (
      <span className="md-studio-mark" title={invisible === true ? t("Hidden") : t("Hidden for some records")}>
        <EyeIcon size={14} />
        {invisible === true ? t("Hidden") : t("Sometimes hidden")}
      </span>
    );
  };
  const part = (placed: Placed, className: string, children: ReactNode, i: number) => {
    const key = placed.item ? keyOf(placed.item) : null;
    return (
      <div
        key={key ?? i}
        className={className}
        data-chosen={(key && chosen === key) || undefined}
        data-hidden={placed.node.attrs.invisible === true || undefined}
        data-dragged={(dragged && "placed" in dragged && dragged.placed === placed) || undefined}
        {...(key ? drag({ placed }) : {})}
        {...dropOn(placed)}
        onClick={(event) => {
          if (!key) return;
          event.stopPropagation();
          setChosen(key);
        }}
      >
        {children}
      </div>
    );
  };
  const renderField = (placed: Placed, i: number) => {
    const { node } = placed;
    const name = node.attrs.name as string;
    const field: FieldInfo | undefined = fields[name];
    const label = labelOf(placed.item ?? { tag: "field", name }, node);
    return part(
      placed,
      "md-studio-part md-studio-field",
      <>
        <div className="md-studio-name">
          {handle(placed, label)}
          {field?.required || node.attrs.required === true ? <span className="md-required" aria-hidden="true" /> : null}
          {node.attrs.nolabel ? <span className="md-studio-mark">{t("No label")}</span> : null}
          {hiddenMark(placed)}
        </div>
        <div className="md-studio-value" inert>
          <Guard key={`${name}:${node.attrs.widget ?? ""}`} fallback={<span className="md-subtle">{field?.type ?? name}</span>}>
            {field ? (
              <Field
                node={without(node, "invisible", "readonly", "required", "domain", "context")}
                model={model}
                id={record.id}
                values={record.values}
                fields={fields}
                models={models}
                scope={record.scope}
                mode="form"
                readonly
              />
            ) : (
              <span className="md-subtle">{t("Not for you to see")}</span>
            )}
          </Guard>
        </div>
      </>,
      i,
    );
  };
  const render = (placed: Placed, i: number): ReactNode => {
    const { node, children } = placed;
    switch (node.tag) {
      case "field":
        return renderField(placed, i);
      case "group": {
        const columns = holdsGroups(placed);
        return part(
          placed,
          `md-studio-part md-studio-group${columns ? " md-studio-columns" : ""}`,
          <>
            {placed.item || node.attrs.string ? (
              <div className="md-studio-name">
                {handle(placed, labelOf(placed.item, node))}
                {hiddenMark(placed)}
              </div>
            ) : null}
            <div className={columns ? "md-columns" : "md-grid"}>{children.map(render)}</div>
            {children.length ? null : <p className="md-studio-empty">{t("Drop fields here")}</p>}
          </>,
          i,
        );
      }
      case "notebook": {
        const pages = children.filter((one) => one.node.tag === "page");
        const nameOf = (one: Placed, index: number) => String(one.node.attrs.name ?? index);
        const wanted = pages.findIndex((one, index) => nameOf(one, index) === tabs.open);
        const index = Math.max(0, wanted);
        const current = pages[index];
        return part(
          placed,
          "md-studio-part md-studio-notebook",
          <>
            <Tabs
              label={t("Tabs of the form")}
              value={current ? nameOf(current, index) : ""}
              tabs={pages.map((one, at) => ({ value: nameOf(one, at), label: labelOf(one.item, one.node) }))}
              onChange={(open) => {
                setTabs((all) => ({ ...all, open }));
                const page = pages.find((one, at) => nameOf(one, at) === open);
                if (page?.item) setChosen(keyOf(page.item));
              }}
            />
            {current
              ? part(
                  current,
                  "md-studio-part md-studio-page",
                  <>
                    <div className="md-studio-name">
                      {handle(current, labelOf(current.item, current.node))}
                      {hiddenMark(current)}
                    </div>
                    {current.children.map(render)}
                    {current.children.length ? null : <p className="md-studio-empty">{t("Drop fields or groups here")}</p>}
                  </>,
                  0,
                )
              : null}
          </>,
          i,
        );
      }
      case "separator":
        return part(placed, "md-studio-part md-studio-line", <div className="md-studio-name">{handle(placed, labelOf(placed.item, node))}<hr /></div>, i);
      case "stat_buttons":
        return children.length ? (
          <div key={i} className="md-studio-bar" role="group" aria-label={t("Counters")} {...dropOn(placed)}>{children.map(render)}</div>
        ) : null;
      case "button":
      case "stat_button":
        return part(placed, "md-studio-part md-studio-button", handle(placed, labelOf(placed.item, node)), i);
      case "header":
        return children.length ? (
          <div key={i} className="md-studio-bar" {...dropOn(placed)}>
            {children.map((one, at) => (one.node.tag === "button" ? render(one, at) : <span key={at} className="md-studio-fixed">{labelOf({ tag: one.node.tag, name: one.node.attrs.name }, one.node)}</span>))}
          </div>
        ) : null;
      case "chatter":
      case "label":
        return <div key={i} className="md-studio-fixed">{{ chatter: t("Messages and activities"), label: t("Label of {for}", { for: labelOf({ tag: "field", name: node.attrs.for }) }) }[node.tag]}</div>;
      case "sheet":
        return (
          <div key={i} className="md-sheet md-studio-sheet" {...dropOn(placed)}>
            {children.map(render)}
          </div>
        );
      default:
        return <div key={i}>{children.map(render)}</div>;
    }
  };

  /** What a field with lines shows them with. */
  const linesOf = (placed: Placed) => {
    const { item, node } = placed;
    const field = item?.tag === "field" ? fields[item.name ?? ""] : undefined;
    if (!item || !field?.relation || !showsLines(node, field.type)) return null;
    const { relation } = field;
    const rows = record.values[item.name as string];
    const ids = (Array.isArray(rows) ? rows : []).map((row: number | { id: number }) => (typeof row === "number" ? row : row.id)).filter(Boolean);
    return (
      <LinesSettings
        node={node}
        item={item}
        model={relation}
        studio={studio}
        onInside={(type) => onInside({ field: item.name as string, type, model: relation, label: labelOf(item, node), ids: ids.slice(0, 80) })}
        onElsewhere={(type, id) => onElsewhere({ model: relation, type, viewId: id })}
      />
    );
  };

  // ------------------------------------------------------------ the panel
  const shown = useMemo(() => new Set(parts.filter((one) => one.node.tag === "field").map((one) => String(one.node.attrs.name))), [parts]);
  const available = useMemo(() => labelled(fields, (name) => !shown.has(name) && !HIDDEN_FIELDS.has(name)), [fields, shown]);
  const typed = text.trim().toLowerCase();
  const matching = available.filter((one) => one.label.toLowerCase().includes(typed));

  return (
    <div className="md-contents" onKeyDown={(event) => event.key === "Escape" && !event.defaultPrevented && setChosen(null)}>
      <div className="md-studio-body">
        <div ref={canvas} className="md-studio-canvas" role="region" aria-label={t("The form")} data-dragging={dragged ? "" : undefined} onClick={() => setChosen(null)}>
          {root.children.map(render)}
        </div>
        <aside className="md-studio-panel md-glass" aria-label={t("Parts and settings")}>
          {selected?.item ? (
            <>
              <div className="md-studio-panel-top">
                <Button size="sm" icon={PlusIcon} onClick={() => setPart(null)}>
                  {["group", "page", "notebook"].includes(selected.item.tag) ? t("Add into it") : t("Add after it")}
                </Button>
                <IconButton icon={CloseIcon} label={t("Close the settings")} onClick={() => setChosen(null)} />
              </div>
              <PartSettings
                key={chosen}
                placed={selected}
                item={selected.item}
                model={model}
                fields={fields}
                models={models}
                set={setOf(selected.item)}
                written={draft.expressions[keyOf(selected.item)] ?? {}}
                changed={isChanged(selected.item)}
                label={labelOf(selected.item, selected.node)}
                onChange={(set) => void act([{ op: "change", item: selected.item as Item, set }], t("{part} changed", { part: labelOf(selected.item, selected.node) }))}
                onRestore={() => void act([{ op: "restore", item: selected.item as Item }], t("{part} is as its module has it", { part: labelOf(selected.item, selected.node) }))}
                onRemove={() => remove(selected)}
                onStep={(delta) => step(selected, delta)}
                canStep={(delta) => stepFrom(root, selected, delta) !== null}
                lines={linesOf(selected)}
              />
            </>
          ) : (
            <section aria-label={t("Add")}>
              <h2>{t("Add")}</h2>
              <p className="md-field-hint">
                {beside?.item
                  ? ["group", "page", "notebook"].includes(beside.item.tag)
                    ? t("Drag onto the form, or press to add into “{part}”.", { part: labelOf(beside.item, beside.node) })
                    : t("Drag onto the form, or press to add after “{part}”.", { part: labelOf(beside.item, beside.node) })
                  : t("Drag onto the form, or press to add. Press a part of the form to change it.")}
              </p>
              <div className="md-studio-new">
                {(["group", "page", "separator"] as const).map((tag) => (
                  <button key={tag} type="button" className="md-studio-chip" {...drag({ node: newPart(tag) })} onClick={() => add(newPart(tag), KIND_NAMES[tag])}>
                    <PlusIcon size={14} /> {KIND_NAMES[tag]}
                  </button>
                ))}
                <button type="button" className="md-studio-chip" disabled={!custom} title={custom ? undefined : t("These records take no new fields")} onClick={() => setMaking("field")}>
                  <PlusIcon size={14} /> {t("New field…")}
                </button>
                <button type="button" className="md-studio-chip" onClick={() => setMaking("button")}>
                  <PlusIcon size={14} /> {t("Button…")}
                </button>
                {place ? null : (
                  <button type="button" className="md-studio-chip" onClick={() => setMaking("stat_button")}>
                    <PlusIcon size={14} /> {t("Counter…")}
                  </button>
                )}
              </div>
              <h3>{t("Fields not on the form")}</h3>
              {available.length > 8 ? <TextInput aria-label={t("Find a field")} placeholder={t("Find a field")} block value={text} onChange={(event) => setText(event.target.value)} /> : null}
              <ul className="md-studio-fields" aria-label={t("Fields not on the form")}>
                {matching.map((one) => {
                  const node = newNode("field", { name: one.value });
                  return (
                    <li key={one.value}>
                      <button type="button" className="md-studio-chip" {...drag({ node })} onClick={() => add(node, one.label)}>
                        <GripIcon size={14} /> {one.label}
                      </button>
                    </li>
                  );
                })}
              </ul>
              {matching.length ? null : <p className="md-field-hint">{available.length ? t("No field has this name.") : t("Every field is on the form.")}</p>}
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
            </section>
          )}
        </aside>
      </div>
      {making === "button" || making === "stat_button" ? (
        <ButtonDialog
          model={model}
          fields={fields}
          models={models}
          counter={making === "stat_button"}
          onClose={() => setMaking(null)}
          onApply={(made) => {
            const label = made.string ?? "";
            setMaking(null);
            add(newNode(making, { name: freshName(making, taken), ...made }), label);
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
    </div>
  );
}
