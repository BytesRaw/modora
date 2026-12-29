// SPDX-License-Identifier: Apache-2.0
/** Binary and image fields. A form reads a file field as the size of its content in bytes;
 * the content itself is read from `/web/content`, and a new file is sent as base64. */

import { t } from "@modora/i18n";
import { FileField, ImageField as ImageInput, initialsOf } from "@modora/ui";
import { labelOf } from "./basic";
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

/** What a file field's value says: a new file (base64 text), a stored one (its size, or
 * `true` where the size was not read) or none. */
function fileState(value: unknown): { pending: boolean; stored: boolean; size: number | null } {
  if (typeof value === "string" && value.length > 0) return { pending: true, stored: false, size: Math.floor((value.length * 3) / 4) };
  if (typeof value === "number") return { pending: false, stored: value > 0, size: value };
  return { pending: false, stored: value === true, size: null };
}

export function BinaryField(props: FieldProps) {
  const { readonly, onChange, value, attrs, record, invalid } = props;
  const label = labelOf(props);
  const { pending, stored, size } = fileState(value);
  // `filename="<field>"` names the field holding the file's name
  const named = attrs.filename ? record.values[attrs.filename] : null;
  const fileName = pending || stored ? (typeof named === "string" && named ? named : label) : null;
  return (
    <FileField
      label={label}
      fileName={fileName}
      size={size}
      href={stored ? contentUrl(props, true) : null}
      note={pending ? t("Ready to save") : undefined}
      readOnly={readonly}
      invalid={invalid}
      accept={attrs.options?.accept}
      onFile={async (file) => onChange(await readBase64(file))}
      onRemove={() => onChange(false)}
    />
  );
}

export function ImageField(props: FieldProps) {
  const { readonly, onChange, value, attrs, record } = props;
  const label = labelOf(props);
  const { pending, stored } = fileState(value);
  // not read (undefined): try the address; read or set empty: no picture to ask for
  const src = pending ? `data:image/*;base64,${value}` : stored || value === undefined ? contentUrl(props) : null;
  const name = String(record.values.name || record.values.display_name || "");
  const size = Number(attrs.options?.size ?? 96);
  return (
    <ImageInput
      label={label}
      src={src}
      size={size}
      round={Boolean(attrs.options?.round)}
      fallback={name ? <span className="md-image-initials" style={{ fontSize: size / 2.6 }}>{initialsOf(name)}</span> : undefined}
      readOnly={readonly}
      onFile={async (file) => onChange(await readBase64(file))}
      onRemove={() => onChange(false)}
    />
  );
}
