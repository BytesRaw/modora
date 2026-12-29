// SPDX-License-Identifier: Apache-2.0
/**
 * Texts of the client that people read must go through `t()`, `plural()` or `rich()` of
 * `@modora/i18n`, or they stay English in every language.
 *
 *     node tools/texts.mjs            list those that do not (exit code 1 when there are any)
 *     node tools/texts.mjs --fix      wrap them; look at the result
 *
 * It reads the syntax tree: text between tags, attributes that are shown, and strings that look
 * like a sentence or a label. A string that only looks like one gets `// not shown` on its line
 * or the line above.
 */
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join, relative } from "node:path";
import ts from "typescript";

const ROOT = new URL("..", import.meta.url).pathname;
const FOLDERS = ["packages", "apps/web/src"];
const SKIPPED = /node_modules|\/test\/|\/gallery\/|\.d\.ts$|\.test\.|packages\/(i18n|expr)\/|\/sw\.js|\/shims\//;
/** Attributes whose value is never shown. */
const SILENT = /^(className|class|key|id|name|type|role|style|d|viewBox|fill|stroke.*|href|src|rel|target|method|action|variant|tone|size|side|align|kind|icon|mode|as|autoComplete|inputMode|pattern|accept|htmlFor|value|data-.*|aria-(keyshortcuts|live|hasp.*|current|controls|labelledby|describedby|orientation|modal|expanded|hidden|pressed|selected|autocomplete|relevant|atomic|activedescendant|invalid|sort)|enterKeyHint|spellCheck|dir|lang|transform|points|preserveAspectRatio|textAnchor|dominantBaseline|gradient.*|offset|stopColor|filter|mask|clip.*|result|in|in2|operator|values|loading|decoding|crossOrigin|referrerPolicy|sandbox|allow|slot|part|widget|cursor|xmlns|ref|scope|tag|look|shape|layout|verb|place|placement|width|height|x|y|r|cx|cy|rx|ry|font.*|channel|model|field)$/;
/** Functions whose string arguments are names or keys. */
const TECHNICAL = /^(t|plural|rich|call|rpc|jsonRequest|jsonBody|fetch|cx|querySelector|querySelectorAll|closest|matches|getItem|setItem|removeItem|addEventListener|removeEventListener|dispatchEvent|matchMedia|getAttribute|setAttribute|removeAttribute|hasAttribute|getPropertyValue|setProperty|add|remove|toggle|contains|createElement|createElementNS|getContext|includes|startsWith|endsWith|indexOf|split|join|replace|replaceAll|test|exec|RegExp|URL|URLSearchParams|get|set|has|delete|append|Intl|NumberFormat|DateTimeFormat|console|warn|error|info|debug|log|reportClientError|report|Event|CustomEvent|MessageEvent|KeyboardEvent|importModule|require|execCommand|toLocaleString|toLocaleDateString|toLocaleTimeString|navigate|on|emit|off|send|subscribe|Symbol|lazy|import|postMessage|getEntriesByType|canPlayType|isTypeSupported|query)$/;
const LETTERS = /\p{L}{2,}/u;

function* files(folder) {
  for (const entry of readdirSync(folder, { withFileTypes: true })) {
    const path = join(folder, entry.name);
    if (SKIPPED.test(path)) continue;
    if (entry.isDirectory()) yield* files(path);
    else if (/\.tsx?$/.test(entry.name)) yield path;
  }
}

/** Whether a string looks like something people read. */
function readable(text) {
  if (!LETTERS.test(text)) return false;
  if (/^(https?:|\/|#|\.|@|data:|image\/|text\/|application\/)/.test(text)) return false;
  if (/^(Alt|Control|Meta|Shift)\+|^cubic-bezier|^(not )?i?like$|^not in$|^[a-z]+(,[a-z]+)+$|^[a-z]{2}-[A-Z]{2}$/.test(text)) return false;
  if (/^[\w-]*(md-|modora)[\w-]*/.test(text)) return false;
  if (/^\p{Lu}\p{Ll}+(…|\.|\?|!|:)?$/u.test(text)) return true; // "Save", "More…"
  if (/^\p{Lu}?[\p{L}'’]+([ ,:;-]+[\p{L}\p{N}'’(){}"“”%&/+.…-]+)+[.?!…:]?\)?$/u.test(text)) return !/^[a-z-]+( [a-z-]+)*$/.test(text) || / (a|the|of|to|is|in|for|and|or|by|no|not|with|on|at|from|left|more|records?|files?|days?|min) /.test(` ${text} `);
  return /\p{L} \p{L}/u.test(text) && /\p{Lu}\p{Ll}|[.?!…]$/u.test(text) && !/[{};=<>]|\d(px|rem|ms|s)\b|var\(/.test(text);
}

const nameOf = (node) => (ts.isIdentifier(node) ? node.text : ts.isPropertyAccessExpression(node) ? node.name.text : ts.isJsxNamespacedName?.(node) ? node.getText() : "");

/** Whether the place of a string says it is not shown. */
function technical(node) {
  let child = node;
  let parent = node.parent;
  while (parent) {
    if (ts.isAsExpression(parent) && parent.type.getText() === "const" && parent.expression === child) return true;
    if (ts.isImportDeclaration(parent) || ts.isExportDeclaration(parent) || ts.isTypeNode(parent) || ts.isExternalModuleReference(parent)) return true;
    if (ts.isPropertyAssignment(parent) && parent.name === child) return true;
    if (ts.isElementAccessExpression(parent) && parent.argumentExpression === child) return true;
    if (ts.isCaseClause(parent) && parent.expression === child) return true;
    if (ts.isBinaryExpression(parent) && /^(={2,3}|!={1,2}|in)$/.test(parent.operatorToken.getText())) return true;
    if (ts.isJsxAttribute(parent)) return SILENT.test(parent.name.getText());
    if (ts.isPropertyAssignment(parent) && SILENT.test(nameOf(parent.name)) ) return true;
    if (ts.isCallExpression(parent) || ts.isNewExpression(parent)) {
      const name = nameOf(parent.expression);
      if (parent.arguments?.includes(child) && TECHNICAL.test(name) && name !== "append") return true;
      if (/^(use(Ref|Memo|Callback|Effect)|map|filter|then|catch)$/.test(name)) return false;
    }
    if (ts.isTaggedTemplateExpression(parent)) return true;
    if (ts.isJsxExpression(parent) || ts.isArrowFunction(parent) || ts.isFunctionLike(parent) || ts.isStatement(parent)) {
      if (!ts.isJsxExpression(parent)) return false;
    }
    child = parent;
    parent = parent.parent;
  }
  return false;
}

const quote = (text) => JSON.stringify(text);

/** A template as a source text with named values: [`{count} records`, `{ count }`]. */
function templated(node, source) {
  const names = new Map();
  let text = node.head.text;
  for (const span of node.templateSpans) {
    const code = span.expression.getText(source);
    let name = [...names].find(([, known]) => known === code)?.[0];
    if (!name) {
      const base = nameFor(code);
      name = base;
      for (let i = 2; names.has(name); i++) name = `${base}${i}`;
      names.set(name, code);
    }
    text += `{${name}}${span.literal.text}`;
  }
  const values = [...names].map(([name, code]) => (name === code ? name : `${name}: ${code}`)).join(", ");
  return [text, `{ ${values} }`];
}

const INLINE = /^(b|strong|code|kbd|em|i|a|button|time|span)$/;

/** A sentence in pieces: text between tags with values or inline elements in it. Gives the
 * source text and the values, or nothing. */
function sentence(node, source) {
  const children = node.children.filter((child) => !(ts.isJsxText(child) && !child.text.trim() && child.text.includes("\n")) && !(ts.isJsxExpression(child) && !child.expression));
  const words = children.filter((child) => ts.isJsxText(child) && LETTERS.test(child.text));
  if (!words.length || children.length < 2) return null;
  let values = 0;
  for (const child of children) {
    if (ts.isJsxText(child)) continue;
    if (ts.isJsxExpression(child)) {
      if (ts.isStringLiteral(child.expression) && !child.expression.text.trim()) continue;
      let jsx = false;
      const search = (inner) => {
        if (ts.isJsxElement(inner) || ts.isJsxSelfClosingElement(inner) || ts.isJsxFragment(inner) || inner.kind === ts.SyntaxKind.NullKeyword) jsx = true;
        else ts.forEachChild(inner, search);
      };
      search(child.expression);
      if (jsx) return null;
    } else if (!ts.isJsxElement(child) || !INLINE.test(child.openingElement.tagName.getText(source))) return null;
    values += 1;
  }
  if (!values) return null;
  const names = new Map();
  let text = "";
  children.forEach((child) => {
    if (ts.isJsxText(child)) {
      const lines = child.text.split("\n");
      text += lines.map((line, i) => (i > 0 ? line.trimStart() : line)).map((line, i) => (i < lines.length - 1 ? line.trimEnd() : line)).filter(Boolean).join(" ");
      return;
    }
    if (ts.isJsxExpression(child) && ts.isStringLiteral(child.expression) && !child.expression.text.trim()) {
      text += child.expression.text;
      return;
    }
    const code = ts.isJsxExpression(child) ? child.expression.getText(source) : child.getText(source);
    const base = ts.isJsxExpression(child) ? nameFor(code) : child.openingElement.tagName.getText(source) === "code" ? "code" : nameFor(child.children.map((inner) => inner.getText(source)).join(" "));
    let name = base;
    for (let i = 2; names.has(name); i++) name = `${base}${i}`;
    names.set(name, code);
    text += `{${name}}`;
  });
  return { text: text.trim(), values: `{ ${[...names].map(([name, code]) => (name === code ? name : `${name}: ${code}`)).join(", ")} }`, start: children[0].getStart(source), end: children.at(-1).end };
}

/** A short name for the value of an expression. */
function nameFor(code) {
  const words = code.replace(/\.(toLocaleString|toLowerCase|trim|join)\([^)]*\)/g, "").match(/[A-Za-z_]\w*/g) ?? ["value"];
  if (/length/.test(code) && !/\?/.test(code)) return "count";
  return (words.filter((word) => !/^(String|Number|Math|t|length|current|round|min|max|value|name|null|undefined)$/.test(word)).at(-1) ?? words.at(-1)).replace(/^_+/, "");
}

function look(path) {
  const code = readFileSync(path, "utf8");
  const source = ts.createSourceFile(path, code, ts.ScriptTarget.Latest, true, path.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
  const lines = code.split("\n");
  const found = [];
  const add = (node, text, start, end, fixed) => {
    const line = source.getLineAndCharacterOfPosition(start).line;
    if (/not shown/.test(lines[line]) || /^\s*(\/\/|\{\/\*).*not shown/.test(lines[line - 1] ?? "")) return;
    found.push({ line: line + 1, text, start, end, fixed });
  };
  const visit = (node) => {
    if (ts.isJsxElement(node) || ts.isJsxFragment(node)) {
      const whole = sentence(node, source);
      if (whole) {
        add(node, whole.text, whole.start, whole.end, `{rich(${quote(whole.text)}, ${whole.values})}`);
        return; // what is inside: the next run
      }
    }
    if (ts.isJsxText(node) && LETTERS.test(node.text)) {
      // the spaces a tag keeps stay outside
      const text = node.text.replace(/\s*\n\s*/g, "\n").replace(/^\n+|\n+$/g, "").replace(/\n/g, " ");
      const inner = text.trim();
      const lead = node.text.match(/^\s*/)[0];
      const tail = node.text.match(/\s*$/)[0];
      const plain = inner.replace(/&(\w+);/g, (all, name) => ({ amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: "\u00a0", hellip: "…" })[name] ?? all);
      add(node, plain, node.pos + lead.length, node.end - tail.length, `{t(${quote(plain)})}`);
    } else if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) {
      const attribute = ts.isJsxAttribute(node.parent);
      const labels = ts.isPropertyAssignment(node.parent) && node.parent.initializer === node && node.parent.name.getText() === "label" && /^\p{L}+$/u.test(node.text);
      if (readable(node.text) || labels || (attribute && /^(aria-label|title|placeholder|label|alt|hint|description|text|message|empty)$/.test(node.parent.name.getText()) && LETTERS.test(node.text))) {
        if (!technical(node)) {
          const call = `t(${quote(node.text)})`;
          add(node, node.text, node.getStart(source), node.end, attribute ? `{${call}}` : call);
        }
      }
    } else if (ts.isTemplateExpression(node)) {
      const [text, values] = templated(node, source);
      const words = [node.head.text, ...node.templateSpans.map((span) => span.literal.text)].join(" ");
      if (/(^|[\s(“"])\p{L}{2,}([\s).,:;?!…”"]|$)/u.test(words) && !/[;=<>#/_]|\d?(px|rem|ms)\b|var\(|md-|\w-$|:\s*$/.test(words) && !technical(node)) {
        add(node, text, node.getStart(source), node.end, `t(${quote(text)}, ${values})`);
      }
    }
    if (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && /^(t|rich|plural)$/.test(node.expression.text)) {
      // `modora i18n export` reads plain strings
      const [first, second, third] = node.arguments;
      const plain = node.expression.text === "plural" ? second && third && ts.isStringLiteral(second) && ts.isStringLiteral(third) : first && ts.isStringLiteral(first);
      if (!plain) add(node, `${node.getText(source).slice(0, 60)}: the text has to be a plain string here`, node.getStart(source), node.getStart(source), "");
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  return { code, found };
}

/** The import of what the code uses. */
function withImport(code) {
  const held = /^import \{([^}]*)\} from "@modora\/i18n";\n/m;
  const rest = code.replace(held, "");
  const names = new Set((code.match(held)?.[1] ?? "").split(",").map((name) => name.trim()).filter(Boolean));
  for (const name of ["isRtl", "locale", "plural", "rich", "t"]) { if (new RegExp(`(^|[^.\\w])${name}\\(`, "m").test(rest)) names.add(name); else names.delete(name); }
  if (!names.size) return rest;
  const line = `import { ${[...names].sort().join(", ")} } from "@modora/i18n";\n`;
  if (held.test(code)) return code.replace(held, line);
  const first = code.search(/^import /m);
  return first < 0 ? code.replace(/^(\/\/ SPDX[^\n]*\n)/, `$1${line}`) : code.slice(0, first) + line + code.slice(first);
}

const fix = process.argv.includes("--fix");
let count = 0;
for (const folder of FOLDERS) {
  for (const path of files(join(ROOT, folder))) {
    const { code, found } = look(path);
    if (!found.length && (!fix || withImport(code) === code)) continue;
    count += found.length;
    if (!fix) for (const { line, text } of found) console.log(`${relative(ROOT, path)}:${line}: ${text}`);
    else {
      let changed = code;
      let last = Infinity;
      for (const { start, end, fixed } of found.sort((a, b) => b.start - a.start)) {
        if (end > last) continue; // inside one that was changed: the next run
        changed = changed.slice(0, start) + fixed + changed.slice(end);
        last = start;
      }
      changed = withImport(changed);
      writeFileSync(path, changed);
    }
  }
}
if (fix) console.log(`${count} texts wrapped`);
else if (count) {
  console.log(`${count} texts are not translated: use t(), plural() or rich() of @modora/i18n`);
  process.exitCode = 1;
}
