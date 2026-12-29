// SPDX-License-Identifier: Apache-2.0
/** Files shown over the page they are in (`FileViewer`): pictures, films, sound, PDF and plain
 * text (a CSV as a table), one after the other. Pictures and texts can be made larger: with the
 * wheel (Ctrl and the wheel over a text), two fingers, the buttons, or + and -; a large picture is
 * moved by dragging it. `FileLink` opens it, and stays a link: with Ctrl or the middle
 * button it opens a tab, and a file that cannot be shown is downloaded. */

import { lineKey, locale, t } from "@modora/i18n";
import * as RadixDialog from "@radix-ui/react-dialog";
import { type CSSProperties, type MouseEvent, type PointerEvent, type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { csvRows } from "./csv";
import { cx } from "./cx";
import { formatBytes } from "./file";
import { ChevronLeftIcon, ChevronRightIcon, CloseIcon, DownloadIcon, ExternalIcon, FileIcon, MinusIcon, PlusIcon } from "./icons";
import { usePhone } from "./media";
import { useOpenSheet, useSwipeSideways } from "./sheets";
import { FIT, keptIn, MOST_ZOOM, wheelFactor, type Zoomed, zoomedTo } from "./zoom";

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
const TEXT = /^(text\/(plain|csv|tab-separated-values|markdown|x-[\w.+-]+)|application\/(json|yaml|x-yaml|toml))$/;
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

const isTable = (type: string) => /^text\/(csv|tab-separated-values)\b/.test(type);
/** A longer table is for a spreadsheet. */
const MOST_ROWS = 1_000;

function Table({ text }: { text: string }) {
  const { rows, more } = useMemo(() => csvRows(text, MOST_ROWS + 1), [text]);
  const [head = [], ...body] = rows;
  return (
    <>
      <table>
        <thead>
          <tr>
            {head.map((value, i) => (
              <th key={i}>{value}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {body.map((row, i) => (
            <tr key={i}>
              {row.map((value, j) => (
                <td key={j}>{value}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {more ? <p>{t("The first {count} rows. Download the file to see them all.", { count: MOST_ROWS.toLocaleString(locale()) })}</p> : null}
    </>
  );
}

function TextFile({ file, scale, onFail }: { file: ViewedFile; scale: number; onFail: () => void }) {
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
  const shown = { className: "md-viewer-text", tabIndex: 0, "aria-label": file.name, style: { "--md-viewer-zoom": scale } as CSSProperties };
  if (text !== null && isTable(file.type)) {
    return (
      <div role="region" data-table {...shown}>
        <Table text={text} />
      </div>
    );
  }
  return <pre {...shown}>{text ?? t("Loading…")}</pre>;
}

/** A drag shorter than this is a press. */
const MOVED = 4;

type Change = (change: (now: Zoomed) => Zoomed) => void;

function Picture({ file, zoomed, change, press, onFail }: { file: ViewedFile; zoomed: Zoomed; change: Change; press: (at?: { x: number; y: number }) => void; onFail: () => void }) {
  const fingers = useRef(new Map<number, { x: number; y: number }>());
  const moved = useRef(false);
  const [held, setHeld] = useState(false);
  const large = zoomed.scale > 1;
  const middleOf = (element: Element) => {
    const { left, top, width, height } = (element.closest(".md-viewer-stage") ?? element).getBoundingClientRect();
    return { x: left + width / 2, y: top + height / 2 };
  };
  const onPointerMove = (event: PointerEvent<HTMLButtonElement>) => {
    const before = fingers.current.get(event.pointerId);
    if (!before) return;
    const now = { x: event.clientX, y: event.clientY };
    if (fingers.current.size === 1 && !moved.current && Math.hypot(now.x - before.x, now.y - before.y) < MOVED) return;
    moved.current = true;
    const other = [...fingers.current].find(([id]) => id !== event.pointerId)?.[1];
    fingers.current.set(event.pointerId, now);
    if (!other) {
      change((is) => ({ ...is, x: is.x + now.x - before.x, y: is.y + now.y - before.y }));
      return;
    }
    // two fingers: the point between them stays between them
    const by = Math.hypot(now.x - other.x, now.y - other.y) / Math.max(1, Math.hypot(before.x - other.x, before.y - other.y));
    const middle = middleOf(event.currentTarget);
    const at = { x: (now.x + other.x) / 2 - middle.x, y: (now.y + other.y) / 2 - middle.y };
    change((is) => zoomedTo({ ...is, x: is.x + (now.x - before.x) / 2, y: is.y + (now.y - before.y) / 2 }, is.scale * by, at));
  };
  const lift = (event: PointerEvent) => {
    fingers.current.delete(event.pointerId);
    if (!fingers.current.size) setHeld(false);
  };
  return (
    <button
      type="button"
      className="md-viewer-picture"
      data-zoomed={large || undefined}
      data-held={held || undefined}
      aria-pressed={large}
      aria-label={large ? t("Fit to the screen") : t("Show in full size")}
      style={{ transform: `translate(${zoomed.x}px, ${zoomed.y}px) scale(${zoomed.scale})` }}
      onPointerDown={(event) => {
        if (event.button !== 0) return;
        if (!fingers.current.size) moved.current = false;
        fingers.current.set(event.pointerId, { x: event.clientX, y: event.clientY });
        event.currentTarget.setPointerCapture?.(event.pointerId); // it may leave the picture
        setHeld(true);
      }}
      onPointerMove={onPointerMove}
      onPointerUp={lift}
      onPointerCancel={lift}
      onClick={(event) => {
        const dragged = moved.current;
        moved.current = false;
        if (dragged && event.detail) return;
        const middle = middleOf(event.currentTarget);
        press(event.detail ? { x: event.clientX - middle.x, y: event.clientY - middle.y } : undefined); // (0: by keyboard)
      }}
    >
      <img src={file.src} alt={file.name} draggable={false} onError={onFail} />
    </button>
  );
}

function Shown({ file, onFail, zoomed, change, press }: { file: ViewedFile; onFail: () => void; zoomed: Zoomed; change: Change; press: (at?: { x: number; y: number }) => void }) {
  switch (fileKind(file)) {
    case "image":
      return <Picture file={file} zoomed={zoomed} change={change} press={press} onFail={onFail} />;
    case "video":
      return <video className="md-viewer-film" src={file.src} controls autoPlay playsInline aria-label={file.name} onError={onFail} />;
    case "audio":
      return <audio className="md-viewer-sound" src={file.src} controls autoPlay aria-label={file.name} onError={onFail} />;
    case "pdf":
      return <iframe className="md-viewer-page" src={file.src} title={file.name} />;
    case "text":
      return <TextFile file={file} scale={zoomed.scale} onFail={onFail} />;
    default:
      return null;
  }
}

/** How much a press of the buttons or keys changes the size. */
const STEP = 1.4;
const ARROWS: Record<string, [number, number]> = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };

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
  const [zoomed, setZoomed] = useState(FIT);
  const [stage, setStage] = useState<HTMLElement | null>(null);
  useEffect(() => {
    setFailed(null);
    setZoomed(FIT);
  }, [index]);
  const kind = file && failed !== file.src ? fileKind(file) : null;
  const zooms = kind === "image" || kind === "text";
  const change: Change = (by) =>
    setZoomed((now) => {
      const picture = stage?.querySelector("img");
      const next = by(now);
      return picture && stage ? keptIn(next, { width: picture.offsetWidth, height: picture.offsetHeight }, { width: stage.clientWidth, height: stage.clientHeight }) : next;
    });
  /** The full size of a picture, larger when that already fits; and back. */
  const press = (at?: { x: number; y: number }) =>
    change((now) => {
      const picture = stage?.querySelector("img");
      if (now.scale > 1 || !picture) return FIT;
      const full = (picture.naturalWidth * now.scale) / picture.getBoundingClientRect().width;
      return zoomedTo(now, full > 1.05 ? full : 2, at);
    });
  // not passive, as React's own are: the page must not get larger too
  const turned = useRef<(event: WheelEvent) => void>(() => undefined);
  turned.current = (event) => {
    if (!zooms || !stage || (kind === "text" && !event.ctrlKey && !event.metaKey)) return; // a text scrolls
    event.preventDefault();
    const { left, top, width, height } = stage.getBoundingClientRect();
    change((now) => zoomedTo(now, now.scale * wheelFactor(event), { x: event.clientX - left - width / 2, y: event.clientY - top - height / 2 }));
  };
  useEffect(() => {
    if (!stage) return;
    const turn = (event: WheelEvent) => turned.current(event);
    const fit = () => setZoomed(FIT); // in another room the picture has another size
    stage.addEventListener("wheel", turn, { passive: false });
    window.addEventListener("resize", fit);
    return () => {
      stage.removeEventListener("wheel", turn);
      window.removeEventListener("resize", fit);
    };
  }, [stage]);
  const close = () => onIndex(null);
  useOpenSheet(phone && Boolean(file), close);
  const go = (by: number) => {
    const next = (index ?? 0) + by;
    if (next >= 0 && next < files.length) onIndex(next);
  };
  const swipe = useSwipeSideways(go, files.length > 1 && zoomed.scale === 1);
  if (!file || index === null) return null;
  return (
    <RadixDialog.Root open onOpenChange={(open) => open || close()}>
      <RadixDialog.Portal>
        <RadixDialog.Overlay className="md-veil md-viewer-veil" />
        <RadixDialog.Content
          className="md-viewer"
          aria-describedby={undefined}
          onKeyDown={(event) => {
            if (event.ctrlKey || event.metaKey || event.altKey) return;
            if (zooms) {
              if (event.key === "+" || event.key === "=") return change((now) => zoomedTo(now, now.scale * STEP));
              if (event.key === "-") return change((now) => zoomedTo(now, now.scale / STEP));
              if (event.key === "0") return setZoomed(FIT);
            }
            // in a film or a text the arrows move that, and a large picture too
            if ((event.target as Element).closest("video, audio, .md-viewer-text")) return;
            const way = kind === "image" && zoomed.scale > 1 ? ARROWS[event.key] : undefined;
            if (way) {
              event.preventDefault();
              return change((now) => ({ ...now, x: now.x - way[0] * 80, y: now.y - way[1] * 80 }));
            }
            if (lineKey(event.key) === "ArrowLeft") go(-1);
            if (lineKey(event.key) === "ArrowRight") go(1);
          }}
          {...swipe}
        >
          <div className="md-viewer-head md-glass md-capsule">
            <RadixDialog.Title className="md-viewer-name">{file.name}</RadixDialog.Title>
            <span className="md-viewer-note">
              {[files.length > 1 ? t("{index} of {count}", { index: index + 1, count: files.length }) : "", formatBytes(file.size)].filter(Boolean).join(" · ")}
            </span>
            {zooms ? (
              <span className="md-viewer-zoom" role="group" aria-label={t("Size")}>
                <button type="button" className="md-icon-btn md-icon-btn-plain" aria-label={t("Smaller")} title={t("Smaller (-)")} disabled={zoomed.scale <= 1} onClick={() => change((now) => zoomedTo(now, now.scale / STEP))}>
                  <MinusIcon />
                </button>
                <button type="button" className="md-icon-btn md-icon-btn-plain" aria-label={t("Larger")} title={kind === "image" ? t("Larger (+, or the wheel)") : t("Larger (+, or Ctrl and the wheel)")} disabled={zoomed.scale >= MOST_ZOOM} onClick={() => change((now) => zoomedTo(now, now.scale * STEP))}>
                  <PlusIcon />
                </button>
              </span>
            ) : null}
            <a className="md-icon-btn md-icon-btn-plain" href={file.src} target="_blank" rel="noopener" aria-label={t("Open in a new tab")} title={t("Open in a new tab")}>
              <ExternalIcon />
            </a>
            <a className="md-icon-btn md-icon-btn-plain" href={file.download} aria-label={t("Download")} title={t("Download")}>
              <DownloadIcon />
            </a>
            <RadixDialog.Close className="md-icon-btn md-icon-btn-plain" aria-label={t("Close")} title={t("Close")}>
              <CloseIcon />
            </RadixDialog.Close>
          </div>
          {/* a press beside the file closes, as it does beside a dialog */}
          <div className="md-viewer-stage" ref={setStage} data-kind={kind ?? undefined} onClick={(event) => event.target === event.currentTarget && close()}>
            {failed === file.src ? (
              <div className="md-viewer-failed" role="alert">
                <FileIcon size={32} />
                <p>{t("This file cannot be shown here. Download it to open it with another program.")}</p>
              </div>
            ) : (
              <Shown key={file.src} file={file} onFail={() => setFailed(file.src)} zoomed={zoomed} change={change} press={press} />
            )}
          </div>
          {files.length > 1 ? (
            <>
              <button type="button" className="md-icon-btn md-glass md-viewer-before" aria-label={t("Previous file")} disabled={index === 0} onClick={() => go(-1)}>
                <ChevronLeftIcon />
              </button>
              <button type="button" className="md-icon-btn md-glass md-viewer-after" aria-label={t("Next file")} disabled={index === files.length - 1} onClick={() => go(1)}>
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
export function FileLinks({ files, className, label, beside, children }: {
  files: (ViewedFile & { id: number })[];
  className?: string;
  /** The name of the list, with `beside`. */
  label?: string;
  /** What stands beside a file's link: the files are then rows of a list. */
  beside?: (file: ViewedFile & { id: number }) => ReactNode;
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
  const link = (file: ViewedFile & { id: number }) => {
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
  };
  const viewer = <FileViewer files={showable} index={shown} onIndex={setShown} />;
  if (beside) {
    return (
      <>
        <ul className={className} aria-label={label}>
          {files.map((file) => (
            <li key={file.id}>
              {link(file)}
              {beside(file)}
            </li>
          ))}
        </ul>
        {viewer}
      </>
    );
  }
  return (
    <div className={className}>
      {files.map(link)}
      {viewer}
    </div>
  );
}

/** The files of a message: pictures small, the others by name; a press shows them here. */
export function MessageFiles({ files }: { files: (ViewedFile & { id: number })[] }) {
  return (
    <FileLinks files={files} className="md-talk-files">
      {(file) =>
        fileKind(file) === "image"
          ? { className: "md-talk-picture", content: <img src={file.src} alt={file.name} loading="lazy" /> }
          : {
              className: "md-talk-file",
              content: (
                <>
                  <FileIcon size={18} />
                  <span>{file.name}</span>
                  <small>{formatBytes(file.size)}</small>
                </>
              ),
            }
      }
    </FileLinks>
  );
}
