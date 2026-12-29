// SPDX-License-Identifier: Apache-2.0
/** Banners: news that arrives while the user works (a mention, an assignment), on glass at the
 * top right, with actions. A banner leaves by itself, waits once the pointer moves on it or
 * while it has the focus, never covers the field being edited (it moves to the bottom
 * instead), and is read out by screen readers. Short confirmations are toasts (`useToast`),
 * not banners. */

import { t } from "@modora/i18n";
import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { cx } from "./cx";
import { CloseIcon } from "./icons";

export interface BannerOptions {
  title: string;
  body?: string;
  /** Shown before the text: an avatar or an icon. */
  leading?: ReactNode;
  /** Buttons: Open, Mark as read… Each closes the banner after its click. */
  actions?: { label: string; onClick: () => void }[];
  /** Milliseconds before it leaves (default 7 s). */
  duration?: number;
}

interface ShownBanner extends BannerOptions {
  id: number;
}

interface BannerApi {
  show: (banner: BannerOptions) => number;
  dismiss: (id: number) => void;
}

const BannerContext = createContext<BannerApi | null>(null);

/** Whether `element` is a field being edited. */
function editing(element: Element | null): element is HTMLElement {
  if (!(element instanceof HTMLElement)) return false;
  return element.matches("input, textarea, select, [contenteditable=''], [contenteditable='true']");
}

const overlap = (a: DOMRect, b: DOMRect) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;

/** The banners of the page: wrap the app once. */
export function BannerProvider({ children }: { children: ReactNode }) {
  const [banners, setBanners] = useState<ShownBanner[]>([]);
  const [low, setLow] = useState(false);
  const stack = useRef<HTMLElement>(null);
  const next = useRef(0);
  const dismiss = useCallback((id: number) => setBanners((all) => all.filter((banner) => banner.id !== id)), []);
  const show = useCallback((banner: BannerOptions) => {
    const id = ++next.current;
    setBanners((all) => [...all.slice(-2), { ...banner, id }]);
    return id;
  }, []);
  const api = useMemo(() => ({ show, dismiss }), [show, dismiss]);

  // the field being edited stays visible: the banners move to the bottom when they would
  // cover it (and back up when the field is left)
  useEffect(() => {
    if (!banners.length) return;
    const place = () => {
      const field = document.activeElement;
      const element = stack.current;
      if (!editing(field) || !element) {
        setLow(false);
        return;
      }
      const rect = field.getBoundingClientRect();
      // where the banners stand at the top, whichever place they are in now
      const top = element.getBoundingClientRect();
      const height = top.height;
      const fromTop = new DOMRect(top.left, 64, top.width, height);
      setLow(overlap(rect, fromTop));
    };
    place();
    document.addEventListener("focusin", place);
    document.addEventListener("focusout", place);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      document.removeEventListener("focusin", place);
      document.removeEventListener("focusout", place);
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [banners.length]);

  return (
    <BannerContext.Provider value={api}>
      {children}
      <section ref={stack} className={cx("md-banners", low && "md-banners-low")} aria-label={t("News")} aria-live="polite">
        {banners.map((banner) => (
          <BannerItem key={banner.id} banner={banner} onDone={() => dismiss(banner.id)} />
        ))}
      </section>
    </BannerContext.Provider>
  );
}

/** Show a banner: `useBanner().show({ title, body, actions })`. Outside a provider the calls
 * do nothing. */
export function useBanner(): BannerApi {
  return useContext(BannerContext) ?? { show: () => 0, dismiss: () => {} };
}

function BannerItem({ banner, onDone }: { banner: ShownBanner; onDone: () => void }) {
  const [held, setHeld] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const left = useRef(banner.duration ?? 7000);
  useEffect(() => {
    if (held || leaving) return;
    const started = Date.now();
    const timer = window.setTimeout(() => setLeaving(true), left.current);
    return () => {
      window.clearTimeout(timer);
      left.current -= Date.now() - started;
    };
  }, [held, leaving]);
  useEffect(() => {
    if (!leaving) return;
    const timer = window.setTimeout(onDone, 300);
    return () => window.clearTimeout(timer);
  }, [leaving, onDone]);
  return (
    <article
      className={cx("md-banner md-glass md-glass-float", leaving && "md-banner-leaving")}
      aria-label={banner.title}
      // not "enter": a banner that comes under a pointer at rest would stay, over what is there
      onPointerMove={() => setHeld(true)}
      onPointerLeave={() => setHeld(false)}
      onFocus={() => setHeld(true)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setHeld(false);
      }}
    >
      {banner.leading ? <span className="md-banner-leading">{banner.leading}</span> : null}
      <div className="md-banner-text">
        <strong className="md-banner-title">{banner.title}</strong>
        {banner.body ? <span className="md-banner-body">{banner.body}</span> : null}
        {banner.actions?.length ? (
          <div className="md-banner-actions">
            {banner.actions.map((action) => (
              <button
                key={action.label}
                type="button"
                className="md-banner-action"
                onClick={() => {
                  action.onClick();
                  setLeaving(true);
                }}
              >
                {action.label}
              </button>
            ))}
          </div>
        ) : null}
      </div>
      <button type="button" className="md-banner-close" aria-label={t("Dismiss")} onClick={() => setLeaving(true)}>
        <CloseIcon size={18} />
      </button>
    </article>
  );
}
