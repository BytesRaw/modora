// SPDX-License-Identifier: Apache-2.0
/**
 * Text on every surface of the client has a contrast of at least 4.5:1 (WCAG AA) in both
 * themes, with clear and with tinted glass (PLAN P16.1). The colours are read from
 * `tokens.css`; a surface with transparency is laid over each backdrop it can sit on and
 * checked as the blend. Glass bars float over the wallpaper; the sun and moon stay below the
 * bars' band, but menus and panels (`glass-float`) are checked over them too.
 */
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, test } from "vitest";

type Rgba = [number, number, number, number];
type Theme = "light" | "dark";

const here = dirname(fileURLToPath(import.meta.url));
const css = readFileSync(join(here, "..", "src", "styles", "tokens.css"), "utf-8");

function hex(value: string): Rgba {
  const match = /^#([0-9a-f]{6})([0-9a-f]{2})?$/i.exec(value.trim());
  if (!match) throw new Error(`not a #rrggbb[aa] colour: ${value}`);
  const n = Number.parseInt(match[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255, match[2] ? Number.parseInt(match[2], 16) / 255 : 1];
}

/** The `light-dark()` tokens of one block of the stylesheet. */
function tokens(block: string): Map<string, Record<Theme, Rgba>> {
  const found = new Map<string, Record<Theme, Rgba>>();
  for (const [, name, light, dark] of block.matchAll(/(--md-[a-z0-9-]+):\s*light-dark\(([^,]+),([^)]+)\)/g)) {
    found.set(name, { light: hex(light), dark: hex(dark) });
  }
  return found;
}

const blocks = css.split(/\n(?=:root|@media)/);
const base = tokens(blocks.find((block) => block.startsWith(":root {")) ?? "");
const tinted = tokens(blocks.find((block) => block.startsWith(':root[data-glass="tinted"]')) ?? "");
const solid = tokens(blocks.find((block) => block.startsWith("@media (prefers-reduced-transparency")) ?? "");

function color(name: string, theme: Theme, glass: Map<string, Record<Theme, Rgba>> = base): Rgba {
  const entry = glass.get(name) ?? base.get(name);
  if (!entry) throw new Error(`tokens.css has no ${name}`);
  return entry[theme];
}

/** `top` laid over `bottom` (both may be transparent; the result is opaque if `bottom` is). */
function over(top: Rgba, bottom: Rgba): Rgba {
  const a = top[3];
  return [0, 1, 2].map((i) => top[i] * a + bottom[i] * (1 - a)).concat(1) as Rgba;
}

function luminance([r, g, b]: Rgba): number {
  const channel = (v: number) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

export function contrast(text: Rgba, background: Rgba): number {
  const fg = over(text, background);
  const [hi, lo] = [luminance(fg), luminance(background)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const WALLPAPER = [
  "--md-sky-1", "--md-sky-2", "--md-sky-3", "--md-hill-1", "--md-hill-2",
  "--md-sea-1", "--md-sea-2", "--md-dune-1", "--md-dune-2", "--md-shore",
];
const BRIGHT = ["--md-sun"];
/** Text colours shown on the common surfaces. */
const TEXT = [
  "--md-text", "--md-muted", "--md-subtle", "--md-primary-strong",
  "--md-danger", "--md-success", "--md-warning",
];
/** Text on glass: labels, crumbs, links and errors in bars and panels. */
const GLASS_TEXT = ["--md-text", "--md-muted", "--md-subtle", "--md-primary-strong", "--md-danger"];

interface Case {
  text: string;
  surface: string;
  ratio: number;
}

function cases(theme: Theme, glass: Map<string, Record<Theme, Rgba>>): Case[] {
  const c = (name: string) => color(name, theme, glass);
  const out: Case[] = [];
  const add = (texts: string[], surface: string, background: Rgba) => {
    for (const text of texts) out.push({ text, surface, ratio: contrast(c(text), background) });
  };
  const paper = (wall: string) => over(c("--md-paper"), c(wall));
  for (const wall of [...WALLPAPER, ...BRIGHT]) {
    const stage = paper(wall);
    add(TEXT, `paper over ${wall}`, stage);
    for (const wash of ["--md-fill", "--md-hover", "--md-accent"]) add(TEXT, `${wash} on paper over ${wall}`, over(c(wash), stage));
    add(["--md-danger"], `danger-bg on paper over ${wall}`, over(c("--md-danger-bg"), stage));
    add(["--md-success"], `success-bg on paper over ${wall}`, over(c("--md-success-bg"), stage));
    add(["--md-warning"], `warning-bg on paper over ${wall}`, over(c("--md-warning-bg"), stage));
    add(GLASS_TEXT, `glass-float over paper over ${wall}`, over(c("--md-glass-float"), stage));
    add(GLASS_TEXT, `glass-float over ${wall}`, over(c("--md-glass-float"), c(wall)));
  }
  for (const wall of WALLPAPER) {
    const bar = over(c("--md-glass-tint"), c(wall));
    add(GLASS_TEXT, `glass over ${wall}`, bar);
    add(GLASS_TEXT, `fill on glass over ${wall}`, over(c("--md-fill"), bar));
    add(["--md-text", "--md-primary-strong"], `accent on glass over ${wall}`, over(c("--md-accent"), bar));
  }
  for (const surface of ["--md-surface", "--md-surface-2"]) {
    add(TEXT, surface, c(surface));
    add(TEXT, `fill on ${surface}`, over(c("--md-fill"), c(surface)));
    add(TEXT, `accent on ${surface}`, over(c("--md-accent"), c(surface)));
  }
  add(["--md-text", "--md-note-text"], "note-bg", c("--md-note-bg"));
  for (const fill of ["--md-primary-fill", "--md-primary-fill-2", "--md-danger-fill", "--md-badge"]) {
    add(["--md-on-primary"], fill, c(fill));
  }
  return out;
}

describe.each(["light", "dark"] as Theme[])("%s theme", (theme) => {
  test.each([
    ["clear glass", base],
    ["tinted glass", tinted],
    ["reduced transparency", solid],
  ])("text has 4.5:1 on every surface, %s", (_label, glass) => {
    const failing = cases(theme, glass)
      .filter((item) => item.ratio < 4.5)
      .map((item) => `${item.text} on ${item.surface}: ${item.ratio.toFixed(2)}`);
    expect(failing).toEqual([]);
  });
});

test("the stylesheet is read", () => {
  expect(base.size).toBeGreaterThan(40);
  expect(tinted.has("--md-glass-tint")).toBe(true);
  expect(solid.has("--md-glass-tint")).toBe(true);
  expect(contrast(hex("#000000"), hex("#ffffff"))).toBeCloseTo(21, 5);
});
