// SPDX-License-Identifier: Apache-2.0
/** *Arrange menus* (ARCHITECTURE §6.6): the apps and their menus as a tree, to rename, move,
 * hide and add to. A draft until *Save*; then every user has these menus. */

import { lineKey, plural, rich, t } from "@modora/i18n";
import { call, type Fields } from "@modora/core";
import {
  Button,
  Dialog,
  Field as Labelled,
  GripIcon,
  PlusIcon,
  SegmentedControl,
  Select,
  Switch,
  TagInput,
  TextInput,
  UndoIcon,
  useConfirm,
  useToast,
  ViewSkeleton,
} from "@modora/ui";
import { type CustomFilter, CustomFilterDialog, filterDomain, filterLabel } from "@modora/views";
import { type DragEvent, type FormEvent, type KeyboardEvent, useEffect, useId, useMemo, useRef, useState } from "react";
import { type ArrangedMenu, childrenOf, isBelow, menuChanges, place, type Place, restored, stepMenu } from "./menu-tree";

interface Loaded {
  menus: ArrangedMenu[];
  groups: [number, string][];
  models: [string, string][];
}

const errorText = (error: unknown) => (error instanceof Error ? error.message : String(error));
const KEYS: Record<string, "up" | "down" | "in" | "out"> = { ArrowUp: "up", ArrowDown: "down", ArrowRight: "in", ArrowLeft: "out" };

export default function MenuStudio() {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    call<Loaded>("studio.menu", "load").then(setLoaded, (err) => setError(errorText(err)));
  }, []);
  if (error) return <div className="md-error" role="alert">{error}</div>;
  if (!loaded) return <ViewSkeleton kind="list" />;
  return <Editor loaded={loaded} onLoaded={setLoaded} />;
}

function Editor({ loaded, onLoaded }: { loaded: Loaded; onLoaded: (loaded: Loaded) => void }) {
  const confirm = useConfirm();
  const toast = useToast();
  // every state of the draft, the last one shown: one undo goes back one
  const [history, setHistory] = useState<ArrangedMenu[][]>([loaded.menus]);
  const [chosen, setChosen] = useState<number | null>(null);
  const [dragged, setDragged] = useState<number | null>(null);
  const [over, setOver] = useState<{ id: number; where: Place } | null>(null);
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [said, setSaid] = useState("");
  const tree = useRef<HTMLDivElement>(null);
  const menus = history[history.length - 1];
  const unsaved = history.length - 1;
  const menu = menus.find((one) => one.id === chosen) ?? null;
  const pathOf = (id: number | null): string => {
    const one = menus.find((other) => other.id === id);
    return one ? [pathOf(one.parent_id), one.name].filter(Boolean).join(" › ") : "";
  };

  const act = (next: ArrangedMenu[] | null, done: string) => {
    if (!next) return;
    setNotice(null);
    setHistory([...history, next]);
    setSaid(done);
  };
  const change = (id: number, values: Partial<ArrangedMenu>, done: string) => act(menus.map((one) => (one.id === id ? { ...one, ...values } : one)), done);
  const send = async (changes: Record<string, unknown>, done: string) => {
    setBusy(true);
    setNotice(null);
    try {
      const next = await call<Loaded>("studio.menu", "apply", { args: [changes] });
      onLoaded(next);
      setHistory([next.menus]);
      if (!next.menus.some((one) => one.id === chosen)) setChosen(null);
      toast.show({ message: done, tone: "success" });
    } catch (err) {
      setNotice(errorText(err));
    } finally {
      setBusy(false);
    }
  };
  const original = async () => {
    const sure = await confirm({ title: t("Back to the original?"), message: t("Every menu of a module is again as the module has it. Menus made here stay."), confirmLabel: t("Back to the original"), tone: "danger" });
    if (sure) await send({ restore: loaded.menus.filter((one) => one.changed).map((one) => one.id) }, "The menus are as their modules have them");
  };

  const rows = (parent: number | null) => (
    <ul className="md-menu-tree" aria-label={parent === null ? t("Apps") : t("Menus of {parent}", { parent: pathOf(parent) })}>
      {childrenOf(menus, parent).map((one) => {
        const whereOn = (event: DragEvent<HTMLElement>): Place | null => {
          if (dragged === null) return null;
          const box = event.currentTarget.getBoundingClientRect();
          const share = (event.clientY - box.top) / box.height;
          const where: Place = share < 0.3 ? "before" : share > 0.7 ? "after" : "inside";
          return place(menus, dragged, one.id, where) ? where : null;
        };
        return (
          <li key={one.id}>
            <div
              className="md-studio-row"
              draggable
              data-chosen={chosen === one.id || undefined}
              data-off={one.hidden || undefined}
              data-dragged={dragged === one.id || undefined}
              data-drop={over?.id === one.id ? over.where : undefined}
              onDragStart={(event) => {
                event.dataTransfer.effectAllowed = "move";
                event.dataTransfer.setData("text/plain", ""); // some browsers start no drag without data
                setDragged(one.id);
              }}
              onDragEnd={() => {
                setDragged(null);
                setOver(null);
              }}
              onDragOver={(event) => {
                const where = whereOn(event);
                if (!where) return;
                event.preventDefault();
                if (over?.id !== one.id || over.where !== where) setOver({ id: one.id, where });
              }}
              onDrop={(event) => {
                const where = whereOn(event);
                if (!where || dragged === null) return;
                event.preventDefault();
                act(place(menus, dragged, one.id, where), t("Moved"));
                setDragged(null);
                setOver(null);
              }}
            >
              <button
                type="button"
                className="md-studio-handle"
                data-menu={one.id}
                aria-pressed={chosen === one.id}
                aria-keyshortcuts="Alt+ArrowUp Alt+ArrowDown Alt+ArrowLeft Alt+ArrowRight"
                onClick={() => setChosen(one.id)}
                onKeyDown={(event: KeyboardEvent) => {
                  const key = event.altKey ? KEYS[lineKey(event.key)] : undefined;
                  if (!key) return;
                  event.preventDefault();
                  const next = stepMenu(menus, one.id, key);
                  if (!next) return;
                  act(next, t("{menu} moved", { menu: one.name }));
                  // it is somewhere else in the page now: the keyboard stays with it
                  requestAnimationFrame(() => tree.current?.querySelector<HTMLElement>(`[data-menu="${one.id}"]`)?.focus());
                }}
              >
                <GripIcon size={14} />
                <span>{one.name}</span>
              </button>
              {one.hidden ? <span className="md-studio-mark">{t("Hidden")}</span> : null}
              {one.group_ids.length ? <span className="md-studio-mark">{t("Some groups")}</span> : null}
            </div>
            {childrenOf(menus, one.id).length ? rows(one.id) : null}
          </li>
        );
      })}
    </ul>
  );

  return (
    <div className="md-studio">
      <div className="md-studio-top md-glass md-capsule" role="toolbar" aria-label={t("Menus")}>
        <strong>{t("Arrange menus")}</strong>
        <span className="md-studio-count" role="status">{unsaved ? plural(unsaved, "1 unsaved change", "{count} unsaved changes") : t("For everyone")}</span>
        <Button variant="quiet" icon={PlusIcon} onClick={() => setAdding(true)}>{t("New menu…")}</Button>
        <Button variant="quiet" icon={UndoIcon} disabled={!unsaved || busy} onClick={() => { setHistory(history.slice(0, -1)); setSaid(t("Undone")); }}>{t("Undo")}</Button>
        {loaded.menus.some((one) => one.changed) ? <Button variant="quiet" disabled={busy || unsaved > 0} onClick={() => void original()}>{t("Back to the original")}</Button> : null}
        <Button variant="primary" loading={busy} disabled={!unsaved} onClick={() => void send(menuChanges(loaded.menus, menus), "Saved: everyone has these menus")}>{t("Save")}</Button>
      </div>
      <p className="md-visually-hidden" role="status">{said}</p>
      {notice ? <div className="md-error" role="alert">{notice}</div> : null}
      <div className="md-studio-body">
        <div ref={tree} className="md-studio-canvas" role="region" aria-label={t("The menus")}>{rows(null)}</div>
        <aside className="md-studio-panel md-glass" aria-label={t("The chosen menu")}>
          {menu ? (
            <section className="md-studio-settings" aria-label={t("{menu} settings", { menu: menu.name })}>
              <h2>{menu.name}</h2>
              <p className="md-field-hint">{menu.opens ? t("Opens {opens}", { opens: menu.opens }) : t("Holds other menus")}</p>
              <NameInput key={menu.id} value={menu.name} onSave={(name) => change(menu.id, { name }, t("Renamed"))} />
              <Labelled label={t("Under")}>
                <Select
                  value={menu.parent_id === null ? null : String(menu.parent_id)}
                  placeholder={t("Nothing: it is an app")}
                  options={menus.filter((one) => !isBelow(menus, one.id, menu.id)).map((one) => ({ value: String(one.id), label: pathOf(one.id) })).sort((a, b) => a.label.localeCompare(b.label))}
                  onChange={(value) => act(place(menus, menu.id, value === null ? null : Number(value), "inside"), t("Moved"))}
                />
              </Labelled>
              <Switch label={t("Hidden")} checked={menu.hidden} onChange={(hidden) => change(menu.id, { hidden }, hidden ? t("Hidden") : t("Shown"))} />
              <Labelled label={t("Only for")} hint={t("Empty: for everyone. This hides the menu, not the records.")}>
                <TagInput
                  label={t("Only for")}
                  tags={menu.group_ids.map((id) => ({ key: id, label: loaded.groups.find(([one]) => one === id)?.[1] ?? String(id) }))}
                  load={async (typed) => loaded.groups.filter(([id, name]) => !menu.group_ids.includes(id) && name.toLowerCase().includes(typed.trim().toLowerCase())).map(([key, label]) => ({ key, label }))}
                  onAdd={(option) => change(menu.id, { group_ids: [...menu.group_ids, Number(option.key)] }, t("Groups changed"))}
                  onRemove={(key) => change(menu.id, { group_ids: menu.group_ids.filter((id) => id !== key) }, t("Groups changed"))}
                />
              </Labelled>
              <div className="md-studio-actions">
                <Button size="sm" disabled={!stepMenu(menus, menu.id, "up")} onClick={() => act(stepMenu(menus, menu.id, "up"), t("Moved up"))}>{t("Move up")}</Button>
                <Button size="sm" disabled={!stepMenu(menus, menu.id, "down")} onClick={() => act(stepMenu(menus, menu.id, "down"), t("Moved down"))}>{t("Move down")}</Button>
                {menu.changed && !menu.made ? <Button size="sm" onClick={() => act(restored(menus, menu.id), t("As its module has it"))}>{t("As its module has it")}</Button> : null}
                {menu.made && !childrenOf(menus, menu.id).length ? (
                  <Button size="sm" variant="danger" onClick={() => { act(menus.filter((one) => one.id !== menu.id), t("{menu} deleted", { menu: menu.name })); setChosen(null); }}>{t("Delete")}</Button>
                ) : null}
              </div>
            </section>
          ) : (
            <>
              <h2>{t("Menus")}</h2>
              <p className="md-field-hint">{t("Press a menu to change it. Drag it to its place, or use Alt with the arrow keys.")}</p>
            </>
          )}
        </aside>
      </div>
      {adding ? (
        <NewMenuDialog
          models={loaded.models}
          under={menu ? pathOf(menu.opens ? menu.parent_id : menu.id) : ""}
          onClose={() => setAdding(false)}
          onAdd={(made) => {
            const parent_id = menu ? (menu.opens ? menu.parent_id : menu.id) : null;
            const id = Math.min(0, ...menus.map((one) => one.id)) - 1;
            const sequence = Math.max(0, ...childrenOf(menus, parent_id).map((one) => one.sequence)) + 10;
            const state = { name: made.name, parent_id, sequence, hidden: false, group_ids: [] };
            act([...menus, { id, ...state, ...made, made: true, changed: false, original: state }], t("{made} added", { made: made.name }));
            setChosen(id);
            setAdding(false);
          }}
        />
      ) : null}
    </div>
  );
}

/** A name saved when it is left or Enter is pressed. */
function NameInput({ value, onSave }: { value: string; onSave: (value: string) => void }) {
  const [text, setText] = useState(value);
  useEffect(() => setText(value), [value]);
  const save = () => (text.trim() ? text.trim() !== value && onSave(text.trim()) : setText(value));
  return (
    <Labelled label={t("Name")}>
      <TextInput block value={text} onChange={(event) => setText(event.target.value)} onBlur={save} onKeyDown={(event) => event.key === "Enter" && save()} />
    </Labelled>
  );
}

interface NewMenu {
  name: string;
  opens: string | null;
  model?: string;
  domain?: unknown[];
  rules?: unknown;
  /** A new dashboard about the records, in place of a list of them. */
  dashboard?: boolean;
}

const OPENS = [{ value: "records", label: t("The records") }, { value: "dashboard", label: t("A new dashboard") }];

function NewMenuDialog({ models, under, onAdd, onClose }: { models: [string, string][]; under: string; onAdd: (menu: NewMenu) => void; onClose: () => void }) {
  const form = useId();
  const [name, setName] = useState("");
  const [model, setModel] = useState<string | null>(null);
  const [fields, setFields] = useState<Fields | null>(null);
  const [rules, setRules] = useState<CustomFilter | null>(null);
  const [choosing, setChoosing] = useState(false);
  const [as, setAs] = useState("records");
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setFields(null);
    setRules(null);
    if (!model) return;
    let current = true;
    call<Fields>(model, "fields_get").then((found) => current && setFields(found), (err) => current && setError(errorText(err)));
    return () => {
      current = false;
    };
  }, [model]);
  const options = useMemo(() => models.map(([value, label]) => ({ value, label: models.filter((one) => one[1] === label).length > 1 ? `${label} (${value})` : label })), [models]);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    event.stopPropagation();
    if (!name.trim()) return setError(t("Give the menu a name."));
    onAdd({ name: name.trim(), opens: model ? name.trim() : null, ...(model ? { model, domain: rules && fields ? filterDomain(rules, fields) : [], rules: rules ?? undefined, ...(as === "dashboard" ? { dashboard: true } : {}) } : {}) });
  };
  return (
    <>
      <Dialog
        open
        onOpenChange={(open) => !open && onClose()}
        title={t("New menu")}
        description={under ? t("Under {under}", { under }) : t("A new app. Choose a menu first to add one below it.")}
        actions={
          <>
            <Button onClick={onClose}>{t("Cancel")}</Button>
            <Button variant="primary" type="submit" form={form}>{t("Add the menu")}</Button>
          </>
        }
      >
        <form id={form} className="md-studio-newfield" onSubmit={submit} noValidate>
          <Labelled label={t("Name")}>
            <TextInput block autoFocus value={name} onChange={(event) => setName(event.target.value)} />
          </Labelled>
          <Labelled label={t("Opens")}>
            <Select value={model} placeholder={t("Nothing: it holds other menus")} options={options} onChange={setModel} />
          </Labelled>
          {model ? <SegmentedControl label={t("Shown as")} value={as} options={OPENS} onChange={setAs} /> : null}
          {model && as === "dashboard" ? <p className="md-field-hint">{rich("It starts with one number. Open it and choose {screen} to fill it, with other records too.", { screen: <em>{t("Customize this screen")}</em> })}</p> : null}
          {model ? (
            <p className="md-field-hint">
              {rules && fields ? t("Records where {fields}", { fields: filterLabel(rules, fields) }) : t("All records")}{" "}
              <button type="button" className="md-link" disabled={!fields} onClick={() => setChoosing(true)}>
                {rules ? t("Change") : t("Only some…")}
              </button>
            </p>
          ) : null}
          {error ? <p className="md-error" role="alert">{error}</p> : null}
        </form>
      </Dialog>
      {choosing && fields ? (
        <CustomFilterDialog
          fields={fields}
          title={t("The records it opens")}
          filter={rules ?? undefined}
          onClose={() => setChoosing(false)}
          onApply={(filter) => {
            setRules(filter);
            setChoosing(false);
          }}
        />
      ) : null}
    </>
  );
}
