// SPDX-License-Identifier: Apache-2.0
/** Which columns a list shows: those of its view, as the user chose them (`optional` columns
 * start hidden or shown). The choice is the user's, kept on the server per view. */

import { t } from "@modora/i18n";
import { type ArchNode, type Fields, useUserSetting } from "@modora/core";
import { Button, Checkbox, ColumnsIcon, Dialog, Menu } from "@modora/ui";

/** What the user changed: only the differences, so a column added to the view later shows. */
export interface ColumnChoice {
  show?: string[];
  hide?: string[];
}

/** The columns shown: the view's, without those hidden by it or by the user. The first one
 * always shows: it is what a row is recognised by. */
export function chosenColumns(columns: ArchNode[], choice: ColumnChoice): ArchNode[] {
  const first = columns.find((node) => node.attrs.widget !== "handle");
  return columns.filter((node) => {
    const name = node.attrs.name as string;
    if (node === first || node.attrs.widget === "handle") return true;
    if (choice.hide?.includes(name)) return false;
    return node.attrs.optional !== "hide" || Boolean(choice.show?.includes(name));
  });
}

/** The choice after showing or hiding a column. */
export function toggleColumn(node: ArchNode, choice: ColumnChoice, shown: boolean): ColumnChoice {
  const name = node.attrs.name as string;
  const without = (names: string[] = []) => names.filter((one) => one !== name);
  const starts = node.attrs.optional !== "hide";
  return {
    show: shown && !starts ? [...without(choice.show), name] : without(choice.show),
    hide: !shown && starts ? [...without(choice.hide), name] : without(choice.hide),
  };
}

export function useColumnChoice(model: string, viewId: number | null | undefined) {
  return useUserSetting<ColumnChoice>(`columns:${model}:${viewId ?? 0}`, {});
}

/** The same choice on a phone, in a sheet the list's menu opens. */
export function ColumnSheet({ columns, fields, choice, onChange, onClose }: { columns: ArchNode[]; fields: Fields; choice: ColumnChoice; onChange: (choice: ColumnChoice | null) => void; onClose: () => void }) {
  const offered = columns.filter((node) => node.attrs.widget !== "handle").slice(1);
  const shown = new Set(chosenColumns(columns, choice).map((node) => node.attrs.name as string));
  const changed = Boolean(choice.show?.length || choice.hide?.length);
  return (
    <Dialog
      open
      onOpenChange={(open) => !open && onClose()}
      variant="bottom"
      title={t("Columns")}
      description={t("A card shows the first four that have a value.")}
      actions={changed ? <Button onClick={() => onChange(null)}>{t("Back to the usual columns")}</Button> : undefined}
    >
      <div className="md-choice-list">
        {offered.map((node) => {
          const name = node.attrs.name as string;
          return <Checkbox key={name} label={node.attrs.string ?? fields[name]?.string ?? name} checked={shown.has(name)} onChange={(checked) => onChange(toggleColumn(node, choice, checked))} />;
        })}
      </div>
    </Dialog>
  );
}

export function ColumnChooser({ columns, fields, choice, onChange }: { columns: ArchNode[]; fields: Fields; choice: ColumnChoice; onChange: (choice: ColumnChoice | null) => void }) {
  const offered = columns.filter((node) => node.attrs.widget !== "handle").slice(1);
  if (!offered.length) return null;
  const shown = new Set(chosenColumns(columns, choice).map((node) => node.attrs.name as string));
  return (
    <Menu
      label={t("Columns")}
      trigger={
        <button type="button" className="md-icon-button md-column-chooser" aria-label={t("Columns")} title={t("Choose the columns")}>
          <ColumnsIcon />
        </button>
      }
      entries={[
        { type: "label", label: t("Columns") },
        ...offered.map((node) => {
          const name = node.attrs.name as string;
          return {
            type: "check" as const,
            label: node.attrs.string ?? fields[name]?.string ?? name,
            checked: shown.has(name),
            onChange: (checked: boolean) => onChange(toggleColumn(node, choice, checked)),
          };
        }),
        ...(choice.show?.length || choice.hide?.length ? [{ type: "separator" as const }, { label: t("Back to the usual columns"), onSelect: () => onChange(null) }] : []),
      ]}
    />
  );
}
