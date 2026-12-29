// SPDX-License-Identifier: Apache-2.0
/** The record services relation widgets use (`@modora/fields`' `useRecordServices`): a
 * record's form in a dialog, and a search for records in a dialog. */

import { t } from "@modora/i18n";
import { type Action, call, loadViews, type OnAction, ScreenMemoryContext, useSession, today } from "@modora/core";
import { type NamedRecord, type RecordServices, RecordServicesContext } from "@modora/fields";
import { Button, Dialog, Skeleton } from "@modora/ui";
import { useQuery } from "@tanstack/react-query";
import { type ReactNode, useMemo, useState } from "react";
import { andDomains } from "./arch";
import { FormView } from "./form";
import { ListView } from "./list";
import { SearchView, type SearchState } from "./search";

type Pending =
  | { kind: "edit"; model: string; id: number | null; title: string; context: Record<string, unknown>; resolve: (record: NamedRecord | null) => void }
  | {
      kind: "search";
      model: string;
      title: string;
      text: string;
      domain: unknown[];
      multiple: boolean;
      exclude: number[];
      context: Record<string, unknown>;
      resolve: (records: NamedRecord[]) => void;
    };

/** Gives the widgets inside it the record services; `onOpenRecord` goes to a record's form
 * (the action view adds it as a step), `onAction` opens what a button of a record's dialog
 * answers. */
export function RecordServicesProvider({ children, onOpenRecord, onAction }: { children: ReactNode; onOpenRecord?: (model: string, id: number) => void; onAction?: OnAction }) {
  const [pending, setPending] = useState<Pending | null>(null);
  const services = useMemo<RecordServices>(
    () => ({
      openRecord: (model, id) => {
        if (onOpenRecord) onOpenRecord(model, id);
        else setPending({ kind: "edit", model, id, title: "", context: {}, resolve: () => undefined });
      },
      editRecord: (model, id, options = {}) =>
        new Promise((resolve) => {
          const context = { ...options.context };
          if (options.name) context.default_name = options.name;
          setPending({ kind: "edit", model, id, title: options.title ?? "", context, resolve });
        }),
      searchRecords: (model, options) =>
        new Promise((resolve) =>
          setPending({
            kind: "search",
            model,
            title: options.title,
            text: options.text,
            domain: options.domain,
            multiple: Boolean(options.multiple),
            exclude: options.exclude ?? [],
            context: options.context ?? {},
            resolve,
          }),
        ),
    }),
    [onOpenRecord],
  );
  const close = () => {
    if (pending?.kind === "edit") pending.resolve(null);
    else pending?.resolve([]);
    setPending(null);
  };
  return (
    <RecordServicesContext.Provider value={services}>
      {children}
      {/* a dialog is a screen of its own: it neither uses nor changes what the page keeps */}
      <ScreenMemoryContext.Provider value={null}>
      {pending?.kind === "edit" ? (
        <EditDialog
          pending={pending}
          onAction={onAction}
          onClose={close}
          onSaved={(record) => {
            pending.resolve(record);
            setPending(null);
          }}
        />
      ) : null}
      {pending?.kind === "search" ? (
        <SearchDialog
          pending={pending}
          onClose={close}
          onPick={(records) => {
            pending.resolve(records);
            setPending(null);
          }}
        />
      ) : null}
      </ScreenMemoryContext.Provider>
    </RecordServicesContext.Provider>
  );
}

function useDescriptions(model: string, types: string[]) {
  return useQuery({
    queryKey: ["views", model, types],
    queryFn: () => loadViews(model, types),
    structuralSharing: false, // views may hold each other
    staleTime: Number.POSITIVE_INFINITY,
  });
}

function fieldsByModel(models: Record<string, { fields: Record<string, any> }> | undefined) {
  return Object.fromEntries(Object.entries(models ?? {}).map(([name, m]) => [name, m.fields]));
}

/** A record's form in a dialog; widgets in it get services of their own (a dialog above). */
function EditDialog({ pending, onAction, onClose, onSaved }: { pending: Extract<Pending, { kind: "edit" }>; onAction?: OnAction; onClose: () => void; onSaved: (record: NamedRecord) => void }) {
  const views = useDescriptions(pending.model, ["form"]);
  const models = useMemo(() => fieldsByModel(views.data?.models), [views.data]);
  const [title, setTitle] = useState(pending.title);
  // what a button answers opens in the page, not over it
  const act: OnAction = (action, options) => {
    onClose();
    return onAction?.(action, options);
  };
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()} title={title || t("Record")} size="lg" className="md-record-dialog">
      {views.error ? <p role="alert">{(views.error as Error).message}</p> : null}
      {views.data?.views.form ? (
        <RecordServicesProvider onAction={act}>
          <FormView
            model={pending.model}
            id={pending.id}
            arch={views.data.views.form.arch}
            fields={models[pending.model] ?? {}}
            models={models}
            context={pending.context}
            access={views.data.models[pending.model]?.access}
            embedded
            onTitle={(text) => setTitle(text)}
            onBack={onClose}
            onAction={act}
            onSaved={async (id) => {
              if (!id) return onClose();
              const [row] = await call<NamedRecord[]>(pending.model, "read", { ids: [id], args: [["display_name"]] });
              onSaved({ id, display_name: row?.display_name ?? "" });
            }}
          />
        </RecordServicesProvider>
      ) : (
        <Skeleton lines={5} />
      )}
    </Dialog>
  );
}

/** The form of an action whose target is `new`, over the page it was asked for on. What one of
 * its buttons answers is given to `onAction` once the dialog is closed (`close`: nothing
 * more); `onClose` always comes first. */
export function ActionDialog({ action, onAction, onClose }: { action: Action; onAction?: OnAction; onClose: () => void }) {
  const model = action.res_model ?? "";
  const views = useDescriptions(model, ["form"]);
  const models = useMemo(() => fieldsByModel(views.data?.models), [views.data]);
  const context = useMemo(() => action.context ?? {}, [action.context]);
  const arch = views.data?.views.form?.arch;
  const act: OnAction = (answer, options) => {
    onClose();
    return typeof answer === "object" && answer.type === "close" ? undefined : onAction?.(answer, options);
  };
  // a form without its own Save is worked by its buttons, which save it first
  const buttons = arch?.attrs.create === false;
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()} title={String(arch?.attrs.string ?? action.name)} size="lg" className="md-record-dialog">
      {views.error ? <p role="alert">{(views.error as Error).message}</p> : null}
      {arch ? (
        <ScreenMemoryContext.Provider value={null}>
          <RecordServicesProvider onAction={act}>
            <FormView
              model={model}
              id={action.res_id ?? null}
              arch={arch}
              fields={models[model] ?? {}}
              models={models}
              context={context}
              access={views.data?.models[model]?.access}
              embedded
              onBack={onClose}
              onAction={act}
              onSaved={(saved) => (buttons && saved ? undefined : onClose())}
            />
          </RecordServicesProvider>
        </ScreenMemoryContext.Provider>
      ) : views.error ? null : (
        <Skeleton lines={5} />
      )}
    </Dialog>
  );
}

/** A search over the model's records in a dialog: the search view, and the list to pick from. */
function SearchDialog({ pending, onClose, onPick }: { pending: Extract<Pending, { kind: "search" }>; onClose: () => void; onPick: (records: NamedRecord[]) => void }) {
  const session = useSession();
  const views = useDescriptions(pending.model, ["list", "search"]);
  const models = useMemo(() => fieldsByModel(views.data?.models), [views.data]);
  const [search, setSearch] = useState<SearchState>({ domain: [], groupBy: [], context: {} });
  const typed = pending.text ? [["display_name", "ilike", pending.text]] : [];
  const excluded = pending.exclude.length ? [["id", "not in", pending.exclude]] : [];
  const domain = andDomains(pending.domain, typed, excluded, search.domain);
  const scope = useMemo(() => ({ context: pending.context, uid: session.uid, today: today(session.tz) }), [pending.context, session]);
  const pick = async (ids: number[]) => {
    const rows = await call<NamedRecord[]>(pending.model, "read", { ids, args: [["display_name"]] });
    onPick(rows.map((row) => ({ id: row.id, display_name: row.display_name })));
  };
  const data = views.data;
  return (
    <Dialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={pending.title}
      size="xl"
      className="md-record-dialog"
      actions={<Button onClick={onClose}>{t("Cancel")}</Button>}
    >
      {data?.views.list ? (
        <>
          {data.views.search ? <SearchView arch={data.views.search.arch} fields={models[pending.model] ?? {}} scope={scope} onChange={setSearch} /> : null}
          <ListView
            model={pending.model}
            arch={data.views.list.arch}
            fields={models[pending.model] ?? {}}
            models={models}
            domain={domain}
            context={pending.context}
            groupBy={[]}
            onOpen={(id) => pick([id])}
            pick={{ onPick: (ids) => pick(pending.multiple ? ids : ids.slice(0, 1)) }}
          />
        </>
      ) : (
        <Skeleton lines={5} />
      )}
    </Dialog>
  );
}
