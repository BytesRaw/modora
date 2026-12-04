// SPDX-License-Identifier: Apache-2.0
/**
 * The chatter of a form (`ui.chatter()`, PLAN P7.5): the record's messages, followers and
 * activities from `mail.thread.message_fetch`, a composer for messages (emailed to the
 * followers) and internal notes, refreshed live through the bus channel of the thread.
 */

import { bus, call } from "@modora/core";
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
    category: string | null;
    cadence: string | null;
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

  const [mode, setMode] = useState<"comment" | "note" | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [planning, setPlanning] = useState(false);
  const [summary, setSummary] = useState("");
  const [deadline, setDeadline] = useState("");
  const [kind, setKind] = useState<number | null>(null);
  const kinds = useQuery({
    queryKey: ["activity-kinds"],
    queryFn: () =>
      call<{ id: number; name: string; summary: string | null }[]>("mail.activity.kind", "search_read", {
        kwargs: { fields: ["name", "summary"] },
      }),
    enabled: planning,
    staleTime: 60_000,
  });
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
      setMode(null);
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
    const kwargs: Record<string, unknown> = {};
    if (summary.trim()) kwargs.summary = summary;
    if (deadline) kwargs.date_deadline = deadline;
    if (kind) kwargs.kind = kind;
    const ok = await run(() => call(model, "activity_schedule", { ids: [id], kwargs, context }));
    if (ok) {
      setSummary("");
      setDeadline("");
      setKind(null);
      setPlanning(false);
    }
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
  return (
    <section className="md-chatter" aria-label="Discussion">
      <div className="md-chatter-bar">
        <button type="button" className={`md-button${mode === "comment" ? " md-primary" : ""}`} onClick={() => setMode(mode === "comment" ? null : "comment")}>
          Send message
        </button>
        <button type="button" className={`md-button${mode === "note" ? " md-primary" : ""}`} onClick={() => setMode(mode === "note" ? null : "note")}>
          Log note
        </button>
        <button type="button" className="md-button" onClick={() => setPlanning(!planning)}>
          Activity
        </button>
        {data && data.following !== undefined ? (
          <button
            type="button"
            className={`md-button${data.following ? " md-following" : ""}`}
            aria-pressed={data.following}
            onClick={() => run(() => call(model, data.following ? "message_unfollow" : "message_follow", { ids: [id], context }))}
          >
            {data.following ? "Following" : "Follow"}
          </button>
        ) : null}
        <span className="md-chatter-followers">
          {data?.followers.length ? `Followers: ${data.followers.map((f) => f.name).join(", ")}` : "No followers"}
          {search === null ? (
            <button type="button" className="md-link" onClick={() => setSearch("")}>
              Add
            </button>
          ) : null}
        </span>
      </div>
      {search !== null ? (
        <div className="md-chatter-follow">
          <input
            aria-label="Add a follower"
            placeholder="Contact name…"
            value={search}
            autoFocus
            onChange={(e) => setSearch(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && e.preventDefault()}
          />
          {matches.map(([contactId, name]) => (
            <button
              key={contactId}
              type="button"
              className="md-button"
              onClick={async () => {
                if (await run(() => call(model, "message_subscribe", { ids: [id], args: [[contactId]], context }))) setSearch(null);
              }}
            >
              {name}
            </button>
          ))}
          <button type="button" className="md-link" onClick={() => setSearch(null)}>
            Cancel
          </button>
        </div>
      ) : null}
      {mode ? (
        <div className="md-composer" role="group" aria-label={mode === "comment" ? "New message" : "New note"}>
          <textarea
            aria-label={mode === "comment" ? "Message" : "Note"}
            placeholder={mode === "comment" ? "Write to the followers… (@ to mention)" : "Log an internal note… (@ to mention)"}
            value={text}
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
                <button key={match[0]} type="button" role="option" aria-selected={false} className="md-button" onClick={() => mention(match)}>
                  @{match[1]}
                </button>
              ))}
            </div>
          ) : null}
          <button type="button" className="md-button md-primary" disabled={busy || !text.trim()} onClick={post}>
            {mode === "comment" ? "Send" : "Log"}
          </button>
        </div>
      ) : null}
      {planning ? (
        <div className="md-composer" role="group" aria-label="New activity">
          <select aria-label="Activity kind" value={kind ?? ""} onChange={(e) => setKind(e.target.value ? Number(e.target.value) : null)}>
            <option value="">Kind…</option>
            {kinds.data?.map((option) => (
              <option key={option.id} value={option.id}>
                {option.name}
              </option>
            ))}
          </select>
          <input
            aria-label="Activity summary"
            placeholder="What to do…"
            value={summary}
            onChange={(e) => setSummary(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                schedule();
              }
            }}
          />
          <input aria-label="Due date" type="date" value={deadline} onChange={(e) => setDeadline(e.target.value)} />
          <button type="button" className="md-button md-primary" disabled={busy || (!summary.trim() && !kind)} onClick={schedule}>
            Schedule
          </button>
        </div>
      ) : null}
      {error ? (
        <div className="md-error" role="alert">
          {error}
        </div>
      ) : null}
      {data?.activities.length ? (
        <ul className="md-activities" aria-label="Activities">
          {data.activities.map((activity) => (
            <li key={activity.id} className={`md-activity md-activity-${activity.state}`}>
              {activity.kind ? <span className={`md-badge md-activity-kind md-kind-${activity.category ?? "todo"}`}>{activity.kind}</span> : null}{" "}
              <strong>{activity.summary}</strong> <span>{activity.date_deadline}</span> <span>{activity.user}</span>
              {activity.cadence ? <span className="md-activity-cadence"> · {activity.cadence}</span> : null}
              <button type="button" className="md-link" onClick={() => run(() => call("mail.activity", "action_done", { ids: [activity.id] }))}>
                Done
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {query.error ? <div className="md-error">{(query.error as Error).message}</div> : null}
      <ol className="md-messages" aria-label="Messages">
        {data?.messages.map((message) => (
          <li key={message.id} className={`md-message md-message-${message.message_type}`}>
            <div className="md-message-head">
              <strong>{message.author}</strong> <time>{when(message.date)}</time>
              {message.message_type === "note" ? <span className="md-badge">Note</span> : null}
              {message.email_state ? (
                <span className={`md-badge md-email-${message.email_state}`}>{EMAIL_LABELS[message.email_state]}</span>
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
          </li>
        ))}
      </ol>
    </section>
  );
}
