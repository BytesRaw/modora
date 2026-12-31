// SPDX-License-Identifier: Apache-2.0
/** Small parts: `Avatar` (picture or initials, with a presence dot), `CountBadge`, `Tag`,
 * `EmptyState` (nothing here yet), and for loading `Skeleton` (lines of text),
 * `SkeletonRows` (rows of a table) and `ViewSkeleton` (the shape of a whole view). */

import { t } from "@modora/i18n";
import { type ComponentType, type CSSProperties, type ReactNode, useState } from "react";
import { cx } from "./cx";
import { CloseIcon, type IconProps } from "./icons";
import { type Tone, tone as toneOf } from "./status";

/** A stable hue (0–359) per name, so a person or an app keeps its colour. */
export function hueOf(name: string): number {
  let hash = 0;
  for (const char of name) hash = (hash * 31 + (char.codePointAt(0) ?? 0)) % 360;
  return hash;
}

export function initialsOf(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (!words.length) return "?";
  const letters = words.length > 1 ? [words[0][0], words[words.length - 1][0]] : [words[0].slice(0, 2)];
  return letters.join("").toUpperCase();
}

export interface AvatarProps {
  name: string;
  /** A picture; the initials show while it loads or when it fails. */
  src?: string | null;
  size?: number;
  /** Take the colour of another name: a branch has that of its company. */
  hueOfName?: string;
  /** A presence dot: online (green, with the word in the label) or away. */
  presence?: "online" | "away" | null;
  /** Read out instead of hidden (when the avatar is the only sign of the person). */
  labelled?: boolean;
  className?: string;
}

export function Avatar({ name, src, size = 36, hueOfName = name, presence = null, labelled = false, className }: AvatarProps) {
  const [failed, setFailed] = useState<string | null>(null);
  const style = { "--md-avatar-size": `${size}px`, "--md-avatar-hue": hueOf(hueOfName) } as CSSProperties;
  const label = presence ? `${name} (${presence})` : name;
  return (
    <span
      className={cx("md-face", presence && `md-presence-${presence}`, className)}
      style={style}
      role={labelled ? "img" : undefined}
      aria-label={labelled ? label : undefined}
      aria-hidden={labelled ? undefined : true}
    >
      {src && failed !== src ? (
        <img src={src} alt="" onError={() => setFailed(src)} />
      ) : (
        <span className="md-face-initials">{initialsOf(name)}</span>
      )}
    </span>
  );
}

/** A counter on a button or a tab: unread items, a total. Hidden when zero unless `zero`. */
export function CountBadge({ count, label, zero = false, className }: { count: number; label?: string; zero?: boolean; className?: string }) {
  if (!count && !zero) return null;
  return (
    <span className={cx("md-counter", className)} aria-label={label}>
      {count > 99 ? "99+" : count}
    </span>
  );
}

export interface TagProps {
  label: string;
  tone?: Tone | number;
  /** Shows a remove button with this accessible name. */
  onRemove?: () => void;
  removeLabel?: string;
  className?: string;
}

export function Tag({ label, tone = "grey", onRemove, removeLabel, className }: TagProps) {
  return (
    <span className={cx("md-chip", `md-tone-${toneOf(tone)}`, className)}>
      <span className="md-chip-text">{label}</span>
      {onRemove ? (
        <button type="button" className="md-chip-remove" aria-label={removeLabel ?? t("Remove {label}", { label })} onClick={onRemove}>
          <CloseIcon size={13} />
        </button>
      ) : null}
    </span>
  );
}

export function EmptyState({
  icon: Icon,
  title,
  children,
  action,
  className,
}: {
  icon?: ComponentType<IconProps>;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cx("md-empty-state", className)} role="status">
      {Icon ? (
        <span className="md-empty-icon" aria-hidden="true">
          <Icon size={28} />
        </span>
      ) : null}
      <p className="md-empty-title">{title}</p>
      {children ? <div className="md-empty-text">{children}</div> : null}
      {action ? <div className="md-empty-action">{action}</div> : null}
    </div>
  );
}

/** A fixed pattern of widths (%), so shapes do not all end at the same place. */
const WIDTHS = [92, 76, 84, 58, 70, 64, 88, 52];
const width = (i: number, scale = 1) => ({ width: `${Math.round(WIDTHS[i % WIDTHS.length] * scale)}%` });

/** One shimmering shape. */
function Bone({ className, style }: { className?: string; style?: CSSProperties }) {
  return <span className={cx("md-skeleton-line", className)} style={style} />;
}

/** Grey shapes where content is loading; announced once as "Loading". Skeletons fade in after
 * a moment, so a quick load shows nothing at all. */
export function Skeleton({ lines = 3, label = t("Loading"), className }: { lines?: number; label?: string; className?: string }) {
  return (
    <div className={cx("md-skeleton", className)} role="status" aria-label={label} aria-busy="true">
      {Array.from({ length: lines }, (_, i) => (
        <Bone key={i} style={width(i)} />
      ))}
    </div>
  );
}

/** Rows of a table while its records load: `<tbody>` content, one shape per column, under the
 * real column headers. */
export function SkeletonRows({ rows = 8, columns, leading = true }: { rows?: number; columns: number; leading?: boolean }) {
  return (
    <>
      {Array.from({ length: rows }, (_, row) => (
        <tr key={row} className="md-skeleton-row" aria-hidden="true">
          {leading ? (
            <td className="md-skeleton-cell">
              <span className="md-skeleton-dot" />
            </td>
          ) : null}
          {Array.from({ length: columns }, (_, col) => (
            <td key={col} className="md-skeleton-cell">
              <Bone style={width(row + col * 3, col === 0 ? 1 : 0.7)} />
            </td>
          ))}
        </tr>
      ))}
    </>
  );
}

/** Kanban cards while their records load. */
export function SkeletonCards({ count = 6 }: { count?: number }) {
  return (
    <>
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="md-skeleton-card" aria-hidden="true">
          <Bone style={width(i, 0.9)} />
          <Bone style={width(i + 3, 0.6)} />
          <Bone className="md-skeleton-small" style={width(i + 5, 0.4)} />
        </div>
      ))}
    </>
  );
}

/** The shape of a view while it loads: the list (a bar and rows), the form (a sheet with a
 * title and pairs of label and value) or the kanban (columns of cards). */
export function ViewSkeleton({ kind = "list", label = t("Loading"), className }: { kind?: "list" | "form" | "kanban" | string; label?: string; className?: string }) {
  const shape = kind === "form" || kind === "kanban" ? kind : "list";
  return (
    <div className={cx("md-skeleton-view", `md-skeleton-${shape}`, className)} role="status" aria-label={label} aria-busy="true">
      <div aria-hidden="true" className="md-skeleton-frame">
        {shape === "form" ? (
          <div className="md-skeleton-sheet">
            <Bone className="md-skeleton-title" />
            <div className="md-skeleton-groups">
              {[0, 1].map((group) => (
                <div key={group} className="md-skeleton-group">
                  {Array.from({ length: 5 }, (_, i) => (
                    <div key={i} className="md-skeleton-pair">
                      <Bone className="md-skeleton-label" style={width(i + group, 0.6)} />
                      <Bone className="md-skeleton-value" style={width(i * 2 + group, 0.9)} />
                    </div>
                  ))}
                </div>
              ))}
            </div>
          </div>
        ) : (
          <>
            <div className="md-skeleton-bar">
              <Bone className="md-skeleton-pill" />
              <Bone className="md-skeleton-chip" />
              <Bone className="md-skeleton-chip" />
              <span className="md-skeleton-gap" />
              <Bone className="md-skeleton-chip" />
            </div>
            {shape === "kanban" ? (
              <div className="md-skeleton-cards">
                <SkeletonCards count={8} />
              </div>
            ) : (
              <table className="md-table md-skeleton-table">
                <tbody>
                  <SkeletonRows columns={5} />
                </tbody>
              </table>
            )}
          </>
        )}
      </div>
    </div>
  );
}
