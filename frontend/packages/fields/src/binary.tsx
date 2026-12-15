// SPDX-License-Identifier: Apache-2.0
/** Binary and image fields: content is read from `/web/content`, uploads are base64. */

import { useState } from "react";
import type { FieldProps } from "./types";

function readBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1] ?? "");
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

/** The address of the stored content; `write_date` (read with file fields) versions it, so
 * the browser fetches it again once the record changed (saved here, by Ora or elsewhere). */
function contentUrl({ record, name }: FieldProps, download = false): string | null {
  if (!record.id) return null;
  const query = new URLSearchParams();
  if (record.values.write_date) query.set("v", String(record.values.write_date));
  if (download) query.set("download", "1");
  const search = query.toString();
  return `/web/content/${record.model}/${record.id}/${name}${search ? `?${search}` : ""}`;
}

export function BinaryField(props: FieldProps) {
  const { readonly, onChange, value, name, field } = props;
  const url = contentUrl(props, true);
  const pending = typeof value === "string" && value.length > 0;
  return (
    <span className="md-binary">
      {url && !pending ? (
        <a href={url} className="md-link">
          Download
        </a>
      ) : null}
      {pending ? <span className="md-value">File ready to save</span> : null}
      {readonly ? null : (
        <input
          type="file"
          name={name}
          aria-label={field.string}
          onChange={async (event) => {
            const file = event.target.files?.[0];
            if (file) onChange(await readBase64(file));
          }}
        />
      )}
    </span>
  );
}

export function ImageField(props: FieldProps) {
  const { readonly, onChange, value, name, field, attrs } = props;
  const url = contentUrl(props);
  const pending = typeof value === "string" && value.length > 0;
  const size = attrs.options?.size ?? 96;
  const src = pending ? `data:image/*;base64,${value}` : url;
  const [failed, setFailed] = useState<string | null>(null);
  const initial = String(props.record.values.name || props.record.values.display_name || "?").slice(0, 1);
  return (
    <span className="md-image">
      {src && failed !== src ? (
        <img src={src} alt={field.string} width={size} height={size} onError={() => setFailed(src)} />
      ) : (
        <span className="md-avatar" style={{ width: size, height: size, fontSize: size / 2 }} aria-hidden="true">
          {initial.toUpperCase()}
        </span>
      )}
      {readonly ? null : (
        <input
          type="file"
          accept="image/*"
          name={name}
          aria-label={field.string}
          onChange={async (event) => {
            const file = event.target.files?.[0];
            if (file) onChange(await readBase64(file));
          }}
        />
      )}
    </span>
  );
}
