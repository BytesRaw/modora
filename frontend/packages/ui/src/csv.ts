// SPDX-License-Identifier: Apache-2.0
/** The rows of a CSV text, to look at: quoted values, and the separator its first line uses. */

const SEPARATORS = [",", ";", "\t", "|"];

/** The one found most often in the first line, outside of quotes. */
function separatorOf(text: string): string {
  const found = new Map(SEPARATORS.map((separator) => [separator, 0]));
  let quoted = false;
  for (const char of text) {
    if (char === '"') quoted = !quoted;
    else if (!quoted && char === "\n") break;
    else if (!quoted && found.has(char)) found.set(char, (found.get(char) ?? 0) + 1);
  }
  return [...found].reduce((best, one) => (one[1] > best[1] ? one : best))[0];
}

/** At most `limit` rows, and whether there are more. */
export function csvRows(given: string, limit = Number.POSITIVE_INFINITY): { rows: string[][]; more: boolean } {
  const text = given.replace(/^\uFEFF/, "");
  const separator = separatorOf(text);
  const rows: string[][] = [];
  let row: string[] = [];
  let value = "";
  let quoted = false;
  let at = 0;
  const endRow = () => {
    row.push(value);
    value = "";
    if (row.length > 1 || row[0] !== "") rows.push(row); // not the empty lines
    row = [];
  };
  for (; at < text.length && rows.length < limit; at++) {
    const char = text[at];
    if (quoted) {
      if (char !== '"') value += char;
      else if (text[at + 1] === '"') value += text[at++];
      else quoted = false;
    } else if (char === '"' && value === "") quoted = true;
    else if (char === separator) {
      row.push(value);
      value = "";
    } else if (char === "\n") endRow();
    else if (char !== "\r" || text[at + 1] !== "\n") value += char;
  }
  if (rows.length < limit && (value || row.length)) endRow();
  return { rows, more: text.slice(at).trim() !== "" };
}
