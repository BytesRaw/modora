// SPDX-License-Identifier: Apache-2.0
import { expect, test } from "vitest";
import { csvRows } from "../src/csv";

test("reads quoted values, line ends of any kind and the separator of the first line", () => {
  expect(csvRows('\uFEFFname,note\r\n"Smith, Ann","said ""hi""\nand left"\r\n\r\nBo,\r\n').rows).toEqual([["name", "note"], ["Smith, Ann", 'said "hi"\nand left'], ["Bo", ""]]);
  expect(csvRows('"a,b";c;d\n1;2,5;3').rows).toEqual([["a,b", "c", "d"], ["1", "2,5", "3"]]);
  expect(csvRows("a\tb\n1\t2").rows).toEqual([["a", "b"], ["1", "2"]]);
  expect(csvRows("").rows).toEqual([]);
});

test("stops at the limit, and says whether there is more", () => {
  expect(csvRows("a\nb\nc\n", 2)).toEqual({ rows: [["a"], ["b"]], more: true });
  expect(csvRows("a\nb\n\n", 2)).toEqual({ rows: [["a"], ["b"]], more: false });
});
