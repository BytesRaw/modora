// SPDX-License-Identifier: Apache-2.0
/** How a field shows its lines, in the studio (ARCHITECTURE §6.6): as a list or cards, and the
 * view of each kind: changed where it is, made the field's own, or shared with other places. */

import { t } from "@modora/i18n";
import { type ArchNode, call, type Fields } from "@modora/core";
import { Button, SegmentedControl, Select } from "@modora/ui";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import type { StudioDraft } from "./draft";
import { inPlace, type Item, keyOf } from "./layout";

export type LineType = "list" | "kanban" | "form";

export const LINE_VIEW_NAMES: Record<LineType, string> = { list: t("List"), kanban: t("Cards"), form: t("Form of a line") };

interface SharedView {
  view_id: number | null;
  /** Where a change of it shows: fields with lines, and screens. */
  lines: string[];
  screens: string[];
  choices: [string, string][];
}

interface LineViews {
  fields: Fields;
  custom: boolean;
  views: Record<LineType, SharedView>;
}

/** The fields of lines, and the views they show with where a field has none of its own. */
export function useLineViews(model: string | null, views: Record<string, string> = {}) {
  return useQuery({
    queryKey: ["studio", "lines", model, views],
    queryFn: () => call<LineViews>("studio.customization", "lines", { args: [model, views] }),
    enabled: model !== null,
    placeholderData: keepPreviousData,
  });
}

const MODES = [
  { value: "list", label: t("List") },
  { value: "kanban", label: t("Cards") },
  { value: "both", label: t("Both") },
];

export interface LinesSettingsProps {
  node: ArchNode;
  item: Item;
  /** Of the lines. */
  model: string;
  studio: StudioDraft;
  /** Goes to the view that the field holds. */
  onInside: (type: LineType) => void;
  /** Goes to a view that others show too. */
  onElsewhere: (type: LineType, viewId: number | null) => void;
}

export function LinesSettings({ node, item, model, studio, onInside, onElsewhere }: LinesSettingsProps) {
  const views = (node.attrs.views ?? {}) as Record<string, string>;
  const info = useLineViews(model, views);
  const own = new Set(node.children.map((child) => child.tag));
  const written = typeof node.attrs.mode === "string" ? node.attrs.mode.split(",").map((one: string) => one.trim()) : [];
  const modes: string[] = written.length ? written : own.has("kanban") && !own.has("list") ? ["kanban"] : ["list"];
  const change = (set: Record<string, unknown>, done: string) => void studio.act([{ op: "change", item, set }], done);
  const show = (next: string) => {
    const other = modes[0] === "kanban" ? "list" : "kanban";
    change({ mode: next === "both" ? `${modes[0]},${other}` : next }, t("The lines are shown another way"));
  };
  const place = `${item.in ? `${item.in}/` : ""}${item.name}`;
  const row = (type: LineType) => {
    const name = LINE_VIEW_NAMES[type];
    const shared = info.data?.views[type];
    if (own.has(type)) {
      const made = studio.draft.operations.some((one) => one.op === "own" && one.type === type && keyOf(one.item) === keyOf(item));
      return (
        <div key={type} className="md-studio-condition" role="group" aria-label={name}>
          <span className="md-field-label">{name}</span>
          <p className="md-field-hint">{t("Only for this field.")}</p>
          <div className="md-studio-actions">
            <Button size="sm" onClick={() => onInside(type)}>{t("Change…")}</Button>
            {made ? (
              <Button size="sm" variant="quiet" onClick={() => void studio.act([{ op: "restore", item: inPlace({ tag: type }, `${place}/${type}`) }], t("{name} as everywhere", { name }))}>{t("As everywhere")}</Button>
            ) : null}
          </div>
        </div>
      );
    }
    const where = [...(shared?.lines ?? []), ...(shared?.screens ?? []).map((screen) => t("the screen {screen}", { screen }))];
    return (
      <div key={type} className="md-studio-condition" role="group" aria-label={name}>
        <span className="md-field-label">{name}</span>
        {shared && shared.choices.length > 1 ? (
          <Select
            aria-label={t("{name}: which one", { name })}
            value={views[type] ?? null}
            placeholder={t("The usual one")}
            options={shared.choices.map(([value, label]) => ({ value, label }))}
            onChange={(next) => {
              const { [type]: _before, ...others } = views;
              const named = next ? { ...others, [type]: next } : others;
              change({ views: Object.keys(named).length ? named : null }, t("{name} changed", { name }));
            }}
          />
        ) : null}
        <p className="md-field-hint">{where.length > 1 ? t("Shared. It shows in: {where}.", { where: where.join(", ") }) : t("The usual one of these records.")}</p>
        <div className="md-studio-actions">
          <Button size="sm" onClick={() => void studio.act([{ op: "own", item, type }], t("{name} of its own", { name })).then((ok) => ok && onInside(type))}>{t("Change it here only…")}</Button>
          <Button size="sm" variant="quiet" disabled={!shared} onClick={() => onElsewhere(type, shared?.view_id ?? null)}>{t("Everywhere…")}</Button>
        </div>
      </div>
    );
  };
  return (
    <section className="md-studio-lines" aria-label={t("Its lines")}>
      <h3>{t("Its lines")}</h3>
      <SegmentedControl size="sm" label={t("Shown as")} value={modes.length > 1 ? "both" : modes[0]} options={MODES} onChange={show} />
      {(["list", "kanban", "form"] as const).filter((type) => type === "form" || modes.includes(type)).map(row)}
    </section>
  );
}
