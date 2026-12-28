// SPDX-License-Identifier: Apache-2.0
/** Files shown over the page they are in (`FileViewer`): pictures, films, sound, PDF and plain
 * text, one after the other. `FileLink` opens it, and stays a link: with Ctrl or the middle
 * button it opens a tab, and a file that cannot be shown is downloaded. */

import * as RadixDialog from "@radix-ui/react-dialog";
import { type MouseEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { cx } from "./cx";
import { formatBytes } from "./file";
import { ChevronLeftIcon, ChevronRightIcon, CloseIcon, DownloadIcon, ExternalIcon, FileIcon } from "./icons";
import { usePhone } from "./media";
import { useOpenSheet, useSwipeSideways } from "./sheets";

export interface ViewedFile {
  name: string;
  /** Its MIME type, as the server says. */
  type: string;
  size?: number | null;
  /** Where the browser reads it, and where it saves it from. */
  src: string;
  download: string;
}

export type FileKind = "image" | "video" | "audio" | "pdf" | "text";

const PICTURE = /^image\/(png|jpe?g|gif|webp|avif|bmp)$/;
const TEXT = /^(text\/(plain|csv|markdown)|application\/json)$/;
/** Longer texts are for an editor, not for a look. */
const MOST_TEXT = 1_000_000;

const plays = (tag: "video" | "audio", type: string) => Boolean(document.createElement(tag).canPlayType?.(type));

/** Apple's phones and tablets draw only the first page of a PDF inside a page. */
const isTouchApple = () => /iPhone|iPad/.test(navigator.userAgent) || (/Mac OS/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);

/** How this browser can show a file in the page; `null` when it cannot. Types a browser would
 * run (HTML, SVG) are never shown. */
export function fileKind({ type: given, size }: Pick<ViewedFile, "type" | "size">): FileKind | null {
  const type = (given || "").split(";")[0].trim().toLowerCase();
  if (PICTURE.test(type)) return "image";
  if (type === "application/pdf") return navigator.pdfViewerEnabled && !isTouchApple() ? "pdf" : null;
  if (TEXT.test(type)) return (size ?? 0) <= MOST_TEXT ? "text" : null;
  if (type.startsWith("video/")) return plays("video", type) ? "video" : null;
  if (type.startsWith("audio/")) return plays("audio", type) ? "audio" : null;
  return null;
}

function TextFile({ file, onFail }: { file: ViewedFile; onFail: () => void }) {
  const [text, setText] = useState<string | null>(null);
  const fail = useRef(onFail);
  fail.current = onFail;
  useEffect(() => {
    const stop = new AbortController();
    fetch(file.src, { credentials: "same-origin", signal: stop.signal })
      .then((answer) => (answer.ok ? answer.text() : Promise.reject(new Error(String(answer.status)))))
      .then(setText)
      .catch(() => stop.signal.aborted || fail.current());
    return () => stop.abort();
  }, [file.src]);
  // it scrolls, so it can be reached by keyboard
  return <pre className="md-viewer-text" tabIndex={0} aria-label={file.name}>{text ?? "Loading…"}</pre>;
}

function Shown({ file, onFail, zoomed, setZoomed }: { file: ViewedFile; onFail: () => void; zoomed: boolean; setZoomed: (zoomed: boolean) => void }) {
  switch (fileKind(file)) {
    case "image":
      return (
        <button type="button" className="md-viewer-picture" data-zoomed={zoomed || undefined} aria-pressed={zoomed} aria-label={zoomed ? "Fit to the screen" : "Show in full size"} onClick={() => setZoomed(!zoomed)}>
          <img src={file.src} alt={file.name} onError={onFail} />
        </button>
      );
    case "video":
      return <video className="md-viewer-film" src={file.src} controls autoPlay playsInline aria-label={file.name} onError={onFail} />;
    case "audio":
      return <audio className="md-viewer-sound" src={file.src} controls autoPlay aria-label={file.name} onError={onFail} />;
    case "pdf":
      return <iframe className="md-viewer-page" src={file.src} title={file.name} />;
    case "text":
      return <TextFile file={file} onFail={onFail} />;
    default:
      return null;
  }
}

export interface FileViewerProps {
  files: ViewedFile[];
  /** The one shown; `null`: closed. */
  index: number | null;
  /** Another one, or `null` to close. */
  onIndex: (index: number | null) => void;
}

export function FileViewer({ files, index, onIndex }: FileViewerProps) {
  const phone = usePhone();
  const file = index === null ? undefined : files[index];
  const [failed, setFailed] = useState<string | null>(null);
  const [zoomed, setZoomed] = useState(false);
  useEffect(() => {
    setFailed(null);
    setZoomed(false);
  }, [index]);
  const close = () => onIndex(null);
  useOpenSheet(phone && Boolean(file), close);
  const go = (by: number) => {
    const next = (index ?? 0) + by;
    if (next >= 0 && next < files.length) onIndex(next);
  };
  const swipe = useSwipeSideways(go, files.length > 1 && !zoomed);
  if (!file || index === null) return null;
  return (
    <RadixDialog.Root open onOpenChange={(open) => open || close()}>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className="md-veil md-viewer-veil" />
        <RadixDialog.Content
          className="md-viewer"
          aria-describedby={undefined}
          onKeyDown={(event) => {
            // in a film or a text the arrows move that
            if ((event.target as Element).closest("video, audio, pre")) return;
            if (event.key === "ArrowLeft") go(-1);
            if (event.key === "ArrowRight") go(1);
          }}
          {...swipe}
        >
          <div className="md-viewer-head md-glass md-capsule">
            <RadixDialog.Title className="md-viewer-name">{file.name}</RadixDialog.Title>
            <span className="md-viewer-note">
              {[files.length > 1 ? `${index + 1} of ${files.length}` : "", formatBytes(file.size)].filter(Boolean).join(" · ")}
            </span>
            <a className="md-icon-btn md-icon-btn-plain" href={file.src} target="_blank" rel="noopener" aria-label="Open in a new tab" title="Open in a new tab">
              <ExternalIcon />
            </a>
            <a className="md-icon-btn md-icon-btn-plain" href={file.download} aria-label="Download" title="Download">
              <DownloadIcon />
            </a>
            <RadixDialog.Close className="md-icon-btn md-icon-btn-plain" aria-label="Close" title="Close">
              <CloseIcon />
            </RadixDialog.Close>
          </div>
          {/* a press beside the file closes, as it does beside a dialog */}
          <div className="md-viewer-stage" data-zoomed={zoomed || undefined} onClick={(event) => event.target === event.currentTarget && close()}>
            {failed === file.src ? (
              <div className="md-viewer-failed" role="alert">
                <FileIcon size={32} />
                <p>This file cannot be shown here. Download it to open it with another program.</p>
              </div>
            ) : (
              <Shown key={file.src} file={file} onFail={() => setFailed(file.src)} zoomed={zoomed} setZoomed={setZoomed} />
            )}
          </div>
          {files.length > 1 ? (
            <>
              <button type="button" className="md-icon-btn md-glass md-viewer-before" aria-label="Previous file" disabled={index === 0} onClick={() => go(-1)}>
                <ChevronLeftIcon />
              </button>
              <button type="button" className="md-icon-btn md-glass md-viewer-after" aria-label="Next file" disabled={index === files.length - 1} onClick={() => go(1)}>
                <ChevronRightIcon />
              </button>
            </>
          ) : null}
        </RadixDialog.Content>
      </RadixDialog.Portal>
    </RadixDialog.Root>
  );
}

/** The links of some files that belong together, and the viewer they open. */
export function FileLinks({ files, className, children }: {
  files: (ViewedFile & { id: number })[];
  className?: string;
  /** What a file's link shows, and its class. */
  children: (file: ViewedFile & { id: number }) => { className?: string; content: ReactNode };
}) {
  const [shown, setShown] = useState<number | null>(null);
  const showable = files.filter((file) => fileKind(file));
  const open = (event: MouseEvent, id: number) => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return; // a tab, a window, a download
    event.preventDefault();
    setShown(showable.findIndex((file) => file.id === id));
  };
  return (
    <div className={className}>
      {files.map((file) => {
        const { className: own, content } = children(file);
        // a PDF this page cannot show: the browser can, in a tab
        const elsewhere = file.type === "application/pdf";
        return fileKind(file) || elsewhere ? (
          <a key={file.id} data-file href={file.src} target="_blank" rel="noopener" className={cx(own)} onClick={fileKind(file) ? (event) => open(event, file.id) : undefined}>
            {content}
          </a>
        ) : (
          <a key={file.id} data-file href={file.download} className={cx(own)}>
            {content}
          </a>
        );
      })}
      <FileViewer files={showable} index={shown} onIndex={setShown} />
    </div>
  );
}
