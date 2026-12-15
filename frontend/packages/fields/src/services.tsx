// SPDX-License-Identifier: Apache-2.0
/** What relation widgets ask of the views around them: open a record, edit one in a dialog,
 * search in a dialog. The views provide these (they hold the forms and lists); a widget
 * outside any view (the gallery, a test) gets none and leaves those choices out. */

import { createContext, useContext } from "react";

/** A record as relation values hold it. */
export interface NamedRecord {
  id: number;
  display_name: string;
}

export interface RecordServices {
  /** Go to the record's form, as a step after the current one (breadcrumbs). */
  openRecord: (model: string, id: number) => void;
  /** The record's form in a dialog (`id` null: a new record, `name` its first name);
   * resolves with the record once saved, null when the dialog is closed without saving. */
  editRecord: (
    model: string,
    id: number | null,
    options?: { name?: string; title?: string; context?: Record<string, unknown> },
  ) => Promise<NamedRecord | null>;
  /** A list of the model's records in a dialog, searched for `text` within `domain`;
   * resolves with the records picked (none when closed). */
  searchRecords: (
    model: string,
    options: { title: string; text: string; domain: unknown[]; multiple?: boolean; exclude?: number[]; context?: Record<string, unknown> },
  ) => Promise<NamedRecord[]>;
}

export const RecordServicesContext = createContext<RecordServices | null>(null);

export function useRecordServices(): RecordServices | null {
  return useContext(RecordServicesContext);
}
