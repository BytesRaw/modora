// SPDX-License-Identifier: Apache-2.0
/** The files of a record (the chatter's *Files*): all of them, whether they came with a message,
 * by email or were added here, which posts and emails nothing. */

import { t } from "@modora/i18n";
import { call, uploadFile } from "@modora/core";
import { Button, cx, FileIcon, fileKind, FileLinks, formatBytes, IconButton, TrashIcon, UploadIcon, useConfirm } from "@modora/ui";
import { useRef, useState } from "react";

export interface RecordFile {
  id: number;
  name: string;
  mimetype: string;
  size: number;
  author: string;
  date: string | null;
  /** The user added it, or is an administrator, and it did not go by email. */
  deletable: boolean;
}

export function ChatterFiles({ model, id, context, files, canAdd, when, onChange }: {
  model: string;
  id: number;
  context?: Record<string, unknown>;
  files: RecordFile[];
  canAdd: boolean;
  when: (date: string | null) => string;
  onChange: () => Promise<unknown>;
}) {
  const confirm = useConfirm();
  const picker = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [dropping, setDropping] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const known = new Map(files.map((file) => [file.id, file]));

  const add = async (chosen: File[]) => {
    if (!chosen.length || busy) return;
    setBusy(true);
    setError(null);
    try {
      const sent = await Promise.allSettled(chosen.map(uploadFile));
      const ids = sent.flatMap((one) => (one.status === "fulfilled" ? [one.value] : []));
      if (ids.length) await call(model, "files_add", { ids: [id], args: [ids], context });
      const failed = sent.find((one) => one.status === "rejected");
      if (failed) setError((failed.reason as Error).message);
      await onChange();
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const remove = (file: RecordFile) =>
    confirm({
      title: t("Delete {file}?", { file: file.name }),
      message: t("It is removed from the record for everyone, also from the message it came with. This cannot be undone."),
      confirmLabel: t("Delete"),
      tone: "danger",
      action: async () => {
        await call(model, "file_delete", { ids: [id], args: [file.id], context });
        await onChange();
      },
    });

  return (
    <div
      className="md-composer md-record-files"
      role="group"
      aria-label={t("Files")}
      data-dropping={dropping || undefined}
      onDragOver={(event) => {
        if (!canAdd || !event.dataTransfer.types.includes("Files")) return;
        event.preventDefault();
        setDropping(true);
      }}
      onDragLeave={(event) => !event.currentTarget.contains(event.relatedTarget as Node | null) && setDropping(false)}
      onDrop={(event) => {
        setDropping(false);
        if (!canAdd || !event.dataTransfer.files.length) return;
        event.preventDefault();
        void add([...event.dataTransfer.files]);
      }}
    >
      {files.length ? (
        <FileLinks
          className="md-file-rows"
          label={t("Files of the record")}
          files={files.map(({ id: key, name, mimetype, size }) => ({ id: key, name, size, type: mimetype, src: `/web/content/${key}`, download: `/web/content/${key}?download=1` }))}
          beside={({ id: key }) => {
            const file = known.get(key);
            return file?.deletable ? <IconButton icon={TrashIcon} label={t("Delete {file}", { file: file.name })} onClick={() => remove(file)} /> : null;
          }}
        >
          {(file) => {
            const about = known.get(file.id);
            return {
              className: "md-file-row",
              content: (
                <>
                  <span className={cx("md-file-thumb", fileKind(file) === "image" && "md-file-picture")} aria-hidden="true">
                    {fileKind(file) === "image" ? <img src={file.src} alt="" loading="lazy" /> : <FileIcon size={18} />}
                  </span>
                  <span className="md-file-row-text">
                    <strong>{file.name}</strong>
                    <small>{[about?.author, when(about?.date ?? null), formatBytes(file.size)].filter(Boolean).join(" · ")}</small>
                  </span>
                </>
              ),
            };
          }}
        </FileLinks>
      ) : (
        <p className="md-record-files-none">{canAdd ? t("No files yet. Drop them here or choose them.") : t("No files yet.")}</p>
      )}
      {error ? (
        <div className="md-error" role="alert">
          {error}
        </div>
      ) : null}
      {canAdd ? (
        <div className="md-composer-buttons">
          <input
            ref={picker}
            type="file"
            multiple
            hidden
            aria-label={t("Files to add")}
            onChange={(event) => {
              void add([...(event.target.files ?? [])]);
              event.target.value = "";
            }}
          />
          <Button icon={UploadIcon} loading={busy} onClick={() => picker.current?.click()}>
            {t("Add files")}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
