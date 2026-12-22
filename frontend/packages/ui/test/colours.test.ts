// SPDX-License-Identifier: Apache-2.0
/**
 * Colours belong to the component library (PLAN P16.12): outside `packages/ui` no source file
 * writes a colour value (hex, `rgb()`, `hsl()`, `oklch()`, `light-dark()`, a named colour) or
 * sets a colour property in an inline style, and a stylesheet there may name colours only
 * through the `--md-*` tokens. Themes, glass and contrast then stay in one place.
 */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "vitest";

const root = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const sources = ["apps/web/src", "packages/core/src", "packages/expr/src", "packages/fields/src", "packages/views/src", "packages/charts/src"];

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return files(path);
    return /\.(tsx?|css)$/.test(name) && !name.endsWith(".d.ts") ? [path] : [];
  });
}

const LITERAL = /#[0-9a-f]{3,8}\b(?![\w-])|\b(?:rgba?|hsla?|oklch|oklab|lab|lch|light-dark)\(/i;
const NAMED = /\b(?:red|green|blue|black|white|gray|grey|orange|yellow|purple|pink|brown|navy|teal)\b/;
const PROPERTY = /^\s*(?:color|background(?:-color)?|fill|stroke|border(?:-[a-z]+)*-color|outline-color|box-shadow|caret-color|accent-color)\s*:\s*(.+?);?\s*$/;
const INLINE = /style=\{\{[^}]*\b(?:color|background|backgroundColor|fill|stroke|borderColor|boxShadow)\s*:/;

function strip(text: string): string {
  // comments say what a colour is for; only code counts
  return text.replace(/\/\*[\s\S]*?\*\//g, (block) => block.replace(/[^\n]/g, " ")).replace(/(^|[^:"'`])\/\/.*$/gm, "$1");
}

test("no file outside the component library sets a colour", () => {
  const problems: string[] = [];
  for (const dir of sources) {
    for (const path of files(join(root, dir))) {
      const name = relative(root, path);
      strip(readFileSync(path, "utf-8"))
        .split("\n")
        .forEach((line, i) => {
          const where = `${name}:${i + 1}: ${line.trim()}`;
          if (LITERAL.test(line)) problems.push(where);
          else if (INLINE.test(line)) problems.push(where);
          else if (path.endsWith(".css")) {
            const value = PROPERTY.exec(line)?.[1];
            if (value && (NAMED.test(value) || !/^(?:var\(--md-[\w-]+\)|inherit|currentColor|transparent|none|0)$/.test(value))) problems.push(where);
          }
        });
    }
  }
  expect(problems).toEqual([]);
});

test("the check finds colours", () => {
  expect(LITERAL.test("fill: #f5b400;")).toBe(true);
  expect(LITERAL.test("color: rgb(0 0 0)")).toBe(true);
  expect(INLINE.test("<span style={{ color: tone }} />")).toBe(true);
  expect(PROPERTY.exec("  background: var(--md-surface);")?.[1]).toBe("var(--md-surface)");
  expect(LITERAL.test("const id = `#${key}`;")).toBe(false);
});
