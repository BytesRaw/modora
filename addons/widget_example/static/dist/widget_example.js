// SPDX-License-Identifier: Apache-2.0
// The `color_swatch` field widget, written by hand as an ES module (see README.md).
// `react/jsx-runtime` and `@modora/web` resolve through the web client's import map.
import { jsx } from "react/jsx-runtime";
import { registry } from "@modora/web";

const PALETTE = ["#9aa3ad", "#e5484d", "#f76b15", "#ffc53d", "#46a758", "#12a594", "#3e63dd", "#8e4ec6"];
const SWATCH = { display: "inline-block", width: 18, height: 18, borderRadius: 4, border: "1px solid rgba(0,0,0,.15)", padding: 0, marginRight: 4, cursor: "pointer" };

function ColorSwatch({ value, readonly, onChange, attrs, field }) {
  const index = Number(value) || 0;
  if (readonly) {
    return jsx("span", {
      className: "example-swatch",
      "data-color": index,
      title: `Colour ${index}`,
      style: { ...SWATCH, cursor: "default", background: PALETTE[index % PALETTE.length] },
    });
  }
  return jsx("span", {
    role: "radiogroup",
    "aria-label": attrs.string ?? field.string,
    children: PALETTE.map((color, i) =>
      jsx(
        "button",
        {
          type: "button",
          role: "radio",
          "aria-checked": i === index,
          "aria-label": `Colour ${i}`,
          className: "example-swatch",
          style: { ...SWATCH, background: color, outline: i === index ? "2px solid #1f2328" : "none" },
          onClick: () => onChange(i),
        },
        i,
      ),
    ),
  });
}

registry.fields.add("color_swatch", ColorSwatch);
