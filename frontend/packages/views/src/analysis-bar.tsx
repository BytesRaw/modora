// SPDX-License-Identifier: Apache-2.0
/** The controls above a pivot or graph: the measures shown and the groupings of each axis. */

import type { Fields } from "@modora/core";
import { Button, ChevronDownIcon, cx, Dialog, Menu, type MenuEntry, PlusIcon, SettingsIcon, usePhone } from "@modora/ui";
import { type ReactNode, useEffect, useRef, useState } from "react";
import type { Measure } from "./analysis";
import { labelled } from "./custom-filter";
import { defaultSpec, isDate, PERIODS, specLabel } from "./groups";

export interface AnalysisProps {
  model: string;
  arch: import("@modora/core").ArchNode;
  fields: Fields;
  domain: unknown[];
  context: Record<string, unknown>;
  /** The groupings of the search: they take the place of the view's own. */
  groupBy: string[];
  /** The action's name, for files. */
  title: string;
  /** Show the records behind a number: conditions on top of the search, and their name. */
  onDrill: (conditions: unknown[], label: string) => void;
}

export function MeasureMenu({ available, chosen, onChange, single = false }: { available: Measure[]; chosen: string[]; onChange: (keys: string[]) => void; single?: boolean }) {
  const entries: MenuEntry[] = single
    ? [{ type: "radio", value: chosen[0] ?? "", options: available.map(({ key, label }) => ({ value: key, label })), onChange: (key) => onChange([key]) }]
    : available.map(({ key, label }) => ({
        type: "check",
        label,
        checked: chosen.includes(key),
        disabled: chosen.length === 1 && chosen[0] === key,
        onChange: (checked) => onChange(checked ? available.filter((one) => one.key === key || chosen.includes(one.key)).map((one) => one.key) : chosen.filter((one) => one !== key)),
      }));
  const name = single ? (available.find((one) => one.key === chosen[0])?.label ?? "Measure") : "Measures";
  return (
    <Menu
      align="start"
      label="Measures"
      entries={entries}
      trigger={
        <Button aria-haspopup="menu" className="md-analysis-menu">
          {name} <ChevronDownIcon size={16} />
        </Button>
      }
    />
  );
}

/** The groupings of one axis: a chip for each (its period, its place, away with it), and a
 * plus that adds a field. */
export function GroupingChips({
  label,
  specs,
  used,
  fields,
  onChange,
  onMove,
  moveLabel,
  most = 6,
}: {
  label: string;
  specs: string[];
  /** Every grouping of the view: a field groups once (a date once per period). */
  used: string[];
  fields: Fields;
  onChange: (specs: string[]) => void;
  /** Move a grouping to the other axis. */
  onMove?: (spec: string) => void;
  moveLabel?: string;
  most?: number;
}): ReactNode {
  const free = labelled(fields, (name, field) => field.groupable && name !== "id" && (isDate(field) ? PERIODS.some(({ value }) => !used.includes(`${name}:${value}`)) : !used.includes(name)));
  const firstFree = (name: string) => {
    const spec = defaultSpec(fields, name);
    return used.includes(spec) ? `${name}:${PERIODS.find(({ value }) => !used.includes(`${name}:${value}`))?.value}` : spec;
  };
  return (
    <div className="md-axis" role="group" aria-label={label}>
      <span className="md-axis-label">{label}</span>
      {specs.map((spec, at) => {
        const [name, period] = spec.split(":");
        const entries: MenuEntry[] = [];
        if (period) {
          entries.push(
            {
              type: "radio",
              label: "Period",
              value: period,
              options: PERIODS.filter(({ value }) => value === period || !used.includes(`${name}:${value}`)),
              onChange: (value) => onChange(specs.map((one) => (one === spec ? `${name}:${value}` : one))),
            },
            { type: "separator" },
          );
        }
        if (at > 0) entries.push({ label: "Move outwards", onSelect: () => onChange([...specs.slice(0, at - 1), spec, specs[at - 1], ...specs.slice(at + 1)]) });
        if (onMove && moveLabel) entries.push({ label: moveLabel, onSelect: () => onMove(spec) });
        entries.push({ label: "Remove", onSelect: () => onChange(specs.filter((one) => one !== spec)) });
        return (
          <Menu
            key={spec}
            align="start"
            label={specLabel(fields, spec)}
            entries={entries}
            trigger={
              <button type="button" className="md-axis-chip" aria-haspopup="menu">
                {specLabel(fields, spec)} <ChevronDownIcon size={14} />
              </button>
            }
          />
        );
      })}
      {specs.length < most && free.length ? (
        <Menu
          align="start"
          label={`Add to ${label.toLowerCase()}`}
          className="md-axis-fields"
          entries={free.map(({ value, label: text }) => ({ label: text, onSelect: () => onChange([...specs, firstFree(value)]) }))}
          trigger={
            <button type="button" className="md-axis-add" aria-haspopup="menu" aria-label={`Add to ${label.toLowerCase()}`} title={`Add to ${label.toLowerCase()}`}>
              <PlusIcon size={16} />
            </button>
          }
        />
      ) : null}
    </div>
  );
}

/** The measures and groupings above a pivot or a graph; on a phone behind a button, in a sheet. */
export function AnalysisBar({ children }: { children: ReactNode }) {
  if (!usePhone()) return <div className="md-analysis-bar">{children}</div>;
  return (
    <div className="md-analysis-bar">
      <Dialog
        variant="bottom"
        title="Measures and groups"
        trigger={
          <Button className="md-analysis-menu" icon={SettingsIcon}>
            Measures and groups
          </Button>
        }
      >
        <div className="md-analysis-bar md-analysis-sheet">{children}</div>
      </Dialog>
    </div>
  );
}

/** A table that may be wider than its place: its first column stays while the others scroll,
 * and while some are out of sight the edge fades and a line says how many there are. */
export function WideTable({ className, children, unit = "columns" }: { className?: string; children: ReactNode; unit?: string }) {
  const frame = useRef<HTMLDivElement>(null);
  const [seen, setSeen] = useState<{ first: number; last: number; of: number } | null>(null);
  const phone = usePhone();
  useEffect(() => {
    const element = frame.current;
    if (!element || !phone || typeof ResizeObserver === "undefined") return setSeen(null);
    const measure = () => {
      const heads = [...(element.querySelector("thead tr:last-child")?.children ?? [])].slice(1) as HTMLElement[];
      const fixed = (element.querySelector("tbody th, tbody td") as HTMLElement | null)?.offsetWidth ?? 0;
      if (element.scrollWidth <= element.clientWidth + 1 || !heads.length) return setSeen(null);
      const [from, to] = [element.scrollLeft + fixed, element.scrollLeft + element.clientWidth];
      // a column counts once half of it shows
      const shown = heads.flatMap((head, i) => (head.offsetLeft + head.offsetWidth / 2 >= from && head.offsetLeft + head.offsetWidth / 2 <= to ? [i + 1] : []));
      const next = { first: shown[0] ?? 1, last: shown.at(-1) ?? 1, of: heads.length };
      setSeen((before) => (before && before.first === next.first && before.last === next.last && before.of === next.of ? before : next));
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    if (element.firstElementChild) observer.observe(element.firstElementChild);
    element.addEventListener("scroll", measure, { passive: true });
    return () => {
      observer.disconnect();
      element.removeEventListener("scroll", measure);
    };
  }, [phone]);
  return (
    <>
      {/* a keyboard scrolls it too */}
      <div ref={frame} className={cx(className, "md-wide")} data-more={(seen && seen.last < seen.of) || undefined} tabIndex={seen ? 0 : undefined} role={seen ? "region" : undefined} aria-label={seen ? "Table, scrolls sideways" : undefined}>
        {children}
      </div>
      {seen ? (
        <p className="md-wide-hint">
          {seen.first === seen.last ? `${unit[0].toUpperCase()}${unit.slice(1, -1)} ${seen.first}` : `${unit[0].toUpperCase()}${unit.slice(1)} ${seen.first}–${seen.last}`} of {seen.of} · swipe for more
        </p>
      ) : null}
    </>
  );
}
