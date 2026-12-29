// SPDX-License-Identifier: Apache-2.0
/** A state as a coloured pill (`StatusPill`), the steps of a record (`StatusSteps`) and a
 * rating (`Stars`). Colour is never the only signal: pills carry their text, steps their
 * names and a check, stars their number. */

import { lineKey, t } from "@modora/i18n";
import { type KeyboardEvent, useRef } from "react";
import { cx } from "./cx";
import { CheckIcon, ChevronDownIcon, StarIcon } from "./icons";
import { usePhone } from "./media";
import { Menu } from "./overlay";
import { moveIndex } from "./segmented";

/** Named colours of pills, tags and activity kinds; a number picks one by index. */
export const TONES = ["grey", "blue", "teal", "green", "amber", "orange", "red", "violet", "pink", "indigo"] as const;
export type Tone = (typeof TONES)[number];

export function tone(value: Tone | number | string | null | undefined): Tone {
  if (typeof value === "number") return TONES[((value % TONES.length) + TONES.length) % TONES.length];
  return (TONES as readonly string[]).includes(String(value)) ? (value as Tone) : "grey";
}

/** A tone for a selection key by its usual meaning (`draft` grey, `done` green, …). */
export function toneForState(key: string): Tone {
  const k = key.toLowerCase();
  if (/cancel|lost|refus|reject|block|fail|error|overdue/.test(k)) return "red";
  if (/done|paid|won|valid|approved|posted|complete|success|sent/.test(k)) return "green";
  if (/confirm|open|progress|sale|active|running|ready/.test(k)) return "blue";
  if (/wait|pending|hold|review|warn/.test(k)) return "amber";
  return "grey";
}

export function StatusPill({ label, tone: colour = "grey", className }: { label: string; tone?: Tone; className?: string }) {
  return (
    <span className={cx("md-status", `md-tone-${colour}`, className)}>
      <span className="md-status-dot" aria-hidden="true" />
      {label}
    </span>
  );
}

export interface Step {
  value: string;
  label: string;
  disabled?: boolean;
}

export interface StatusStepsProps {
  label: string;
  steps: Step[];
  value: string | null;
  /** Lets the user pick a step (a clickable status bar); otherwise the steps only show. */
  onChange?: (value: string) => void;
  disabled?: boolean;
}

/** The steps of a record: those before the current one are done (a check), the current one
 * is marked and named as current for screen readers. On a phone the current step, and the others
 * in a menu when they can be picked. */
export function StatusSteps({ label, steps, value, onChange, disabled = false }: StatusStepsProps) {
  const current = steps.findIndex((step) => step.value === value);
  const list = useRef<HTMLOListElement>(null);
  const phone = usePhone();
  if (phone) {
    const pill = <StatusPill label={steps[current]?.label ?? t("None")} tone={current < 0 ? "grey" : "indigo"} />;
    if (!onChange) return <span className="md-step-now" role="group" aria-label={label}>{pill}</span>;
    return (
      <Menu
        label={label}
        align="start"
        trigger={
          <button type="button" className="md-step-now md-step-pick" aria-label={`${label}: ${steps[current]?.label ?? "none"}`} disabled={disabled}>
            {pill}
            <ChevronDownIcon size={18} />
          </button>
        }
        entries={[{ type: "radio", value: value ?? "", options: steps.filter((step) => !step.disabled).map((step) => ({ value: step.value, label: step.label })), onChange }]}
      />
    );
  }
  const onKeyDown = (event: KeyboardEvent) => {
    if (!onChange) return;
    const focused = steps.findIndex((step) => step.value === (document.activeElement as HTMLElement)?.dataset.step);
    const next = moveIndex(event.key, Math.max(0, focused), steps);
    if (next === null) return;
    event.preventDefault();
    list.current?.querySelectorAll<HTMLButtonElement>("button")[next]?.focus();
  };
  return (
    <ol ref={list} className="md-steps" aria-label={label} onKeyDown={onKeyDown}>
      {steps.map((step, i) => {
        const state = i < current ? "done" : i === current ? "current" : "todo";
        const inner = (
          <>
            <span className="md-step-mark" aria-hidden="true">
              {state === "done" ? <CheckIcon size={12} /> : null}
            </span>
            <span className="md-step-label">{step.label}</span>
          </>
        );
        return (
          <li key={step.value} className="md-step" data-state={state} aria-current={state === "current" ? "step" : undefined}>
            {onChange ? (
              <button
                type="button"
                data-step={step.value}
                disabled={disabled}
                tabIndex={i === Math.max(0, current) ? 0 : -1}
                onClick={() => onChange(step.value)}
              >
                {inner}
              </button>
            ) : (
              <span>{inner}</span>
            )}
          </li>
        );
      })}
    </ol>
  );
}

export interface StarsProps {
  label: string;
  /** How many stars are lit (0 … max). */
  value: number;
  max?: number;
  onChange?: (value: number) => void;
  disabled?: boolean;
}

/** A rating as stars, a radio group: clicking the lit last star clears it; arrow keys move. */
export function Stars({ label, value, max = 3, onChange, disabled = false }: StarsProps) {
  const group = useRef<HTMLSpanElement>(null);
  const readonly = !onChange || disabled;
  const items = Array.from({ length: max }, (_, i) => i + 1);
  const onKeyDown = (event: KeyboardEvent) => {
    if (readonly) return;
    let next: number | null = null;
    const key = lineKey(event.key);
    if (key === "ArrowRight" || key === "ArrowUp") next = Math.min(max, value + 1);
    else if (key === "ArrowLeft" || key === "ArrowDown") next = Math.max(0, value - 1);
    else if (key === "Home") next = 0;
    else if (key === "End") next = max;
    if (next === null) return;
    event.preventDefault();
    onChange?.(next);
    group.current?.querySelectorAll<HTMLButtonElement>("button")[Math.max(0, next - 1)]?.focus();
  };
  return (
    <span
      ref={group}
      className="md-stars"
      role="radiogroup"
      aria-label={label}
      aria-readonly={readonly || undefined}
      onKeyDown={onKeyDown}
    >
      {items.map((n) => (
        <button
          key={n}
          type="button"
          role="radio"
          aria-checked={n === value}
          aria-label={t("{n} of {max}", { n, max })}
          tabIndex={readonly ? -1 : n === Math.max(1, value) ? 0 : -1}
          disabled={readonly}
          className={cx("md-starbtn", n <= value && "md-starbtn-on")}
          onClick={(event) => {
            event.stopPropagation();
            onChange?.(n === value ? 0 : n);
          }}
        >
          <StarIcon size={21} />
        </button>
      ))}
    </span>
  );
}
