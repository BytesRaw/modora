// SPDX-License-Identifier: Apache-2.0
/** A stored file (`FileField`: name, size, download, replace, remove, a drop area when empty)
 * and a picture (`ImageField`: preview, replace, remove). Files arrive by the button or by
 * dropping them; the field hands the `File` on and knows nothing about where it goes. */

import { locale as pageLocale, t } from "@modora/i18n";
import { type DragEvent, useId, useRef, useState } from "react";
import { cx } from "./cx";
import { IconButton } from "./button";
import { CameraIcon, CloseIcon, DownloadIcon, FileIcon, ImageIcon, PencilIcon, TrashIcon, UploadIcon } from "./icons";
import { useMedia } from "./media";

/** "12.5 kB", "3.1 MB". */
export function formatBytes(bytes: number | null | undefined, locale = pageLocale()): string {
  if (bytes === null || bytes === undefined || Number.isNaN(bytes)) return "";
  const units = ["B", "kB", "MB", "GB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1000 && unit < units.length - 1) {
    value /= 1000;
    unit++;
  }
  const digits = unit === 0 || value >= 100 ? 0 : 1;
  return `${new Intl.NumberFormat(locale, { maximumFractionDigits: digits }).format(value)} ${units[unit]}`;
}

function useDrop(onFile: (file: File) => void, enabled: boolean) {
  const [over, setOver] = useState(false);
  return {
    over,
    handlers: enabled
      ? {
          onDragOver: (event: DragEvent) => {
            if (!event.dataTransfer.types.includes("Files")) return;
            event.preventDefault();
            setOver(true);
          },
          onDragLeave: () => setOver(false),
          onDrop: (event: DragEvent) => {
            event.preventDefault();
            setOver(false);
            const file = event.dataTransfer.files?.[0];
            if (file) onFile(file);
          },
        }
      : {},
  };
}

export interface FileFieldProps {
  label: string;
  /** The stored file's name, or null when there is none. */
  fileName: string | null;
  size?: number | null;
  /** Where the stored file downloads from. */
  href?: string | null;
  /** A file was chosen or dropped. */
  onFile?: (file: File) => void;
  onRemove?: () => void;
  readOnly?: boolean;
  disabled?: boolean;
  accept?: string;
  /** Shown instead of the size: "Ready to save". */
  note?: string;
  invalid?: boolean;
}

export function FileField({ label, fileName, size, href, onFile, onRemove, readOnly = false, disabled = false, accept, note, invalid = false }: FileFieldProps) {
  const input = useRef<HTMLInputElement>(null);
  const id = useId();
  const editable = !readOnly && !disabled && Boolean(onFile);
  const { over, handlers } = useDrop((file) => onFile?.(file), editable);
  const picker = (
    <input
      ref={input}
      id={id}
      type="file"
      className="md-visually-hidden"
      accept={accept}
      tabIndex={-1}
      aria-hidden="true"
      onChange={(event) => {
        const file = event.target.files?.[0];
        if (file) onFile?.(file);
        event.target.value = "";
      }}
    />
  );
  if (!fileName) {
    if (!editable) return <span className="md-value-empty">{t("None")}</span>;
    return (
      <>
        <button
          type="button"
          className={cx("md-dropzone", over && "md-dropzone-over")}
          data-invalid={invalid || undefined}
          aria-label={t("Upload {label}", { label })}
          onClick={() => input.current?.click()}
          {...handlers}
        >
          <UploadIcon size={18} />
          <span>{t("Drop a file or choose one")}</span>
        </button>
        {picker}
      </>
    );
  }
  return (
    <div className={cx("md-file", over && "md-dropzone-over")} data-invalid={invalid || undefined} {...handlers}>
      <FileIcon />
      <span className="md-file-text">
        <span className="md-file-name">{fileName}</span>
        {note || size !== undefined ? <span className="md-file-meta">{note ?? formatBytes(size)}</span> : null}
      </span>
      {href ? (
        <a className="md-icon-btn md-icon-btn-primary" href={href} aria-label={t("Download {fileName}", { fileName })} title={t("Download")} download>
          <DownloadIcon />
        </a>
      ) : null}
      {editable ? (
        <>
          <button type="button" className="md-icon-btn md-icon-btn-primary" aria-label={t("Replace {label}", { label })} title={t("Replace")} onClick={() => input.current?.click()}>
            <UploadIcon />
          </button>
          {onRemove ? (
            <button type="button" className="md-icon-btn md-icon-btn-danger" aria-label={t("Remove {label}", { label })} title={t("Remove")} onClick={onRemove}>
              <TrashIcon />
            </button>
          ) : null}
          {picker}
        </>
      ) : null}
    </div>
  );
}

/** A file chosen for a message that is being written, in a `md-say-files` list. */
export function ChosenFile({ name, size, sending, onRemove }: { name: string; size: number; sending: boolean; onRemove: () => void }) {
  return (
    <li data-busy={sending || undefined}>
      <FileIcon size={16} />
      <span>{name}</span>
      <small>{sending ? t("Sending…") : formatBytes(size)}</small>
      <IconButton icon={CloseIcon} label={t("Leave out {name}", { name })} onClick={onRemove} />
    </li>
  );
}

export interface ImageFieldProps {
  label: string;
  src: string | null;
  /** What shows without a picture: initials, an icon. */
  fallback?: React.ReactNode;
  size?: number;
  onFile?: (file: File) => void;
  onRemove?: () => void;
  readOnly?: boolean;
  disabled?: boolean;
  round?: boolean;
}

export function ImageField({ label, src, fallback, size = 96, onFile, onRemove, readOnly = false, disabled = false, round = false }: ImageFieldProps) {
  const input = useRef<HTMLInputElement>(null);
  const camera = useRef<HTMLInputElement>(null);
  const handheld = useMedia("(pointer: coarse)");
  const [failed, setFailed] = useState<string | null>(null);
  const editable = !readOnly && !disabled && Boolean(onFile);
  const { over, handlers } = useDrop((file) => onFile?.(file), editable);
  const shown = src && failed !== src;
  return (
    <div className={cx("md-image-field", round && "md-image-round", over && "md-dropzone-over")} style={{ "--md-image-size": `${size}px` } as React.CSSProperties} {...handlers}>
      <span className="md-image-frame">
        {shown ? <img src={src} alt={label} onError={() => setFailed(src)} /> : (fallback ?? <ImageIcon size={Math.round(size / 3)} />)}
      </span>
      {editable ? (
        <span className="md-image-actions">
          <button type="button" className="md-icon-btn md-icon-btn-primary" aria-label={shown ? t("Replace {label}", { label }) : t("Upload {label}", { label })} title={shown ? t("Replace") : t("Upload")} onClick={() => input.current?.click()}>
            {shown ? <PencilIcon /> : <UploadIcon />}
          </button>
          {shown && onRemove ? (
            <button type="button" className="md-icon-btn md-icon-btn-danger" aria-label={t("Remove {label}", { label })} title={t("Remove")} onClick={onRemove}>
              <TrashIcon />
            </button>
          ) : null}
          {handheld ? (
            <button type="button" className="md-icon-btn md-icon-btn-primary" aria-label={t("Take a picture for {label}", { label })} title={t("Take a picture")} onClick={() => camera.current?.click()}>
              <CameraIcon />
            </button>
          ) : null}
          {/* the second one opens the camera at once: the picker of some phones has none */}
          {[input, camera].slice(0, handheld ? 2 : 1).map((ref) => (
            <input
              key={ref === camera ? "camera" : "file"}
              ref={ref}
              type="file"
              accept="image/*"
              capture={ref === camera ? "environment" : undefined}
              className="md-visually-hidden"
              tabIndex={-1}
              aria-hidden="true"
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) onFile?.(file);
                event.target.value = "";
              }}
            />
          ))}
        </span>
      ) : null}
    </div>
  );
}
