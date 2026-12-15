// SPDX-License-Identifier: Apache-2.0
/**
 * Edge refraction of the glass (ARCHITECTURE §10.1): along its rounded edge a glass layer
 * bends what is behind it, like the rim of a lens. It is an SVG filter used as the layer's
 * `backdrop-filter`: a blur, then a displacement map that pushes the backdrop outwards near
 * the edge, then more saturation. Only Chromium applies SVG filters to the backdrop; other
 * browsers keep the plain blur of `.md-glass`, and so do users who ask for reduced
 * transparency or motion.
 *
 * Maps are computed once per size and radius and shared by every layer of that shape.
 */

const SVG_NS = "http://www.w3.org/2000/svg";
const MAX_PIXELS = 700_000;

/** Whether this browser draws SVG filters as backdrop filters (Chromium). */
export function supportsRefraction(): boolean {
  if (typeof window === "undefined" || typeof document === "undefined") return false;
  const nav = navigator as Navigator & { userAgentData?: unknown };
  if (!nav.userAgentData) return false;
  const quiet =
    window.matchMedia?.("(prefers-reduced-transparency: reduce)").matches ||
    window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  return !quiet;
}

function filterHost(): SVGDefsElement {
  let defs = document.getElementById("md-lenses") as SVGDefsElement | null;
  if (defs) return defs;
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("width", "0");
  svg.setAttribute("height", "0");
  svg.setAttribute("aria-hidden", "true");
  svg.style.position = "absolute";
  defs = document.createElementNS(SVG_NS, "defs");
  defs.id = "md-lenses";
  svg.append(defs);
  document.body.append(svg);
  return defs;
}

/**
 * The displacement map of a rounded rectangle as a PNG data URL: red and green hold the
 * horizontal and vertical shift (128 = none), growing towards the edge within `band` pixels.
 */
export function displacementMap(width: number, height: number, radius: number, band: number): string | null {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext("2d");
  if (!context) return null;
  const image = context.createImageData(width, height);
  const data = image.data;
  const halfW = width / 2;
  const halfH = height / 2;
  let k = 0;
  for (let j = 0; j < height; j++) {
    const py = j + 0.5 - halfH;
    for (let i = 0; i < width; i++, k += 4) {
      const px = i + 0.5 - halfW;
      // distance to the edge and the outward normal of the nearest edge point
      const qx = Math.abs(px) - (halfW - radius);
      const qy = Math.abs(py) - (halfH - radius);
      let nx = 0;
      let ny = 0;
      let inside: number;
      if (qx > 0 && qy > 0) {
        const length = Math.hypot(qx, qy);
        inside = radius - length;
        nx = qx / length;
        ny = qy / length;
      } else if (qx > qy) {
        inside = halfW - Math.abs(px);
        nx = 1;
      } else {
        inside = halfH - Math.abs(py);
        ny = 1;
      }
      const t = Math.min(1, Math.max(0, 1 - inside / band));
      const bend = 1 - Math.sqrt(1 - t * t); // flat inside, steep at the rim
      data[k] = 128 - Math.sign(px) * nx * bend * 127;
      data[k + 1] = 128 - Math.sign(py) * ny * bend * 127;
      data[k + 2] = 128;
      data[k + 3] = 255;
    }
  }
  context.putImageData(image, 0, 0);
  return canvas.toDataURL();
}

function lensFilter(width: number, height: number, radius: number): string | null {
  const id = `md-lens-${width}-${height}-${radius}`;
  if (document.getElementById(id)) return id;
  const tall = height > 90;
  const map = displacementMap(width, height, radius, Math.min(24, height / 2.2));
  if (!map) return null;
  const filter = document.createElementNS(SVG_NS, "filter");
  filter.id = id;
  for (const [name, value] of Object.entries({
    x: "0",
    y: "0",
    width: String(width),
    height: String(height),
    filterUnits: "userSpaceOnUse",
    "color-interpolation-filters": "sRGB",
  })) {
    filter.setAttribute(name, value);
  }
  filter.innerHTML =
    `<feGaussianBlur in="SourceGraphic" stdDeviation="${tall ? 7 : 4}" result="blur"/>` +
    `<feImage href="${map}" x="0" y="0" width="${width}" height="${height}" preserveAspectRatio="none" result="map"/>` +
    `<feDisplacementMap in="blur" in2="map" scale="${tall ? 100 : 60}" xChannelSelector="R" yChannelSelector="G" result="bent"/>` +
    `<feColorMatrix in="bent" type="saturate" values="1.6"/>`;
  filterHost().append(filter);
  return id;
}

/** Give one element the refraction for its current size. */
function refract(element: HTMLElement): void {
  const width = Math.round(element.offsetWidth);
  const height = Math.round(element.offsetHeight);
  if (!width || !height || width * height > MAX_PIXELS) {
    element.style.removeProperty("backdrop-filter");
    return;
  }
  const corner = Number.parseFloat(getComputedStyle(element).borderTopLeftRadius) || 0;
  const radius = Math.round(Math.min(corner, width / 2, height / 2));
  const id = lensFilter(width, height, radius);
  if (id) element.style.setProperty("backdrop-filter", `url(#${id})`);
}

let observer: ResizeObserver | null = null;

/** Keep the refraction of `element` in step with its size; returns the function that stops. */
export function watchRefraction(element: HTMLElement): () => void {
  if (!supportsRefraction() || typeof ResizeObserver === "undefined") return () => {};
  observer ??= new ResizeObserver((entries) => {
    for (const entry of entries) refract(entry.target as HTMLElement);
  });
  observer.observe(element);
  return () => {
    observer?.unobserve(element);
    element.style.removeProperty("backdrop-filter");
  };
}
