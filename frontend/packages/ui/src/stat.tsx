// SPDX-License-Identifier: Apache-2.0
/** Related-record buttons of a form (`StatButton`): an icon, a count and a label, opening
 * the related records; a row of them is a `StatBar` that scrolls sideways on small screens. */

import { t } from "@modora/i18n";
import type { ButtonHTMLAttributes, ComponentType, ReactNode } from "react";
import { cx } from "./cx";
import type { IconProps } from "./icons";

export interface StatButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "children" | "value"> {
  icon?: ComponentType<IconProps>;
  /** The number or value shown large; null while it loads; left out, the button shows its
   * label alone. */
  value?: ReactNode;
  label: string;
  /** Shows a spinner in place of the icon and blocks clicks while an action runs. */
  loading?: boolean;
}

export function StatButton({ icon: Icon, value, label, loading = false, className, disabled, type = "button", ...rest }: StatButtonProps) {
  const waiting = value === null;
  return (
    <button
      type={type}
      className={cx("md-stat", value === undefined && "md-stat-plain", className)}
      disabled={disabled || loading}
      aria-busy={loading || waiting || undefined}
      {...rest}
    >
      {loading ? <span className="md-spinner" aria-hidden="true" /> : Icon ? <Icon size={22} /> : null}
      <span className="md-stat-text">
        {value !== undefined ? <span className="md-stat-value">{waiting ? "–" : value}</span> : null}
        <span className="md-stat-label">{label}</span>
      </span>
    </button>
  );
}

export function StatBar({ children, label = t("Related records"), className }: { children: ReactNode; label?: string; className?: string }) {
  return (
    <div className={cx("md-stat-bar", className)} role="group" aria-label={label}>
      {children}
    </div>
  );
}
