// SPDX-License-Identifier: Apache-2.0
/** Plan an activity on a record, or change one: its kind, what to do, by when and for whom.
 * Used by the chatter (PLAN P16.8) and the activity view (P13.4). */

import { t } from "@modora/i18n";
import { call, useSession } from "@modora/core";
import { Many2oneField } from "@modora/fields";
import { Button, DatePicker, iconFor, TextInput, ToggleBar } from "@modora/ui";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

export interface ActivityValues {
  id: number;
  summary: string;
  date_deadline: string | null;
  kind_id: number | null;
  user: string;
  user_id: number | null;
}

export interface ActivityComposerProps {
  model: string;
  id: number;
  /** The activity to change; without one a new activity is planned. */
  editing?: ActivityValues | null;
  /** The kind chosen at first. */
  kind?: number | null;
  context?: Record<string, unknown>;
  onDone: () => void;
  onCancel: () => void;
}

export function ActivityComposer({ model, id, editing = null, kind: startKind = null, context, onDone, onCancel }: ActivityComposerProps) {
  const session = useSession();
  const [summary, setSummary] = useState(editing?.summary ?? "");
  const [deadline, setDeadline] = useState<string | null>(editing?.date_deadline ?? null);
  const [kind, setKind] = useState<number | null>(editing ? editing.kind_id : startKind);
  const [assignee, setAssignee] = useState<{ id: number; display_name: string } | null>(
    editing?.user_id ? { id: editing.user_id, display_name: editing.user } : null,
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const kinds = useQuery({
    queryKey: ["activity-kinds"],
    queryFn: () =>
      call<{ id: number; name: string; summary: string | null; icon: string | null }[]>("mail.activity.kind", "search_read", {
        kwargs: { fields: ["name", "summary", "icon"] },
      }),
    staleTime: 60_000,
  });
  const choices = (kinds.data ?? []).map((option) => ({ value: String(option.id), label: option.name, icon: iconFor(option.icon, "check") }));
  const chosen = kinds.data?.find((option) => option.id === kind);

  // this sits inside a record's <form> in the chatter: it is not a form of its own
  const save = async () => {
    if ((!summary.trim() && !kind) || busy) return;
    setBusy(true);
    setError(null);
    try {
      if (editing) {
        const values: Record<string, unknown> = { kind_id: kind || false, user_id: assignee?.id ?? session.uid };
        if (summary.trim()) values.summary = summary;
        if (deadline) values.date_deadline = deadline;
        await call("mail.activity", "write", { ids: [editing.id], args: [values] });
      } else {
        const kwargs: Record<string, unknown> = {};
        if (summary.trim()) kwargs.summary = summary;
        if (deadline) kwargs.date_deadline = deadline;
        if (kind) kwargs.kind = kind;
        if (assignee) kwargs.user_id = assignee.id;
        await call(model, "activity_schedule", { ids: [id], kwargs, context });
      }
      onDone();
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  };

  // shown with its kinds: the row of kinds does not pop in above the focused summary, and
  // Shift+Tab from the summary reaches them
  if (kinds.isPending) return null;
  return (
    <div className="md-composer md-composer-activity" role="group" aria-label={editing ? t("Edit the activity") : t("New activity")}>
      {choices.length ? (
        <ToggleBar
          label={t("Activity kind")}
          className="md-activity-kinds"
          value={kind === null ? null : String(kind)}
          onChange={(value) => setKind(value === null ? null : Number(value))}
          items={choices}
        />
      ) : null}
      <TextInput
        block
        aria-label={t("Activity summary")}
        autoFocus
        placeholder={chosen?.summary || chosen?.name || t("What to do…")}
        value={summary}
        onChange={(e) => setSummary(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            save();
          }
        }}
      />
      <div className="md-composer-row">
        <DatePicker label={t("Due date")} value={deadline} onChange={(day) => setDeadline(day)} placeholder={t("Due date")} />
        <div className="md-composer-user">
          <Many2oneField
            name="user_id"
            value={assignee}
            field={{ type: "many2one", string: "Assigned to", relation: "auth.user", help: null, required: false, readonly: false, store: true, sortable: true, groupable: true }}
            attrs={{ placeholder: t("Assigned to {me}", { me: editing ? "" : "me" }).trim(), options: { no_create: true, no_open: true } }}
            readonly={false}
            required={false}
            mode="form"
            record={{ model: "mail.activity", id: editing?.id ?? null, values: {}, scope: { context: {}, uid: session.uid, today: "" } }}
            onChange={setAssignee}
            domain={[]}
            context={{}}
            models={{}}
            subviews={{}}
          />
        </div>
      </div>
      {error ? (
        <div className="md-error" role="alert">
          {error}
        </div>
      ) : null}
      <div className="md-composer-buttons">
        <Button variant="quiet" onClick={onCancel}>
          {t("Cancel")}
        </Button>
        <Button variant="primary" loading={busy} disabled={!summary.trim() && !kind} onClick={save}>
          {editing ? t("Save the activity") : t("Schedule")}
        </Button>
      </div>
    </div>
  );
}
