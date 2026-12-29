// SPDX-License-Identifier: Apache-2.0
/** Asking before an action: `ConfirmDialog` (an alert dialog on glass, a sheet from the bottom
 * on phones) and `useConfirm()`, which opens one and answers with a promise, in place of the
 * browser's own `confirm()`.
 *
 * An action passed with the question runs while the dialog stays open: the button shows that
 * it is working, and a failure is shown in the dialog, which stays open for another try or
 * Cancel. Destructive questions put the focus on Cancel, so Enter never deletes by accident. */

import { t } from "@modora/i18n";
import * as RadixDialog from "@radix-ui/react-dialog";
import { type ComponentType, createContext, type ReactNode, useCallback, useContext, useMemo, useRef, useState } from "react";
import { Button } from "./button";
import { cx } from "./cx";
import { AlertIcon, type IconProps, InfoIcon, TrashIcon } from "./icons";
import { usePhone } from "./media";
import { useOpenSheet } from "./sheets";

export interface ConfirmOptions {
  /** The question: "Delete 3 contacts?". */
  title: string;
  /** What follows from it: "This cannot be undone." */
  message?: ReactNode;
  /** The button that goes ahead (default "Confirm"; name the action: "Delete"). */
  confirmLabel?: string;
  cancelLabel?: string;
  /** `danger` for what destroys or cannot be undone: a red button, the focus on Cancel. */
  tone?: "danger" | "warning" | "primary";
  /** The picture at the top (default by tone: a bin, a warning sign, an "i"). */
  icon?: ComponentType<IconProps>;
  /** Run before the dialog closes; a thrown error is shown in the dialog. */
  action?: () => unknown | Promise<unknown>;
}

const ICONS = { danger: TrashIcon, warning: AlertIcon, primary: InfoIcon };

export interface ConfirmDialogProps extends ConfirmOptions {
  open: boolean;
  /** Called with `true` after the action (if any) succeeded, `false` on Cancel or Escape. */
  onClose: (confirmed: boolean) => void;
}

const message = (error: unknown) => (error instanceof Error ? error.message : String(error));

export function ConfirmDialog({ open, onClose, title, message: text, confirmLabel = t("Confirm"), cancelLabel = t("Cancel"), tone = "primary", icon, action }: ConfirmDialogProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const confirm = useRef<HTMLButtonElement>(null);
  const Icon = icon ?? ICONS[tone];
  const close = (confirmed: boolean) => {
    if (busy) return;
    setError(null);
    onClose(confirmed);
  };
  const go = async () => {
    if (busy) return;
    if (!action) return close(true);
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(message(err));
      setBusy(false);
      return;
    }
    setBusy(false);
    onClose(true);
  };
  useOpenSheet(usePhone() && open, () => busy || close(false));
  return (
    <RadixDialog.Root open={open} onOpenChange={(next) => !next && close(false)}>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className="md-veil" />
        <RadixDialog.Content
          role="alertdialog"
          className={cx("md-glass md-glass-float md-modal md-modal-sm md-modal-dialog md-confirm", `md-confirm-${tone}`)}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            (tone === "danger" ? cancel : confirm).current?.focus();
          }}
          onPointerDownOutside={(event) => busy && event.preventDefault()}
          onEscapeKeyDown={(event) => busy && event.preventDefault()}
        >
          <div className="md-confirm-body">
            <span className="md-confirm-icon" aria-hidden="true">
              <Icon size={22} />
            </span>
            <div className="md-confirm-text">
              <RadixDialog.Title className="md-confirm-title">{title}</RadixDialog.Title>
              {text ? (
                <RadixDialog.Description className="md-confirm-message">{text}</RadixDialog.Description>
              ) : (
                <RadixDialog.Description className="md-visually-hidden">{title}</RadixDialog.Description>
              )}
              {error ? (
                <p className="md-confirm-error" role="alert">
                  {error}
                </p>
              ) : null}
            </div>
          </div>
          <div className="md-modal-actions md-confirm-actions">
            <Button ref={cancel} variant="plain" disabled={busy} onClick={() => close(false)}>
              {cancelLabel}
            </Button>
            <Button ref={confirm} variant={tone === "danger" ? "danger" : "primary"} loading={busy} onClick={go}>
              {confirmLabel}
            </Button>
          </div>
        </RadixDialog.Content>
      </RadixDialog.Portal>
    </RadixDialog.Root>
  );
}

/** The options of a question, without the provider's own keys. */
function question({ resolve: _resolve, key: _key, ...options }: ConfirmOptions & { resolve: unknown; key: number }): ConfirmOptions {
  return options;
}

type Ask = (options: ConfirmOptions | string) => Promise<boolean>;

const ConfirmContext = createContext<Ask | null>(null);

/** The confirm dialog of the page: wrap the app once. One question shows at a time. */
export function ConfirmProvider({ children }: { children: ReactNode }) {
  const [asked, setAsked] = useState<(ConfirmOptions & { resolve: (ok: boolean) => void; key: number }) | null>(null);
  const [open, setOpen] = useState(false);
  const next = useRef(0);
  const ask = useCallback<Ask>(
    (options) =>
      new Promise<boolean>((resolve) => {
        const question = typeof options === "string" ? { title: options } : options;
        setAsked((previous) => {
          previous?.resolve(false); // a newer question replaces an unanswered one
          return { ...question, resolve, key: ++next.current };
        });
        setOpen(true);
      }),
    [],
  );
  const value = useMemo(() => ask, [ask]);
  return (
    <ConfirmContext.Provider value={value}>
      {children}
      {asked ? (
        <ConfirmDialog
          key={asked.key}
          {...question(asked)}
          open={open}
          onClose={(confirmed) => {
            setOpen(false);
            asked.resolve(confirmed);
          }}
        />
      ) : null}
    </ConfirmContext.Provider>
  );
}

/** Ask before an action: `if (await confirm({ title: "Delete 3 contacts?", tone: "danger",
 * confirmLabel: "Delete" })) …`. Outside a provider it falls back to the browser's dialog,
 * so components still work alone (tests, the gallery). */
export function useConfirm(): Ask {
  return useContext(ConfirmContext) ?? fallback;
}

const fallback: Ask = async (options) => {
  const question = typeof options === "string" ? { title: options } : options;
  if (!window.confirm(question.title)) return false;
  await question.action?.();
  return true;
};
