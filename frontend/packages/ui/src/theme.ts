// SPDX-License-Identifier: Apache-2.0
/**
 * The theme and the glass of the client (ARCHITECTURE §10.1).
 *
 * The theme (`system`, `light`, `dark`) is `data-theme` on <html> (none for `system`) and the
 * glass (`clear`, `tinted`) is `data-glass`; `data-night` marks the dark side, whichever way it
 * was chosen, for the wallpaper. Both are remembered on this device, so the login page and the
 * first paint after a reload use them before the session is read.
 *
 * `switchTheme` animates the change: the sun sinks, the new theme spreads from the horizon as
 * a circle and the moon rises (or the other way round). The animation is skipped when the
 * user asks for reduced motion, when the browser has no view transitions, and when the
 * graphics are slow (fewer than 24 frames per second while the sun sinks).
 */

export type Theme = "system" | "light" | "dark";
export type Glass = "clear" | "tinted";

const THEME_KEY = "modora.theme";
const GLASS_KEY = "modora.glass";

function read(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function write(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // private mode or storage disabled: the setting still applies to this page
  }
}

export function storedTheme(): Theme {
  const value = read(THEME_KEY);
  return value === "light" || value === "dark" ? value : "system";
}

export function storedGlass(): Glass {
  return read(GLASS_KEY) === "tinted" ? "tinted" : "clear";
}

const darkQuery = () =>
  typeof window !== "undefined" && window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;

/** Whether the theme shows dark (`system` asks the device). */
export function isNight(theme: Theme): boolean {
  if (theme === "system") return Boolean(darkQuery()?.matches);
  return theme === "dark";
}

let systemListener: ((event: MediaQueryListEvent) => void) | null = null;

/** Set the theme at once, and remember it on this device. */
export function applyTheme(theme: Theme): void {
  const root = document.documentElement;
  if (theme === "light" || theme === "dark") root.dataset.theme = theme;
  else delete root.dataset.theme;
  root.toggleAttribute("data-night", isNight(theme));
  const query = darkQuery();
  if (query && systemListener) query.removeEventListener("change", systemListener);
  systemListener = null;
  if (query && theme === "system") {
    systemListener = (event) => root.toggleAttribute("data-night", event.matches);
    query.addEventListener("change", systemListener);
  }
  write(THEME_KEY, theme);
}

/** Set clear or tinted glass, and remember it on this device. */
export function applyGlass(glass: Glass): void {
  document.documentElement.dataset.glass = glass === "tinted" ? "tinted" : "clear";
  write(GLASS_KEY, glass);
}

/** Whether the user asked for less motion. */
export function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);
}

/** Count animation frames for `ms` milliseconds: frames per second. */
function measureFrames(ms: number): Promise<number> {
  return new Promise((resolve) => {
    let frames = 0;
    const start = performance.now();
    const tick = (now: number) => {
      frames += 1;
      if (now - start < ms) requestAnimationFrame(tick);
      else resolve((frames * 1000) / Math.max(1, now - start));
    };
    requestAnimationFrame(tick);
  });
}

/** The point the new theme spreads from: the sun or moon of the wallpaper, if shown. */
function origin(): { x: number; y: number } {
  const orbit = document.querySelector(".md-wallpaper-orbit");
  const box = orbit?.getBoundingClientRect();
  if (box && box.width) {
    return { x: Math.min(window.innerWidth, Math.max(0, box.left + box.width / 2)), y: box.top + box.height };
  }
  return { x: window.innerWidth * 0.75, y: window.innerHeight * 0.4 };
}

let turning = 0;

/**
 * Change the theme with the animation when light becomes dark or dark light (see the module
 * comment); otherwise, or when the animation is skipped, at once. Resolves when it is done.
 */
export async function switchTheme(theme: Theme): Promise<void> {
  const root = document.documentElement;
  const before = root.hasAttribute("data-night");
  const after = isNight(theme);
  const turn = ++turning;
  const start = (document as Document & { startViewTransition?: (update: () => void) => ViewTransitionLike })
    .startViewTransition;
  if (before === after || !start || prefersReducedMotion()) {
    applyTheme(theme);
    return;
  }
  const orbit = document.querySelector<SVGElement>(".md-wallpaper-orbit");
  orbit?.setAttribute("data-move", "sink");
  const fps = await measureFrames(380);
  if (turn !== turning) return; // a later switch took over
  const rise = () => {
    if (!orbit) return;
    orbit.removeAttribute("data-move");
    void orbit.getBoundingClientRect(); // restart the animation
    orbit.setAttribute("data-move", "rise");
    window.setTimeout(() => orbit.getAttribute("data-move") === "rise" && orbit.removeAttribute("data-move"), 1400);
  };
  if (fps < 24) {
    // slow graphics: switch at once, only the sun or moon moves
    applyTheme(theme);
    rise();
    return;
  }
  const { x, y } = origin();
  const radius = Math.hypot(Math.max(x, window.innerWidth - x), Math.max(y, window.innerHeight - y)) + 40;
  const transition = start.call(document, () => {
    applyTheme(theme);
    rise();
  });
  try {
    await transition.ready;
    root.animate(
      { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${radius}px at ${x}px ${y}px)`] },
      { duration: 1100, easing: "cubic-bezier(.45,.05,.35,1)", pseudoElement: "::view-transition-new(root)" },
    );
    await transition.finished;
  } catch {
    // the transition was skipped (the page was hidden, or another one started)
  }
}

interface ViewTransitionLike {
  ready: Promise<void>;
  finished: Promise<void>;
}
