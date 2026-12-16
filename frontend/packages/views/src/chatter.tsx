// SPDX-License-Identifier: Apache-2.0
/**
 * The chatter of a form (`ui.chatter()`, PLAN P7.5): the record's messages, followers and
 * activities from `mail.thread.message_fetch`, a composer for messages (emailed to the
 * followers) and internal notes, refreshed live through the bus channel of the thread.
 */

import { bus, call, useSession } from "@modora/core";
import { Many2oneField } from "@modora/fields";
import {
  Avatar,
  Button,
  ChatIcon,
  CheckIcon,
  ClockIcon,
  DatePicker,
  IconButton,
  iconFor,
  LockIcon,
  PencilIcon,
  TextArea,
  TextInput,
  ToggleBar,
} from "@modora/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

interface ChatterMessage {
  id: number;
  date: string | null;
  author: string;
  subject: string;
  /** Sanitized by the server when the message was stored. */
  body: string;
  message_type: "comment" | "note" | "notification" | "email";
  email_state: "outgoing" | "sent" | "failed" | null;
  recipients: string[];
  attachments: { id: number; name: string }[];
  /** Changes of tracked fields (`tracking=True`), labels already translated. */
  changes: ChatterChange[];
}

interface ChatterChange {
  field: string;
  label: string;
  type: string;
  old: unknown;
  new: unknown;
}

interface ChatterData {
  channel: string;
  /** Whether the current user follows the record. */
  following?: boolean;
  messages: ChatterMessage[];
  followers: { id: number; contact_id: number; name: string; email: string }[];
  activities: {
    id: number;
    summary: string;
    note: string;
    date_deadline: string | null;
    user: string;
    state: string;
    kind: string | null;
    kind_id: number | null;
    icon: string | null;
    category: string | null;
    cadence: string | null;
    user_id: number | null;
  }[];
}

export interface ChatterProps {
  model: string;
  id: number;
  context?: Record<string, unknown>;
}

const EMAIL_LABELS: Record<string, string> = { outgoing: "Sending", sent: "Sent", failed: "Not sent" };

function shown(change: ChatterChange, value: unknown): string {
  if (value === null || value === undefined || value === false) return change.type === "boolean" ? "No" : "—";
  if (value === true) return "Yes";
  if (Array.isArray(value)) return String(value[1] ?? value[0]);
  if (change.type === "datetime" && typeof value === "string") return when(value);
  if (typeof value === "number" && (change.type === "float" || change.type === "monetary")) {
    return value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  return String(value);
}

function when(date: string | null): string {
  if (!date) return "";
  const moment = new Date(`${date.replace(" ", "T")}Z`);
  return Number.isNaN(moment.getTime()) ? date : moment.toLocaleString();
}

export function Chatter({ model, id, context }: ChatterProps) {
  const client = useQueryClient();
  const key = ["chatter", model, id];
  const query = useQuery({
    queryKey: key,
    queryFn: () => call<ChatterData>(model, "message_fetch", { ids: [id], context }),
  });
  const refresh = () => client.invalidateQueries({ queryKey: key });
  const channel = query.data?.channel;
  useEffect(() => {
    if (!channel) return;
    return bus.subscribe(channel, () => client.invalidateQueries({ queryKey: ["chatter", model, id] }));
  }, [channel, client, model, id]);

  const session = useSession();
  const [mode, setMode] = useState<"comment" | "note" | "activity" | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const planning = mode === "activity";
  // the activity being edited (null: a new one)
  const [editing, setEditing] = useState<number | null>(null);
  const [summary, setSummary] = useState("");
  const [deadline, setDeadline] = useState<string | null>(null);
  const [kind, setKind] = useState<number | null>(null);
  const [assignee, setAssignee] = useState<{ id: number; display_name: string } | null>(null);
  const kinds = useQuery({
    queryKey: ["activity-kinds"],
    queryFn: () =>
      call<{ id: number; name: string; summary: string | null; icon: string | null }[]>("mail.activity.kind", "search_read", {
        kwargs: { fields: ["name", "summary", "icon"] },
      }),
    enabled: planning,
    staleTime: 60_000,
  });
  const resetActivity = () => {
    setEditing(null);
    setSummary("");
    setDeadline(null);
    setKind(null);
    setAssignee(null);
  };
  const choose = (next: "comment" | "note" | "activity" | null) => {
    if (next !== "activity") resetActivity();
    setError(null);
    setMode(next);
  };
  const [mentions, setMentions] = useState<[number, string][]>([]);
  const [mentionMatches, setMentionMatches] = useState<[number, string][]>([]);
  const mentionQuery = mode ? (/(?:^|\s)@([^\s@]{1,40})$/.exec(text)?.[1] ?? null) : null;
  const [search, setSearch] = useState<string | null>(null);
  const [matches, setMatches] = useState<[number, string][]>([]);

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
      await refresh();
      return true;
    } catch (err) {
      setError((err as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  };

  // the chatter sits inside the record's <form>: its composers are not forms of their own
  const post = async () => {
    if (!text.trim() || !mode) return;
    const kwargs: Record<string, unknown> = { message_type: mode };
    const mentioned = mentions.filter(([, name]) => text.includes(`@${name}`)).map(([userId]) => userId);
    if (mentioned.length) kwargs.mention_ids = [...new Set(mentioned)];
    if (await run(() => call(model, "message_post", { ids: [id], args: [text], kwargs, context }))) {
      setText("");
      setMentions([]);
      choose(null);
    }
  };

  const mention = ([userId, name]: [number, string]) => {
    setText(text.replace(/@[^\s@]*$/, `@${name} `));
    setMentions([...mentions, [userId, name]]);
    setMentionMatches([]);
  };

  useEffect(() => {
    if (!mentionQuery) {
      setMentionMatches([]);
      return;
    }
    let live = true;
    call<[number, string][]>("auth.user", "name_search", { args: [mentionQuery], kwargs: { limit: 6 } })
      .then((found) => live && setMentionMatches(found))
      .catch(() => live && setMentionMatches([]));
    return () => {
      live = false;
    };
  }, [mentionQuery]);

  const schedule = async () => {
    if (!summary.trim() && !kind) return;
    let ok: boolean;
    if (editing) {
      const values: Record<string, unknown> = { kind_id: kind || false, user_id: assignee?.id ?? session.uid };
      if (summary.trim()) values.summary = summary;
      if (deadline) values.date_deadline = deadline;
      ok = await run(() => call("mail.activity", "write", { ids: [editing], args: [values] }));
    } else {
      const kwargs: Record<string, unknown> = {};
      if (summary.trim()) kwargs.summary = summary;
      if (deadline) kwargs.date_deadline = deadline;
      if (kind) kwargs.kind = kind;
      if (assignee) kwargs.user_id = assignee.id;
      ok = await run(() => call(model, "activity_schedule", { ids: [id], kwargs, context }));
    }
    if (ok) {
      resetActivity();
      setMode(null);
    }
  };
  const edit = (activity: ChatterData["activities"][number]) => {
    setEditing(activity.id);
    setSummary(activity.summary);
    setDeadline(activity.date_deadline);
    setKind(activity.kind_id);
    setAssignee(activity.user_id ? { id: activity.user_id, display_name: activity.user } : null);
    setError(null);
    setMode("activity");
  };

  useEffect(() => {
    if (!search) {
      setMatches([]);
      return;
    }
    let live = true;
    call<[number, string][]>("contact.contact", "name_search", { args: [search], kwargs: { limit: 8 } })
      .then((found) => live && setMatches(found))
      .catch(() => live && setMatches([]));
    return () => {
      live = false;
    };
  }, [search]);

  const data = query.data;
  const kindChoices = (kinds.data ?? []).map((option) => ({ value: String(option.id), label: option.name, icon: iconFor(option.icon, "check") }));
  const chosenKind = kinds.data?.find((option) => option.id === kind);
  const note = mode === "note";
  return (
    <section className="md-chatter" aria-label="Discussion">
      <div className="md-chatter-bar">
        <ToggleBar
          label="Write"
          className="md-chatter-modes"
          value={mode}
          onChange={choose}
          items={[
            { value: "comment", label: "Send message", icon: ChatIcon },
            { value: "note", label: "Log note", icon: LockIcon },
            { value: "activity", label: "Activity", icon: ClockIcon },
          ]}
        />
        <div className="md-chatter-people">
          {data && data.following !== undefined ? (
            <Button
              variant="quiet"
              size="sm"
              className={data.following ? "md-following" : undefined}
              aria-pressed={data.following}
              onClick={() => run(() => call(model, data.following ? "message_unfollow" : "message_follow", { ids: [id], context }))}
            >
              {data.following ? "Following" : "Follow"}
            </Button>
          ) : null}
          <span className="md-chatter-followers">
            {data?.followers.length ? `Followers: ${data.followers.map((f) => f.name).join(", ")}` : "No followers"}
            {search === null ? (
              <Button variant="link" size="sm" onClick={() => setSearch("")}>
                Add
              </Button>
            ) : null}
          </span>
        </div>
      </div>
      {search !== null ? (
        <div className="md-chatter-follow">
          <TextInput
            aria-label="Add a follower"
            placeholder="Contact name…"
            value={search}
            autoFocus
            onChange={(e) => setSearch(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && e.preventDefault()}
          />
          {matches.map(([contactId, name]) => (
            <Button
              key={contactId}
              size="sm"
              onClick={async () => {
                if (await run(() => call(model, "message_subscribe", { ids: [id], args: [[contactId]], context }))) setSearch(null);
              }}
            >
              {name}
            </Button>
          ))}
          <Button variant="link" size="sm" onClick={() => setSearch(null)}>
            Cancel
          </Button>
        </div>
      ) : null}
      {mode === "comment" || mode === "note" ? (
        <div className={`md-composer${note ? " md-composer-note" : ""}`} role="group" aria-label={note ? "New note" : "New message"}>
          {note ? (
            <span className="md-team-only">
              <LockIcon size={16} /> Team only
            </span>
          ) : null}
          <TextArea
            block
            aria-label={note ? "Note" : "Message"}
            placeholder={note ? "Log an internal note… (@ to mention)" : "Write to the followers… (@ to mention)"}
            value={text}
            autoFocus
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && mentionMatches.length) {
                e.preventDefault();
                mention(mentionMatches[0]);
              }
            }}
            rows={3}
          />
          {mentionMatches.length ? (
            <div className="md-mention-list" role="listbox" aria-label="Mention">
              {mentionMatches.map((match) => (
                <button key={match[0]} type="button" role="option" aria-selected={false} className="md-mention" onClick={() => mention(match)}>
                  <Avatar name={match[1]} size={24} />@{match[1]}
                </button>
              ))}
            </div>
          ) : null}
          <div className="md-composer-buttons">
            <Button variant="quiet" onClick={() => choose(null)}>
              Cancel
            </Button>
            <Button variant="primary" loading={busy} disabled={!text.trim()} onClick={post}>
              {note ? "Log" : "Send"}
            </Button>
          </div>
        </div>
      ) : null}
      {/* shown with its kinds (loaded when it opens): the row of kinds does not pop in above
          the focused summary, and Shift+Tab from the summary reaches them */}
      {planning && !kinds.isPending ? (
        <div className="md-composer md-composer-activity" role="group" aria-label={editing ? "Edit the activity" : "New activity"}>
          {kindChoices.length ? (
            <ToggleBar
              label="Activity kind"
              className="md-activity-kinds"
              value={kind === null ? null : String(kind)}
              onChange={(value) => setKind(value === null ? null : Number(value))}
              items={kindChoices}
            />
          ) : null}
          <TextInput
            block
            aria-label="Activity summary"
            autoFocus
            placeholder={chosenKind?.summary || chosenKind?.name || "What to do…"}
            value={summary}
            onChange={(e) => setSummary(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                schedule();
              }
            }}
          />
          <div className="md-composer-row">
            <DatePicker label="Due date" value={deadline} onChange={(day) => setDeadline(day)} placeholder="Due date" />
            <div className="md-composer-user">
              <Many2oneField
                name="user_id"
                value={assignee}
                field={{ type: "many2one", string: "Assigned to", relation: "auth.user", help: null, required: false, readonly: false, store: true, sortable: true, groupable: true }}
                attrs={{ placeholder: `Assigned to ${editing ? "" : "me"}`.trim(), options: { no_create: true, no_open: true } }}
                readonly={false}
                required={false}
                mode="form"
                record={{ model: "mail.activity", id: editing, values: {}, scope: { context: {}, uid: session.uid, today: "" } }}
                onChange={setAssignee}
                domain={[]}
                context={{}}
                models={{}}
                subviews={{}}
              />
            </div>
          </div>
          <div className="md-composer-buttons">
            <Button variant="quiet" onClick={() => choose(null)}>
              Cancel
            </Button>
            <Button variant="primary" loading={busy} disabled={!summary.trim() && !kind} onClick={schedule}>
              {editing ? "Save the activity" : "Schedule"}
            </Button>
          </div>
        </div>
      ) : null}
      {error ? (
        <div className="md-error" role="alert">
          {error}
        </div>
      ) : null}
      {data?.activities.length ? (
        <ul className="md-activities" aria-label="Activities">
          {data.activities.map((activity) => {
            const Icon = iconFor(activity.icon, "check");
            return (
              <li key={activity.id} className={`md-activity md-activity-${activity.state}`}>
                <span className="md-activity-icon" aria-hidden="true">
                  <Icon size={18} />
                </span>
                <div className="md-activity-text">
                  <strong className="md-activity-summary">{activity.summary}</strong>
                  <span className="md-activity-meta">
                    {activity.kind ? <span className="md-activity-kind">{activity.kind}</span> : null}
                    <time dateTime={activity.date_deadline ?? undefined}>{activity.date_deadline}</time>
                    <span>{activity.user}</span>
                    {activity.cadence ? <span className="md-activity-cadence">{activity.cadence}</span> : null}
                  </span>
                </div>
                <div className="md-activity-buttons">
                  <IconButton icon={PencilIcon} label={`Edit ${activity.summary}`} onClick={() => edit(activity)} />
                  <Button variant="quiet" size="sm" icon={CheckIcon} onClick={() => run(() => call("mail.activity", "action_done", { ids: [activity.id] }))}>
                    Done
                  </Button>
                </div>
              </li>
            );
          })}
        </ul>
      ) : null}
      {query.error ? <div className="md-error">{(query.error as Error).message}</div> : null}
      <ol className="md-messages" aria-label="Messages">
        {data?.messages.map((message) => (
          <li key={message.id} className={`md-message md-message-${message.message_type}`}>
            <Avatar name={message.author || "?"} size={36} className="md-message-avatar" />
            <div className="md-message-main">
              <div className="md-message-head">
                <strong>{message.author}</strong> <time>{when(message.date)}</time>
                {message.message_type === "note" ? (
                  <span className="md-team-only">
                    <LockIcon size={14} /> Team only
                  </span>
                ) : null}
                {message.email_state ? (
                  <span className={`md-email-state md-email-${message.email_state}`}>{EMAIL_LABELS[message.email_state]}</span>
                ) : null}
              </div>
              {message.subject ? <div className="md-message-subject">{message.subject}</div> : null}
              {/* sanitized by the server when stored (modora.tools.html) */}
              <div className="md-message-body" dangerouslySetInnerHTML={{ __html: message.body }} />
              {message.changes?.length ? (
                <ul className="md-message-changes" aria-label="Changes">
                  {message.changes.map((change) => (
                    <li key={change.field} data-field={change.field}>
                      <span className="md-change-old">{shown(change, change.old)}</span>
                      <span aria-hidden="true"> → </span>
                      <span className="md-change-new">{shown(change, change.new)}</span>
                      <span className="md-change-label"> ({change.label})</span>
                    </li>
                  ))}
                </ul>
              ) : null}
              {message.recipients.length ? <div className="md-message-to">To: {message.recipients.join(", ")}</div> : null}
              {message.attachments.length ? (
                <div className="md-message-files">
                  {message.attachments.map((file) => (
                    <a key={file.id} href={`/web/content/${file.id}?download=1`}>
                      {file.name}
                    </a>
                  ))}
                </div>
              ) : null}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
