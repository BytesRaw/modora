// SPDX-License-Identifier: Apache-2.0
/** The wallpaper behind the glass: a coast under the sky, drawn in the theme's colours (the
 * `--md-sky-*`, `--md-hill-*`, `--md-sea-*`, `--md-dune-*` tokens), with the sun by day and the
 * moon and stars by night. It is decoration only, hidden from assistive technology. */

import { memo } from "react";

/** Stars at fixed places: a small seeded generator, so every page draws the same sky. */
function stars(count: number): { x: number; y: number; r: number; o: number }[] {
  let seed = 11;
  const next = () => {
    seed = (seed * 48271) % 2147483647;
    return seed / 2147483647;
  };
  return Array.from({ length: count }, () => ({
    x: Math.round(next() * 1600),
    y: Math.round(next() * 420),
    r: Math.round((0.9 + next() * next() * 2.4) * 10) / 10,
    o: Math.round((0.35 + next() * 0.65) * 100) / 100,
  }));
}

const STARS = stars(80);
const fill = (token: string) => ({ fill: `var(${token})` });
const stop = (token: string) => ({ stopColor: `var(${token})` });

export const Wallpaper = memo(function Wallpaper() {
  return (
    <svg
      className="md-wallpaper"
      viewBox="0 0 1600 1000"
      preserveAspectRatio="xMidYMid slice"
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        <linearGradient id="md-wall-sky" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" style={stop("--md-sky-1")} />
          <stop offset="0.36" style={stop("--md-sky-2")} />
          <stop offset="0.64" style={stop("--md-sky-3")} />
        </linearGradient>
        <radialGradient id="md-wall-halo">
          <stop offset="0.3" style={stop("--md-halo")} />
          <stop offset="1" style={{ stopColor: "var(--md-halo)", stopOpacity: 0 }} />
        </radialGradient>
        <linearGradient id="md-wall-sea" x1="0" y1="0" x2="1" y2="0.3">
          <stop offset="0" style={stop("--md-sea-1")} />
          <stop offset="1" style={stop("--md-sea-2")} />
        </linearGradient>
        <linearGradient id="md-wall-dune" x1="0" y1="0" x2="0.7" y2="1">
          <stop offset="0" style={stop("--md-dune-1")} />
          <stop offset="1" style={stop("--md-dune-2")} />
        </linearGradient>
      </defs>
      <rect width="1600" height="1000" fill="url(#md-wall-sky)" />
      <g className="md-wallpaper-stars" fill="#fff">
        {STARS.map((star) => (
          <circle key={`${star.x}-${star.y}`} cx={star.x} cy={star.y} r={star.r} opacity={star.o} />
        ))}
      </g>
      <g style={fill("--md-cloud")}>
        <path d="M300 300h170a30 30 0 0 0 0-60h-10a52 52 0 0 0-96-16 40 40 0 0 0-64 28 24 24 0 0 0 0 48z" />
        <path d="M1260 352h110a22 22 0 0 0 0-44h-6a36 36 0 0 0-68-10 28 28 0 0 0-44 20 17 17 0 0 0 8 34z" />
      </g>
      <g className="md-wallpaper-orbit">
        <circle cx="1180" cy="260" r="320" fill="url(#md-wall-halo)" />
        <circle cx="1180" cy="260" r="112" style={fill("--md-sun")} />
        <g style={fill("--md-crater")}>
          <circle cx="1142" cy="226" r="22" />
          <circle cx="1220" cy="292" r="31" />
          <circle cx="1208" cy="204" r="11" />
          <circle cx="1150" cy="306" r="14" />
        </g>
      </g>
      <path style={fill("--md-hill-1")} d="M0 440c150-90 250-120 390-50s250 70 390-20 270-120 430-6 250 96 390 26v610H0z" />
      <path style={fill("--md-hill-2")} d="M0 548c150-80 310-56 430 6s320 52 510-46 420-70 660 46v446H0z" />
      <path fill="url(#md-wall-sea)" d="M0 616c250-46 510 26 790 8s550-54 810-4v380H0z" />
      <path
        fill="none"
        stroke="#fff"
        strokeOpacity=".45"
        strokeWidth="5"
        strokeLinecap="round"
        d="M160 694q86-15 172 0t172 0M880 684q104-17 208 0t208 0M600 748q66-11 132 0t132 0M1170 764q76-13 152 0"
      />
      <path fill="url(#md-wall-dune)" d="M0 726c170-24 320 44 510 124s430 92 630 50 320-96 460-88v188H0z" />
      <path style={fill("--md-shore")} d="M0 866c210-32 370 36 550 86 120 32 210 40 300 48H0z" />
    </svg>
  );
});
