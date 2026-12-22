// SPDX-License-Identifier: Apache-2.0
/** View descriptions from `get_views` (ARCHITECTURE §6). */

import { call } from "./rpc";

export interface ArchNode {
  tag: string;
  attrs: Record<string, any>;
  children: ArchNode[];
}

export interface FieldInfo {
  type: string;
  string: string;
  help: string | null;
  required: boolean;
  readonly: boolean;
  store: boolean;
  /** Usable in a domain: stored, or computed with a search method. */
  searchable?: boolean;
  sortable: boolean;
  groupable: boolean;
  /** Changing it in a form may change other fields (the form calls `onchange`). */
  on_change?: boolean;
  relation?: string;
  relation_field?: string;
  selection?: [string, string][];
  digits?: [number, number];
  size?: number;
  related?: string;
  /** A text kept per language (`translate=True`). */
  translate?: boolean;
}

export type Fields = Record<string, FieldInfo>;

/** What the user may do with a model's records; `"some"`: a record rule decides for each
 * record (`record_access` tells). The server checks every call; this is what to offer. */
export interface Access {
  create: boolean;
  write: boolean | "some";
  unlink: boolean | "some";
}

export const FULL_ACCESS: Access = { create: true, write: true, unlink: true };

/** A method lists offer for the selected records (`@api.batch_action`). */
export interface BatchAction {
  name: string;
  string: string;
  icon: string | null;
  confirm: string | null;
}

export interface ViewDescription {
  views: Record<string, { id: number | null; model: string; arch: ArchNode }>;
  /** `rec_name`: the field a name typed for a new record goes to, if the model has one. */
  models: Record<string, { fields: Fields; access?: Access; rec_name?: string | null; batch_actions?: BatchAction[] }>;
}

export function loadViews(model: string, types: string[]): Promise<ViewDescription> {
  return call<ViewDescription>(model, "get_views", {
    args: [types.map((type) => [null, type])],
  });
}
