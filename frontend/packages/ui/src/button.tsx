// SPDX-License-Identifier: Apache-2.0
/** Buttons: main (`primary`), plain and danger; and `IconButton`, an icon whose label opens
 * up beside it on hover, focus or when pressed (`expand`), and always shows on touch
 * screens when `expand="touch"` (ARCHITECTURE §10.1). Every button is at least 44 px. */

import { type ButtonHTMLAttributes, type ComponentType, forwardRef, type ReactNode, useLayoutEffect, useRef } from "react";
import { cx } from "./cx";
import type { IconProps } from "./icons";

export type ButtonVariant = "primary" | "plain" | "danger" | "quiet" | "link";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: "md" | "sm";
  icon?: ComponentType<IconProps>;
  /** Shows a spinner and blocks clicks while an action runs. */
  loading?: boolean;
  block?: boolean;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "plain", size = "md", icon: Icon, loading = false, block = false, className, children, disabled, type = "button", ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      className={cx("md-btn", `md-btn-${variant}`, size === "sm" && "md-btn-sm", block && "md-btn-block", className)}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      {...rest}
    >
      {loading ? <span className="md-spinner" aria-hidden="true" /> : Icon ? <Icon /> : null}
      {children}
    </button>
  );
});

export interface IconButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "children"> {
  icon: ComponentType<IconProps>;
  /** The accessible name, shown as text when the button opens up. */
  label: string;
  /** `hover`: the label opens up on hover and focus (and when pressed); `always`: always
   * shown; `never`: only the icon (the label is the accessible name and the tooltip). */
  expand?: "never" | "hover" | "always";
  /** A toggle: `aria-pressed`, and the label stays open while pressed. */
  pressed?: boolean;
  badge?: ReactNode;
  tone?: "plain" | "primary" | "danger";
}

export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { icon: Icon, label, expand = "never", pressed, badge, tone = "plain", className, type = "button", title, ...rest },
  ref,
) {
  const text = useRef<HTMLSpanElement>(null);
  // the width the label opens to: measured once rendered, so the opening can be animated
  useLayoutEffect(() => {
    const span = text.current;
    if (!span || expand === "never") return;
    const inner = span.firstElementChild as HTMLElement | null;
    if (inner) span.style.setProperty("--md-label-w", `${Math.ceil(inner.scrollWidth) + 7}px`);
  }, [label, expand]);
  return (
    <button
      ref={ref}
      type={type}
      className={cx("md-icon-btn", `md-icon-btn-${tone}`, expand !== "never" && `md-expand-${expand}`, className)}
      aria-label={expand === "always" ? undefined : label}
      aria-pressed={pressed}
      title={title ?? (expand === "never" ? label : undefined)}
      {...rest}
    >
      <Icon />
      {expand !== "never" ? (
        <span className="md-icon-btn-label" ref={text}>
          <span>{label}</span>
        </span>
      ) : null}
      {badge !== undefined && badge !== null && badge !== false ? <span className="md-icon-btn-badge">{badge}</span> : null}
    </button>
  );
});
