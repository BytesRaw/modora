// SPDX-License-Identifier: Apache-2.0
/** The activity view (PLAN P13.4): what there is to do about a model's records. A row per
 * record with activities, those due first on top, a column per kind of activity; a cell says
 * when the next one is due and opens them, to finish, change or plan one. */

import { locale, t } from "@modora/i18n";
import { type ArchNode, bus, call, type Fields, onRecordsChanged, today, useKept, useSession } from "@modora/core";
import { Button, CheckIcon, cx, IconButton, iconFor, PencilIcon, PlusIcon, Popover, SegmentedControl, TextInput, useToast, ViewSkeleton } from "@modora/ui";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { ActivityComposer, type ActivityValues } from "./activity-composer";
import { fieldNodes, readSpec } from "./arch";
import { Field } from "./field";
import { Pager } from "./list";

type Values = Record<string, any>;

export interface BoardActivity extends ActivityValues {
  res_id: number;
  state: "overdue" | "today" | "planned";
}

interface Kind {
  id: number;
  name: string;
  icon: string | null;
}

export interface Board {
  length: number;
  kinds: Kind[];
  records: Values[];
  activities: BoardActivity[];
}

export interface ActivityViewProps {
  model: string;
  arch: ArchNode;
  fields: Fields;
  models: Record<string, Fields>;
  domain: unknown[];
  context: Record<string, unknown>;
  pagerTarget?: HTMLElement | null;
  onOpen: (id: number, ids: number[]) => void;
}

/** When something is due, in words that need no year while it is the current one. */
export function dueLabel(due: string | null, state: BoardActivity["state"], now = new Date()): string {
  if (state === "today" || !due) return t("Today");
  const day = new Date(`${due}T00:00:00`);
  if (Number.isNaN(day.getTime())) return due;
  const year = day.getFullYear() === now.getFullYear() ? undefined : "numeric";
  return day.toLocaleDateString(locale(), { day: "numeric", month: "short", year });
}

/** The activities of the board by cell (`<record>:<kind>`, kind 0 for none), soonest first. */
export function byCell(activities: BoardActivity[]): Map<string, BoardActivity[]> {
  const cells = new Map<string, BoardActivity[]>();
  for (const activity of activities) {
    const key = `${activity.res_id}:${activity.kind_id ?? 0}`;
    const cell = cells.get(key);
    if (cell) cell.push(activity);
    else cells.set(key, [activity]);
  }
  return cells;
}

export function ActivityView(props: ActivityViewProps) {
  const { model, arch, fields, models, domain, context, onOpen, pagerTarget } = props;
  const session = useSession();
  const client = useQueryClient();
  const [mine, setMine] = useKept("activities-mine", false);
  const searched = JSON.stringify([domain, mine]);
  const [page, setPage] = useKept("activities-page", () => ({ limit: Number(arch.attrs.limit ?? 80), offset: 0, searched }));
  const offset = page.searched === searched ? page.offset : 0;
  const spec = useMemo(() => readSpec(arch, fields, models), [arch, fields, models]);
  const query = useQuery({
    queryKey: ["records", model, "activity", domain, mine, offset, page.limit, spec, context],
    placeholderData: keepPreviousData,
    queryFn: () =>
      call<Board>(model, "activity_board", {
        kwargs: { domain, limit: page.limit, offset, user_id: mine ? session.uid : null, spec },
        context,
      }),
  });
  const refresh = () => client.invalidateQueries({ queryKey: ["records", model, "activity"] });
  useEffect(
    () =>
      bus.subscribe(`user:${session.uid}`, (message) => {
        if (message.type === "mail.activity/changed") client.invalidateQueries({ queryKey: ["records", model, "activity"] });
      }),
    [client, model, session.uid],
  );
  useEffect(() => onRecordsChanged((changed) => changed.includes("mail.activity") && client.invalidateQueries({ queryKey: ["records", model, "activity"] })), [client, model]);
  const board = query.data;
  const cells = useMemo(() => byCell(board?.activities ?? []), [board]);
  if (query.error) return <div className="md-error" role="alert">{(query.error as Error).message}</div>;
  if (!board) return <ViewSkeleton kind="list" />;

  const columns: Kind[] = [...board.kinds];
  if (board.activities.some((activity) => !activity.kind_id)) columns.push({ id: 0, name: "Other", icon: null });
  const ids = board.records.map((record) => record.id as number);
  const nodes = fieldNodes(arch);
  const pager = (
    <Pager offset={offset} limit={page.limit} length={board.length} onChange={(next, limit) => setPage({ limit, offset: next, searched })} />
  );
  return (
    <div className="md-act">
      {pagerTarget ? createPortal(pager, pagerTarget) : null}
      <div className="md-act-bar">
        <SegmentedControl
          label={t("Activities of")}
          value={mine ? "mine" : "all"}
          options={[{ value: "all", label: t("Everyone") }, { value: "mine", label: t("Mine") }]}
          onChange={(value) => setMine(value === "mine")}
        />
        {pagerTarget ? null : pager}
      </div>
      {board.records.length ? (
        <div className="md-act-scroll">
          <table className="md-act-table">
            <thead>
              <tr>
                <th scope="col">{t("Record")}</th>
                {columns.map((kind) => {
                  const Icon = iconFor(kind.icon, "check");
                  return (
                    <th key={kind.id} scope="col">
                      <span className="md-act-kind"><Icon size={16} /> {kind.name}</span>
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {board.records.map((record) => {
                const name = String(record.display_name || `#${record.id}`);
                const scope = { values: record, context, uid: session.uid, today: today(session.tz) };
                return (
                  <tr key={record.id}>
                    <th scope="row">
                      <button type="button" className="md-act-record" onClick={() => onOpen(record.id, ids)}>{name}</button>
                      {nodes.map((node) => (
                        <div key={node.attrs.name as string} className="md-act-field">
                          <Field node={node} model={model} id={record.id} values={record} fields={fields} models={models} scope={scope} mode="list" readonly />
                        </div>
                      ))}
                    </th>
                    {columns.map((kind) => (
                      <td key={kind.id}>
                        <Cell
                          model={model}
                          id={record.id}
                          name={name}
                          kind={kind}
                          activities={cells.get(`${record.id}:${kind.id}`) ?? []}
                          context={context}
                          onChanged={refresh}
                        />
                      </td>
                    ))}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="md-empty">{mine ? t("You have nothing planned here.") : t("Nothing planned. Plan an activity from a record's discussion.")}</p>
      )}
    </div>
  );
}

interface CellProps {
  model: string;
  id: number;
  name: string;
  kind: Kind;
  activities: BoardActivity[];
  context: Record<string, unknown>;
  onChanged: () => void;
}

function Cell({ model, id, name, kind, activities, context, onChanged }: CellProps) {
  const [open, setOpen] = useState(false);
  // the activity being changed, or "new" for one to plan
  const [form, setForm] = useState<BoardActivity | "new" | null>(null);
  const [finishing, setFinishing] = useState<number | null>(null);
  const [feedback, setFeedback] = useState("");
  const toast = useToast();
  const first = activities[0];
  const due = first ? dueLabel(first.date_deadline, first.state) : "";
  const show = (next: boolean) => {
    setOpen(next);
    setForm(next && !first ? "new" : null);
    setFinishing(null);
    setFeedback("");
  };
  const finish = async (activity: BoardActivity) => {
    try {
      await call("mail.activity", "action_done", { ids: [activity.id], kwargs: feedback.trim() ? { feedback: feedback.trim() } : {} });
      toast.show({ message: `Done: ${activity.summary}`, tone: "success" });
      if (activities.length === 1) show(false);
      setFinishing(null);
      setFeedback("");
    } catch (error) {
      toast.show({ message: (error as Error).message, tone: "danger" });
    }
    onChanged();
  };
  return (
    <Popover
      open={open}
      onOpenChange={show}
      label={`${kind.name}: ${name}`}
      className="md-act-panel"
      trigger={
        first ? (
          <button type="button" data-kind={kind.name} className={cx("md-act-cell", `md-act-${first.state}`)} aria-label={t("{kind}, {name}: {count}, next one: {due}", { kind: kind.name, name, count: activities.length, due })}>
            {due}
            {activities.length > 1 ? <span className="md-act-count">{activities.length}</span> : null}
          </button>
        ) : (
          <button type="button" className="md-act-cell md-act-add" aria-label={`Plan ${kind.name}: ${name}`}>
            <PlusIcon size={16} />
          </button>
        )
      }
    >
      {form ? (
        <ActivityComposer
          model={model}
          id={id}
          editing={form === "new" ? null : form}
          kind={kind.id || null}
          context={context}
          onCancel={() => (first ? setForm(null) : show(false))}
          onDone={() => {
            show(false);
            onChanged();
          }}
        />
      ) : (
        <>
          <ul className="md-activities" aria-label={`${kind.name}: ${name}`}>
            {activities.map((activity) => {
              const Icon = iconFor(kind.icon, "check");
              return (
                <li key={activity.id} className={`md-activity md-activity-${activity.state}`}>
                  <span className="md-activity-icon" aria-hidden="true"><Icon size={18} /></span>
                  <div className="md-activity-text">
                    <strong className="md-activity-summary">{activity.summary}</strong>
                    <span className="md-activity-meta">
                      <time dateTime={activity.date_deadline ?? undefined}>{dueLabel(activity.date_deadline, activity.state)}</time>
                      <span>{activity.user}</span>
                    </span>
                  </div>
                  {finishing === activity.id ? null : (
                    <div className="md-activity-buttons">
                      <IconButton icon={PencilIcon} label={t("Edit {summary}", { summary: activity.summary })} onClick={() => setForm(activity)} />
                      <Button variant="quiet" size="sm" icon={CheckIcon} aria-label={`Done: ${activity.summary}`} onClick={() => setFinishing(activity.id)}>
                        {t("Done")}
                      </Button>
                    </div>
                  )}
                  {finishing === activity.id ? (
                    <div className="md-act-finish">
                      <TextInput
                        block
                        autoFocus
                        aria-label={t("How it went")}
                        placeholder={t("How it went (optional)")}
                        value={feedback}
                        onChange={(e) => setFeedback(e.target.value)}
                        onKeyDown={(e) => e.key === "Enter" && finish(activity)}
                      />
                      <Button variant="primary" size="sm" onClick={() => finish(activity)}>{t("Mark done")}</Button>
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
          <Button variant="quiet" size="sm" icon={PlusIcon} onClick={() => setForm("new")}>{t("Plan another")}</Button>
        </>
      )}
    </Popover>
  );
}
