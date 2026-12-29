// SPDX-License-Identifier: Apache-2.0
/** How the buttons of views look and what they ask first. */

import { t } from "@modora/i18n";
import type { ArchNode } from "@modora/core";
import type { ButtonVariant, ConfirmOptions } from "@modora/ui";

/** The look of a view button from its `class` (`md-primary`, `md-danger`, `md-link`). */
export function variantOf(node: ArchNode, fallback: ButtonVariant = "plain"): ButtonVariant {
  const names = String(node.attrs.class ?? "").split(/\s+/);
  if (names.includes("md-primary") || names.includes("btn-primary")) return "primary";
  if (names.includes("md-danger")) return "danger";
  if (names.includes("md-link")) return "link";
  return fallback;
}

/** The question a button's `confirm` text asks: "Question? What follows." is split into the
 * title and the message; a plain statement becomes the message under "<Label>?". Words of
 * destruction (deleted, erased, cannot be undone) make it a danger question. */
export function buttonQuestion(node: ArchNode): ConfirmOptions {
  const text = String(node.attrs.confirm).trim();
  const label = String(node.attrs.string ?? t("Confirm"));
  const ask = text.indexOf("?");
  const [title, message] = ask >= 0 ? [text.slice(0, ask + 1), text.slice(ask + 1).trim()] : [`${label}?`, text];
  const danger = /undone|delet|eras|remov/i.test(text);
  return { title, message: message || undefined, confirmLabel: label, tone: danger ? "danger" : "primary" };
}
