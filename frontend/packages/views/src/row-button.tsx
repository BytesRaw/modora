// SPDX-License-Identifier: Apache-2.0
/** The buttons of records shown among others: in the rows of a list, on cards, on the lines
 * of a form. Each works on its own record, once at a time. */

import { type Action, actionOf, type ArchNode, call, type OnAction } from "@modora/core";
import { evalFlag, type Scope } from "@modora/expr";
import { Button, iconFor, useConfirm, useToast } from "@modora/ui";
import { useQueryClient } from "@tanstack/react-query";
import { buttonQuestion, variantOf } from "./buttons";
import { useRunning } from "./running";

export interface RowButtonProps {
  node: ArchNode;
  model: string;
  /** The record it works on; one that is not saved has no id yet. */
  id: number | null;
  context: Record<string, unknown>;
  onAction?: OnAction;
  disabled?: boolean;
  /** After it ran; without it the records of the model are read again. */
  onDone?: () => Promise<unknown> | void;
}

export function RowButton({ node, model, id, context, onAction, disabled, onDone }: RowButtonProps) {
  const client = useQueryClient();
  const toast = useToast();
  const confirm = useConfirm();
  const { running, run } = useRunning<ArchNode>();
  const press = async () => {
    if (!id) return;
    if (node.attrs.confirm && !(await confirm(buttonQuestion(node)))) return;
    try {
      if (node.attrs.type === "action") {
        if ((await onAction?.(actionOf(node), { from: { model, id } })) !== true) return;
      } else {
        const result = await call<unknown>(model, node.attrs.name, { ids: [id], context });
        if (result && typeof result === "object" && "type" in result) await onAction?.(result as Action);
      }
      await (onDone ? onDone() : client.invalidateQueries({ queryKey: ["records", model] }));
    } catch (err) {
      toast.show({ message: err instanceof Error ? err.message : String(err), tone: "danger" });
    }
  };
  const icon = typeof node.attrs.icon === "string" && /^[a-z][a-z-]*$/.test(node.attrs.icon) ? iconFor(node.attrs.icon) : undefined;
  return (
    <Button
      size="sm"
      variant={variantOf(node)}
      icon={icon}
      title={node.attrs.help}
      loading={running !== null}
      disabled={disabled || !id}
      onPointerDown={(event) => event.stopPropagation()}
      onClick={(event) => {
        event.stopPropagation();
        void run(node, press);
      }}
    >
      {node.attrs.string ?? node.attrs.name}
    </Button>
  );
}

/** The buttons of a list, which stand together at the end of its rows. */
export const rowButtons = (arch: ArchNode): ArchNode[] => arch.children.filter((node) => node.tag === "button" && node.attrs.invisible !== true);

/** Those of one record: the ones its values do not hide. */
export function RowButtons({ nodes, scope, ...rest }: Omit<RowButtonProps, "node"> & { nodes: ArchNode[]; scope: Scope }) {
  const shown = nodes.filter((node) => !evalFlag(node.attrs.invisible, scope));
  if (!shown.length) return null;
  return (
    <div className="md-row-buttons">
      {shown.map((node, i) => <RowButton key={node.attrs.name ?? i} node={node} {...rest} />)}
    </div>
  );
}
