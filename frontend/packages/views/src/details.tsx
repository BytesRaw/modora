// SPDX-License-Identifier: Apache-2.0
/** *Record details* of a form's menu: ids, who made the record and who changed it last. */

import { call, type FieldInfo } from "@modora/core";
import { formatValue } from "@modora/fields";
import { Dialog } from "@modora/ui";
import { useQuery } from "@tanstack/react-query";

interface Details {
  id: number;
  model: string;
  external_ids: string[];
  create_uid: string | null;
  create_date: string | null;
  write_uid: string | null;
  write_date: string | null;
}

export function RecordDetails({ model, id, onClose }: { model: string; id: number; onClose: () => void }) {
  const details = useQuery({
    queryKey: ["record-details", model, id],
    queryFn: () => call<Details>(model, "record_details", { ids: [id] }),
    gcTime: 0,
  });
  const about = details.data;
  const when = (user: string | null, date: string | null) => [user, date ? formatValue({ type: "datetime" } as FieldInfo, date) : null].filter(Boolean).join(", ") || "Not recorded";
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()} title="Record details" size="sm">
      {details.error ? (
        <p className="md-error" role="alert">
          {(details.error as Error).message}
        </p>
      ) : about ? (
        <dl className="md-details">
          <dt>Id</dt>
          <dd>{about.id}</dd>
          <dt>Model</dt>
          <dd>{about.model}</dd>
          <dt>External id</dt>
          <dd>{about.external_ids.join(", ") || "None"}</dd>
          <dt>Created</dt>
          <dd>{when(about.create_uid, about.create_date)}</dd>
          <dt>Changed</dt>
          <dd>{when(about.write_uid, about.write_date)}</dd>
        </dl>
      ) : null}
    </Dialog>
  );
}
