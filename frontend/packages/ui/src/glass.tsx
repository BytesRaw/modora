// SPDX-License-Identifier: Apache-2.0
/** The material as components: `GlassPanel` for panels and `Capsule` for the rounded bars that
 * float above the content (ARCHITECTURE §10.1). Both bend the backdrop at their edge where
 * the browser can (`watchRefraction`). */

import { type ComponentPropsWithoutRef, type ElementType, forwardRef, type ReactNode, useEffect, useImperativeHandle, useRef } from "react";
import { cx } from "./cx";
import { watchRefraction } from "./refraction";

type GlassProps<T extends ElementType> = {
  as?: T;
  /** A denser tint, for layers that hold text: menus, popovers, dialogs, panels. */
  float?: boolean;
  /** Bend the backdrop at the edge (default true; Chromium only). */
  refract?: boolean;
} & ComponentPropsWithoutRef<T>;

function useGlass(ref: React.RefObject<HTMLElement | null>, refract: boolean) {
  useEffect(() => {
    const element = ref.current;
    if (!element || !refract) return;
    return watchRefraction(element);
  }, [ref, refract]);
}

export const GlassPanel = forwardRef(function GlassPanel<T extends ElementType = "div">(
  { as, float = false, refract = true, className, ...rest }: GlassProps<T>,
  forwarded: React.Ref<HTMLElement>,
) {
  const ref = useRef<HTMLElement>(null);
  useImperativeHandle(forwarded, () => ref.current as HTMLElement);
  useGlass(ref, refract);
  const Tag = (as ?? "div") as ElementType;
  return <Tag ref={ref} className={cx("md-glass", float && "md-glass-float", className)} {...rest} />;
}) as <T extends ElementType = "div">(props: GlassProps<T> & { ref?: React.Ref<HTMLElement> }) => React.ReactElement;

export const Capsule = forwardRef(function Capsule<T extends ElementType = "div">(
  { as, float = false, refract = true, className, ...rest }: GlassProps<T>,
  forwarded: React.Ref<HTMLElement>,
) {
  const ref = useRef<HTMLElement>(null);
  useImperativeHandle(forwarded, () => ref.current as HTMLElement);
  useGlass(ref, refract);
  const Tag = (as ?? "div") as ElementType;
  return <Tag ref={ref} className={cx("md-glass md-capsule", float && "md-glass-float", className)} {...rest} />;
}) as <T extends ElementType = "div">(props: GlassProps<T> & { ref?: React.Ref<HTMLElement> }) => React.ReactElement;

export interface HomePanelProps {
  /** The panel's heading, also its accessible name. */
  title: string;
  /** Buttons at the end of the heading. */
  actions?: ReactNode;
  children?: ReactNode;
  className?: string;
}

/** A panel beside the app tiles of the root menu (`registry.homePanels`). */
export function HomePanel({ title, actions, children, className }: HomePanelProps) {
  return (
    <section className={cx("md-home-panel md-glass", className)} aria-label={title}>
      <div className="md-home-panel-head">
        <h2>{title}</h2>
        {actions}
      </div>
      {children}
    </section>
  );
}
