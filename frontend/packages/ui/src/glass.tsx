// SPDX-License-Identifier: Apache-2.0
/** The material as components: `GlassPanel` for panels and `Capsule` for the rounded bars that
 * float above the content (ARCHITECTURE §10.1). Both bend the backdrop at their edge where
 * the browser can (`watchRefraction`). */

import { type ComponentPropsWithoutRef, type ElementType, forwardRef, useEffect, useImperativeHandle, useRef } from "react";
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
