// SPDX-License-Identifier: Apache-2.0
/** What every editor of the studio shares (ARCHITECTURE §6.6): the draft of a view (steps of
 * operations the server shows with `preview` and keeps with `apply`), and its toolbar. */

import { plural, rich, t } from "@modora/i18n";
import { type ArchNode, call, type Fields, viewsShowing } from "@modora/core";
import { Button, UndoIcon, useConfirm, useToast, ViewSkeleton } from "@modora/ui";
import { useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { inPlace, type Item, keyOf, type Operation } from "./layout";
import type { Settings } from "./settings";

export type ViewType = "form" | "list" | "kanban" | "search" | "calendar" | "pivot" | "graph" | "dashboard";

export interface Draft {
  arch: ArchNode;
  expressions: Record<string, Record<string, string>>;
  operations: Operation[];
}

export interface Loaded extends Draft {
  view_id: number | null;
  version: number;
  broken: { change: string; reason: string }[];
  can_undo: boolean;
  fields: Fields;
  custom: boolean;
  relations: [string, string][];
  /** The fields of forms that show their lines with this view. */
  lines: string[];
}

/** Fields nobody puts on a screen. */
export const HIDDEN_FIELDS = new Set(["id", "create_uid", "create_date", "write_uid", "write_date", "display_name", "custom"]);

export const errorText = (error: unknown) => (error instanceof Error ? error.message : String(error));

export interface EditorProps {
  loaded: Loaded;
  onLoaded: (loaded: Loaded) => void;
}

/** Loads what the editor of a view needs, then shows it. */
export function LoadStudio({ model, type, viewId, onClose, children }: { model: string; type: ViewType; viewId: number | null; onClose: () => void; children: (props: EditorProps) => ReactNode }) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let current = true;
    setLoaded(null);
    call<Loaded>("studio.customization", "load", { args: [model, type, viewId] }).then(
      (found) => current && setLoaded(found),
      (err) => current && setError(errorText(err)),
    );
    return () => {
      current = false;
    };
  }, [model, type, viewId]);
  if (error) {
    return (
      <div className="md-error" role="alert">
        {error} <button type="button" className="md-link" onClick={onClose}>{t("Close")}</button>
      </div>
    );
  }
  if (!loaded) return <ViewSkeleton kind={type === "form" ? "form" : "list"} />;
  return children({ loaded, onLoaded: setLoaded });
}

export interface StudioDraft {
  draft: Draft;
  loaded: Loaded;
  /** Steps not saved yet. */
  unsaved: number;
  busy: boolean;
  notice: string | null;
  setNotice: (notice: string | null) => void;
  /** Told to screen readers: what was done last. */
  said: string;
  /** Do `operations` (one step); `done` says it in words. False when they are refused. */
  act: (operations: Operation[] | null, done: string) => Promise<boolean>;
  undo: () => Promise<unknown>;
  save: () => Promise<void>;
  /** Back to what the modules define, after a question; true when it was done. */
  original: () => Promise<boolean>;
  forget: () => Promise<unknown>;
  /** Whether the editor may be left: asks when something is not saved. */
  mayLeave: () => Promise<boolean>;
  close: () => Promise<void>;
  /** What the studio set on a part, and whether it changed the part at all. */
  setOf: (item: Item) => Settings;
  isChanged: (item: Item) => boolean;
}

/** `what`: the view in words, "form". */
export function useDraft({ model, type, viewId, what, loaded, onLoaded, onClose }: EditorProps & { model: string; type: ViewType; viewId: number | null; what: string; onClose: () => void }): StudioDraft {
  const client = useQueryClient();
  const confirm = useConfirm();
  const toast = useToast();
  // each step of the draft (what one gesture did), so one undo takes one back
  const [steps, setSteps] = useState<Operation[][]>([]);
  // the same for what runs later: a change made while the server is still busy with the one
  // before waits for it, instead of being lost
  const latest = useRef<Operation[][]>([]);
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const keep = (next: Operation[][]) => {
    latest.current = next;
    setSteps(next);
  };
  const inTurn = <T,>(run: () => Promise<T>): Promise<T> => {
    const mine = queue.current.then(run);
    queue.current = mine.catch(() => undefined);
    return mine;
  };
  const [draft, setDraft] = useState<Draft>(loaded);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [said, setSaid] = useState("");
  const view = viewId ?? loaded.view_id;

  /** Show the view with these steps; the server refuses what does not fit. */
  const show = async (next: Operation[][]): Promise<boolean> => {
    setBusy(true);
    setNotice(null);
    try {
      const flat = next.flat();
      setDraft(flat.length ? await call<Draft>("studio.customization", "preview", { args: [model, type, flat, loaded.version, view] }) : loaded);
      keep(next);
      return true;
    } catch (err) {
      setNotice(errorText(err));
      return false;
    } finally {
      setBusy(false);
    }
  };
  const act = async (operations: Operation[] | null, done: string): Promise<boolean> => {
    if (!operations) return false;
    const ok = await inTurn(() => show([...latest.current, operations]));
    if (ok) setSaid(done);
    return ok;
  };
  const serverCall = async (method: string, args: unknown[], done: string): Promise<boolean> => {
    setBusy(true);
    setNotice(null);
    try {
      const next = await call<Loaded>("studio.customization", method, { args: [model, type, ...args, loaded.version, view] });
      onLoaded(next);
      setDraft(next);
      keep([]);
      client.invalidateQueries(viewsShowing(model));
      client.invalidateQueries({ queryKey: ["action"] }); // the views it offers
      setSaid(done);
      return true;
    } catch (err) {
      setNotice(errorText(err));
      return false;
    } finally {
      setBusy(false);
    }
  };
  const mayLeave = async () => !steps.length || confirm({ title: t("Leave without saving?"), message: t("The changes you made here are lost."), confirmLabel: t("Leave"), tone: "danger" });
  return {
    draft,
    loaded,
    unsaved: steps.length,
    busy,
    notice,
    setNotice,
    said,
    act,
    undo: () => inTurn<unknown>(() => (latest.current.length ? show(latest.current.slice(0, -1)).then(() => setSaid(t("Undone"))) : serverCall("undo", [], t("The last saved change is undone")))),
    save: async () => {
      if (await inTurn(() => serverCall("apply", [latest.current.flat()], t("Saved")))) {
        toast.show({ message: t("Saved: everyone sees the {what} like this", { what }), tone: "success" });
        onClose();
      }
    },
    original: async () => {
      const sure = await confirm({ title: t("Back to the original?"), message: t("Everyone sees this {what} as its module defines it. Undo brings your changes back.", { what }), confirmLabel: t("Back to the original"), tone: "danger" });
      return sure && serverCall("reset", [], t("This is the original {what}", { what }));
    },
    forget: () => serverCall("forget_broken", [], t("Forgotten")),
    mayLeave,
    close: async () => {
      if (await mayLeave()) onClose();
    },
    setOf: (item) => {
      const key = keyOf(item);
      for (const one of draft.operations) {
        if (one.op === "change" && keyOf(one.item) === key) return one.set;
        if (one.op === "add") {
          const place = one.target.in;
          const find = (node: ArchNode): ArchNode | null => (keyOf(inPlace({ tag: node.tag, name: node.attrs.name as string | undefined }, place)) === key ? node : (node.children.map(find).find(Boolean) ?? null));
          const made = find(one.node);
          if (made) return made.attrs;
        }
      }
      return {};
    },
    isChanged: (item) => draft.operations.some((one) => (one.op === "change" || one.op === "move") && keyOf(one.item) === keyOf(item)),
  };
}

/** The way back from a view inside the one that is edited; its beginning shows when it opens. */
export function StudioTrail({ children }: { children: ReactNode }) {
  const trail = useRef<HTMLElement>(null);
  useEffect(() => {
    // in braces: some browsers answer with a promise, which is no way to clean up
    trail.current?.scrollIntoView?.({ block: "center" });
  }, []);
  return <nav ref={trail} className="md-studio-trail" aria-label={t("Where you are")}>{children}</nav>;
}

/** The bar above an editor, and what the server refused or switched off. */
export function StudioTop({ title, what, studio, onOriginal, children }: { title: string; what: string; studio: StudioDraft; onOriginal?: () => void; children?: ReactNode }) {
  const { loaded, unsaved, busy } = studio;
  return (
    <>
      <div className="md-studio-top md-glass md-capsule" role="toolbar" aria-label={t("Customize")}>
        <strong>{title}</strong>
        {children}
        <span className="md-studio-count" role="status">{unsaved ? plural(unsaved, "1 unsaved change", "{count} unsaved changes") : t("For everyone")}</span>
        <Button variant="quiet" icon={UndoIcon} disabled={busy || (!unsaved && !loaded.can_undo)} title={unsaved ? t("Undo") : t("Undo the last saved change")} onClick={() => void studio.undo()}>
          {t("Undo")}
        </Button>
        {loaded.operations.length ? (
          <Button variant="quiet" disabled={busy || unsaved > 0} title={unsaved ? t("Save or undo your changes first") : undefined} onClick={() => void studio.original().then((done) => done && onOriginal?.())}>
            {t("Back to the original")}
          </Button>
        ) : null}
        <Button variant="quiet" onClick={() => void studio.close()}>{t("Close")}</Button>
        <Button variant="primary" loading={busy} disabled={!unsaved} onClick={() => void studio.save()}>{t("Save")}</Button>
      </div>
      <p className="md-visually-hidden" role="status">{studio.said}</p>
      {studio.notice ? <div className="md-error" role="alert">{studio.notice}</div> : null}
      {loaded.lines.length ? (
        <p className="md-field-hint md-studio-shared">
          {rich("This {what} also shows the lines of {lines}. What you change here changes there too.", { what, lines: loaded.lines.join(", ") })}</p>
      ) : null}
      {loaded.broken.length ? (
        <div className="md-notice" role="status">
          {plural(loaded.broken.length, "1 earlier change no longer fits here and is off:", "{count} earlier changes no longer fit here and are off:")} {loaded.broken.map((part) => part.change).join(", ")}. {<button type="button" className="md-link" disabled={busy || unsaved > 0} onClick={() => void studio.forget()}>
            {t("Forget")}
          </button>}
        </div>
      ) : null}
    </>
  );
}
