// SPDX-License-Identifier: Apache-2.0
/** Ora's orb: a small glass sphere of colour, turning while Ora works.
 * Decorative (hidden from screen readers): the button or heading around it carries the name. */

import type { CSSProperties } from "react";
import { cx } from "./cx";

export interface OrbProps {
  /** Diameter in pixels. */
  size?: number;
  /** Ora is working: the colours turn faster. */
  busy?: boolean;
  className?: string;
}

export function Orb({ size = 28, busy = false, className }: OrbProps) {
  return (
    <span className={cx("md-orb", busy && "md-orb-busy", className)} style={{ "--md-orb": `${size}px` } as CSSProperties} aria-hidden="true">
      <span className="md-orb-swirl" />
    </span>
  );
}
