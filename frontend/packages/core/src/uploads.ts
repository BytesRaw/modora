// SPDX-License-Identifier: Apache-2.0
/** Files that go with a message: sent to the server as they are chosen, and part of the message
 * once it is posted with their ids (`attachment_ids`). */

import { t } from "@modora/i18n";
import { type Dispatch, type SetStateAction, useRef, useState } from "react";
import { call, connection, PAGE, RpcError } from "./rpc";

/** Send a file; its attachment belongs to the user, and to no record until it is posted. */
export async function uploadFile(file: File): Promise<number> {
  const form = new FormData();
  form.append("file", file, file.name);
  const headers: Record<string, string> = { "X-Modora-Client": PAGE };
  if (connection.csrfToken) headers["X-CSRF-Token"] = connection.csrfToken;
  if (connection.database) headers["X-Modora-Database"] = connection.database;
  const response = await fetch("/web/upload", { method: "POST", headers, credentials: "same-origin", body: form });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new RpcError(data?.error?.message ?? t("Could not send {file}", { file: file.name }), "UploadError", response.status);
  return (data as { id: number }[])[0].id;
}

export interface UploadedFile {
  key: number;
  name: string;
  size: number;
  /** null: on its way. */
  id: number | null;
}

export interface Uploads {
  files: UploadedFile[];
  /** To empty the list once it is posted, and to put it back when that failed. */
  setFiles: Dispatch<SetStateAction<UploadedFile[]>>;
  /** Whether some are still on their way. */
  uploading: boolean;
  add: (files: Iterable<File>) => void;
  /** Leave one out: it is deleted. */
  remove: (key: number) => void;
}

export function useUploads(onError: (error: unknown) => void): Uploads {
  const [files, setFiles] = useState<UploadedFile[]>([]);
  const next = useRef(0);
  /** Left out while on their way: deleted when they arrive. */
  const left = useRef(new Set<number>());
  const forget = (id: number) => void call("sys.attachment", "unlink", { ids: [id] }).catch(() => undefined);
  const add = (list: Iterable<File>) => {
    for (const file of list) {
      const key = ++next.current;
      setFiles((all) => [...all, { key, name: file.name, size: file.size, id: null }]);
      uploadFile(file).then(
        (id) => {
          if (left.current.delete(key)) forget(id);
          else setFiles((all) => all.map((entry) => (entry.key === key ? { ...entry, id } : entry)));
        },
        (error) => {
          setFiles((all) => all.filter((entry) => entry.key !== key));
          if (!left.current.delete(key)) onError(error);
        },
      );
    }
  };
  const remove = (key: number) => {
    const file = files.find((entry) => entry.key === key);
    if (!file) return;
    setFiles((all) => all.filter((entry) => entry.key !== key));
    if (file.id === null) left.current.add(key);
    else forget(file.id);
  };
  return { files, setFiles, uploading: files.some((file) => file.id === null), add, remove };
}
