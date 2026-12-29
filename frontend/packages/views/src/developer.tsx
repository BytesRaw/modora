// SPDX-License-Identifier: Apache-2.0
/** Developer details: where a field, a view or an action on the screen is defined, for the
 * administrators who turned them on in their profile (`sys.model.describe`). */

import { t } from "@modora/i18n";
import { type Action, call, type OnAction, useSession, useUserSetting } from "@modora/core";
import { CodeIcon, Popover } from "@modora/ui";
import { useQuery } from "@tanstack/react-query";
import { type ReactNode, useEffect, useRef, useState } from "react";

/** Whether an administrator turned the developer details on (names, types and modules of what
 * is on the screen), and the setter. Nobody else sees them. */
export function useDeveloper(): [boolean, (on: boolean) => void] {
  const session = useSession();
  const [on, set] = useUserSetting("developer", false);
  return [session.is_admin && on === true, (next) => set(next || null)];
}

interface Detail {
  label: string;
  value: string;
  /** The address of the record that defines it: an action's path and an id. */
  path: string | null;
  id: number | null;
}

export interface DeveloperDetailsProps {
  model: string;
  field?: string;
  view?: number | null;
  action?: number | null;
  /** What the details are about, for the button's name. */
  label: string;
  onAction?: OnAction;
}

/** A small button whose details open on hover, on click and with the keyboard. */
export function DeveloperDetails({ model, field, view, action, label, onAction }: DeveloperDetailsProps) {
  const [open, setOpen] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  const details = useQuery({
    queryKey: ["developer", model, field ?? null, view ?? null, action ?? null],
    queryFn: () => call<Detail[]>("sys.model", "describe", { args: [model, field ?? null, view ?? null, action || null] }),
    staleTime: Number.POSITIVE_INFINITY,
    enabled: open,
  });
  // the pointer may cross the gap between the button and its card
  const later = (next: boolean, delay: number) => {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setOpen(next), delay);
  };
  return (
    <Popover
      label={t("Details of {label}", { label })}
      className="md-developer"
      keepFocus
      open={open}
      onOpenChange={(next) => {
        clearTimeout(timer.current);
        setOpen(next);
      }}
      trigger={
        <button
          type="button"
          className="md-developer-button"
          aria-label={t("Details of {label}", { label })}
          onPointerEnter={(event) => event.pointerType === "mouse" && later(true, 250)}
          onPointerLeave={(event) => event.pointerType === "mouse" && later(false, 300)}
        >
          <CodeIcon size={14} />
        </button>
      }
    >
      <div onPointerEnter={() => clearTimeout(timer.current)} onPointerLeave={(event) => event.pointerType === "mouse" && later(false, 300)}>
        {details.error ? (
          <p role="alert">{(details.error as Error).message}</p>
        ) : (
          <dl>
            {(details.data ?? []).map((row) => (
              <div key={row.label}>
                <dt>{row.label}</dt>
                <dd>
                  {row.path && row.id && onAction ? (
                    <button type="button" className="md-developer-link" onClick={() => onAction({ type: "window", path: row.path, res_id: row.id } as Action)}>
                      {row.value}
                    </button>
                  ) : (
                    row.value
                  )}
                </dd>
              </div>
            ))}
          </dl>
        )}
      </div>
    </Popover>
  );
}

/** A field of a form with its details beside it. */
export function WithDetails({ children, ...props }: DeveloperDetailsProps & { children: ReactNode }) {
  return (
    <div className="md-developer-field">
      <div className="md-developer-value">{children}</div>
      <DeveloperDetails {...props} />
    </div>
  );
}
