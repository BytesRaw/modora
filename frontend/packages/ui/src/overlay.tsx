// SPDX-License-Identifier: Apache-2.0
/** Floating layers on glass: `Popover`, `Menu`, `Dialog` (a sheet from the bottom on phones)
 * and `Sheet` (a panel from the side or the bottom). They come from Radix UI, which gives
 * them focus handling, Escape and the right roles; this module gives them the look. */

import * as RadixDialog from "@radix-ui/react-dialog";
import * as RadixMenu from "@radix-ui/react-dropdown-menu";
import * as RadixPopover from "@radix-ui/react-popover";
import { type ComponentType, type ReactNode, forwardRef, useRef } from "react";
import { cx } from "./cx";
import { CheckIcon, CloseIcon, type IconProps } from "./icons";

// ------------------------------------------------------------------ popover

export interface PopoverProps {
  trigger: ReactNode;
  children: ReactNode;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  align?: "start" | "center" | "end";
  side?: "top" | "bottom" | "left" | "right";
  /** The accessible name of the layer. */
  label?: string;
  className?: string;
  /** Keep focus where it is when opening (a combobox's list). */
  keepFocus?: boolean;
}

export function Popover({ trigger, children, open, onOpenChange, align = "start", side = "bottom", label, className, keepFocus = false }: PopoverProps) {
  return (
    <RadixPopover.Root open={open} onOpenChange={onOpenChange}>
      <RadixPopover.Trigger asChild>{trigger}</RadixPopover.Trigger>
      <RadixPopover.Portal>
        <RadixPopover.Content
          align={align}
          side={side}
          sideOffset={8}
          collisionPadding={8}
          aria-label={label}
          className={cx("md-glass md-glass-float md-floating", className)}
          onOpenAutoFocus={keepFocus ? (event) => event.preventDefault() : undefined}
        >
          {children}
        </RadixPopover.Content>
      </RadixPopover.Portal>
    </RadixPopover.Root>
  );
}

// ------------------------------------------------------------------ menu

export type MenuEntry =
  | {
      type?: "item";
      label: string;
      icon?: ComponentType<IconProps>;
      onSelect: () => void;
      disabled?: boolean;
      danger?: boolean;
      hint?: string;
    }
  | { type: "separator" }
  | { type: "label"; label: string }
  | { type: "check"; label: string; checked: boolean; onChange: (checked: boolean) => void; disabled?: boolean }
  | {
      type: "radio";
      label?: string;
      value: string;
      options: { value: string; label: string; icon?: ComponentType<IconProps> }[];
      onChange: (value: string) => void;
    };

export interface MenuProps {
  trigger: ReactNode;
  entries: MenuEntry[];
  align?: "start" | "center" | "end";
  /** Content above the entries (the user's name in the user menu). */
  header?: ReactNode;
  label?: string;
  className?: string;
  modal?: boolean;
}

export function Menu({ trigger, entries, align = "end", header, label, className, modal = false }: MenuProps) {
  const button = useRef<HTMLButtonElement>(null);
  const content = useRef<HTMLDivElement>(null);
  return (
    <RadixMenu.Root modal={modal}>
      <RadixMenu.Trigger asChild ref={button}>
        {trigger}
      </RadixMenu.Trigger>
      <RadixMenu.Portal>
        <RadixMenu.Content
          ref={content}
          onPointerDownOutside={(event) => {
            // the button opens and closes the menu itself. A menu closed while it was still
            // unfolding stays in the page until that ends, and took the press that opens it
            // again for one elsewhere
            if (button.current?.contains(event.target as Node)) event.preventDefault();
          }}
          onFocusOutside={(event) => {
            // a menu that just closed gives the focus back to its button a moment later: the one
            // opened again meanwhile stays, and takes the focus
            if (!button.current?.contains(event.target as Node)) return;
            event.preventDefault();
            content.current?.focus();
          }}
          align={align}
          sideOffset={8}
          collisionPadding={8}
          aria-label={label}
          className={cx("md-glass md-glass-float md-dropmenu", className)}
        >
          {header}
          {entries.map((entry, i) => {
            const key = `${i}`;
            if (entry.type === "separator") return <RadixMenu.Separator key={key} className="md-dropmenu-sep" />;
            if (entry.type === "label") {
              return (
                <RadixMenu.Label key={key} className="md-dropmenu-heading">
                  {entry.label}
                </RadixMenu.Label>
              );
            }
            if (entry.type === "radio") {
              return (
                <RadixMenu.Group key={key}>
                  {entry.label ? <RadixMenu.Label className="md-dropmenu-heading">{entry.label}</RadixMenu.Label> : null}
                  <RadixMenu.RadioGroup value={entry.value} onValueChange={entry.onChange}>
                    {entry.options.map(({ value, label: text, icon: Icon }) => (
                      <RadixMenu.RadioItem key={value} value={value} className="md-dropmenu-item">
                        {Icon ? <Icon size={18} /> : null}
                        <span className="md-dropmenu-text">{text}</span>
                        <RadixMenu.ItemIndicator className="md-dropmenu-check">
                          <CheckIcon size={16} />
                        </RadixMenu.ItemIndicator>
                      </RadixMenu.RadioItem>
                    ))}
                  </RadixMenu.RadioGroup>
                </RadixMenu.Group>
              );
            }
            if (entry.type === "check") {
              return (
                <RadixMenu.CheckboxItem
                  key={key}
                  className="md-dropmenu-item"
                  checked={entry.checked}
                  disabled={entry.disabled}
                  onCheckedChange={(checked) => entry.onChange(checked === true)}
                  onSelect={(event) => event.preventDefault()}
                >
                  <span className="md-dropmenu-text">{entry.label}</span>
                  <RadixMenu.ItemIndicator className="md-dropmenu-check">
                    <CheckIcon size={16} />
                  </RadixMenu.ItemIndicator>
                </RadixMenu.CheckboxItem>
              );
            }
            const Icon = entry.icon;
            return (
              <RadixMenu.Item
                key={key}
                className={cx("md-dropmenu-item", entry.danger && "md-dropmenu-danger")}
                disabled={entry.disabled}
                onSelect={entry.onSelect}
              >
                {Icon ? <Icon size={18} /> : null}
                <span className="md-dropmenu-text">{entry.label}</span>
                {entry.hint ? <span className="md-dropmenu-hint">{entry.hint}</span> : null}
              </RadixMenu.Item>
            );
          })}
        </RadixMenu.Content>
      </RadixMenu.Portal>
    </RadixMenu.Root>
  );
}

// ------------------------------------------------------------------ dialog and sheet

export interface DialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: ReactNode;
  /** Read after the title. */
  description?: ReactNode;
  children?: ReactNode;
  /** Buttons at the bottom, main one last. */
  actions?: ReactNode;
  size?: "sm" | "md" | "lg" | "xl";
  /** `dialog`: centred (a sheet from the bottom on phones); `side`: a panel from the right. */
  variant?: "dialog" | "side" | "bottom";
  className?: string;
  /** Leave the close button out (the dialog closes by its actions only). */
  hideClose?: boolean;
  /** Keep the dialog open when the backdrop is clicked. */
  modalOnly?: boolean;
}

export const Dialog = forwardRef<HTMLDivElement, DialogProps>(function Dialog(
  { open, onOpenChange, title, description, children, actions, size = "md", variant = "dialog", className, hideClose = false, modalOnly = false },
  ref,
) {
  return (
    <RadixDialog.Root open={open} onOpenChange={onOpenChange}>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className="md-veil" />
        <RadixDialog.Content
          ref={ref}
          className={cx("md-glass md-glass-float md-modal", `md-modal-${size}`, `md-modal-${variant}`, className)}
          aria-describedby={description ? undefined : undefined}
          onPointerDownOutside={modalOnly ? (event) => event.preventDefault() : undefined}
        >
          <div className="md-modal-head">
            <RadixDialog.Title className="md-modal-title">{title}</RadixDialog.Title>
            {hideClose ? null : (
              <RadixDialog.Close className="md-icon-btn md-icon-btn-plain" aria-label="Close">
                <CloseIcon />
              </RadixDialog.Close>
            )}
          </div>
          {description ? (
            <RadixDialog.Description className="md-modal-description">{description}</RadixDialog.Description>
          ) : (
            <RadixDialog.Description className="md-visually-hidden">{typeof title === "string" ? title : ""}</RadixDialog.Description>
          )}
          <div className="md-modal-body">{children}</div>
          {actions ? <div className="md-modal-actions">{actions}</div> : null}
        </RadixDialog.Content>
      </RadixDialog.Portal>
    </RadixDialog.Root>
  );
});

/** A panel from the side (or the bottom on phones) over the page. */
export function Sheet(props: Omit<DialogProps, "variant"> & { side?: "right" | "bottom" }) {
  const { side = "right", ...rest } = props;
  return <Dialog {...rest} variant={side === "bottom" ? "bottom" : "side"} />;
}
