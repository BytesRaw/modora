// SPDX-License-Identifier: Apache-2.0
/** Small parts: `Avatar` (picture or initials, with a presence dot), `CountBadge`, `Tag`,
 * `EmptyState` (nothing here yet) and `Skeleton` (loading). */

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
  /** A presence dot: online (green, with the word in the label) or away. */
  presence?: "online" | "away" | null;
  /** Read out instead of hidden (when the avatar is the only sign of the person). */
  labelled?: boolean;
  className?: string;
}

export function Avatar({ name, src, size = 36, presence = null, labelled = false, className }: AvatarProps) {
  const [failed, setFailed] = useState<string | null>(null);
  const style = { "--md-avatar-size": `${size}px`, "--md-avatar-hue": hueOf(name) } as CSSProperties;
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
        <button type="button" className="md-chip-remove" aria-label={removeLabel ?? `Remove ${label}`} onClick={onRemove}>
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

/** Grey shapes where content is loading; announced once as "Loading". */
export function Skeleton({ lines = 3, label = "Loading", className }: { lines?: number; label?: string; className?: string }) {
  return (
    <div className={cx("md-skeleton", className)} role="status" aria-label={label} aria-busy="true">
      {Array.from({ length: lines }, (_, i) => (
        // a fixed pattern of widths, so lines do not all end at the same place
        <span key={i} className="md-skeleton-line" style={{ width: `${[92, 76, 84, 58, 70][i % 5]}%` }} />
      ))}
    </div>
  );
}
