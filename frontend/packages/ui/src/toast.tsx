// SPDX-License-Identifier: Apache-2.0
/** Short confirmations ("Saved", "3 records deleted"), at the bottom of the screen on glass,
 * with Undo where the action can be undone. A toast leaves by itself, waits while the
 * pointer or the focus is on it, and is read out politely by screen readers. */

import { t } from "@modora/i18n";
import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { cx } from "./cx";
import { CheckCircleIcon, CloseIcon, InfoIcon, AlertIcon } from "./icons";

export interface ToastOptions {
  message: string;
  tone?: "info" | "success" | "danger";
  /** A button in the toast: Undo, Open, Retry. */
  action?: { label: string; onClick: () => void };
  /** Milliseconds before it leaves (default 5 s, 8 s with an action). */
  duration?: number;
}

interface ShownToast extends ToastOptions {
  id: number;
}

interface ToastApi {
  show: (toast: ToastOptions | string) => number;
  dismiss: (id: number) => void;
}

const ToastContext = createContext<ToastApi | null>(null);

/** The toasts of the page: wrap the app once. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ShownToast[]>([]);
  const next = useRef(0);
  const dismiss = useCallback((id: number) => setToasts((all) => all.filter((toast) => toast.id !== id)), []);
  const show = useCallback((toast: ToastOptions | string) => {
    const id = ++next.current;
    const options = typeof toast === "string" ? { message: toast } : toast;
    setToasts((all) => [...all.slice(-2), { ...options, id }]);
    return id;
  }, []);
  const api = useMemo(() => ({ show, dismiss }), [show, dismiss]);
  return (
    <ToastContext.Provider value={api}>
      {children}
      <section className="md-toasts" aria-label={t("Notifications")} aria-live="polite">
        {toasts.map((toast) => (
          <ToastItem key={toast.id} toast={toast} onDone={() => dismiss(toast.id)} />
        ))}
      </section>
    </ToastContext.Provider>
  );
}

/** Show a toast: `const toast = useToast(); toast.show("Saved")`. Outside a provider the
 * calls do nothing, so components work in tests and in the gallery alone. */
export function useToast(): ToastApi {
  return useContext(ToastContext) ?? { show: () => 0, dismiss: () => {} };
}

const ICON = { info: InfoIcon, success: CheckCircleIcon, danger: AlertIcon };

function ToastItem({ toast, onDone }: { toast: ShownToast; onDone: () => void }) {
  const [held, setHeld] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const duration = toast.duration ?? (toast.action ? 8000 : 5000);
  const left = useRef(duration);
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
  const Icon = ICON[toast.tone ?? "info"];
  return (
    <div
      className={cx("md-glass md-glass-float md-toast", `md-toast-${toast.tone ?? "info"}`, leaving && "md-leaving")}
      role={toast.tone === "danger" ? "alert" : "status"}
      onPointerEnter={() => setHeld(true)}
      onPointerLeave={() => setHeld(false)}
      onFocus={() => setHeld(true)}
      onBlur={() => setHeld(false)}
    >
      <Icon size={18} />
      <span className="md-toast-text">{toast.message}</span>
      {toast.action ? (
        <button
          type="button"
          className="md-toast-action"
          onClick={() => {
            toast.action?.onClick();
            setLeaving(true);
          }}
        >
          {toast.action.label}
        </button>
      ) : null}
      <button type="button" className="md-toast-close" aria-label={t("Dismiss")} onClick={() => setLeaving(true)}>
        <CloseIcon size={16} />
      </button>
    </div>
  );
}
