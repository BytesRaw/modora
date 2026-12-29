// SPDX-License-Identifier: Apache-2.0
/**
 * The chatter of a form (`ui.chatter()`, PLAN P7.5): the record's messages, followers and
 * activities from `mail.thread.message_fetch`, a composer for messages (emailed to the
 * followers) and internal notes, refreshed live through the bus channel of the thread.
 */

import { locale, rich, t } from "@modora/i18n";
import { bus, call, useUnsaved, useUploads } from "@modora/core";
import { Avatar, Button, ChatIcon, Checkbox, CheckIcon, ChosenFile, ClipIcon, ClockIcon, FileIcon, IconButton, iconFor, LockIcon, MessageFiles, PencilIcon, TextArea, TextInput, ToggleBar, TrashIcon, useConfirm } from "@modora/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type ClipboardEvent, useEffect, useRef, useState } from "react";
import { ActivityComposer, type ActivityValues } from "./activity-composer";
import { ChatterFiles, type RecordFile } from "./chatter-files";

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
  attachments: { id: number; name: string; mimetype: string; size: number }[];
  /** Changes of tracked fields (`tracking=True`), labels already translated. */
  changes: ChatterChange[];
  /** Taken back: only its place is left. */
  deleted?: boolean;
  /** The user may take it back: their own (administrators: any), when nobody has it by email. */
  deletable?: boolean;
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
  /** The files of the record, with a message or without one. */
  files?: RecordFile[];
  /** Whether the user may add files to the record. */
  can_attach?: boolean;
  followers: { id: number; contact_id: number; name: string; email: string }[];
  /** The people outside the record is about (a deal's customer) who do not follow it. */
  suggested?: { contact_id: number; name: string; email: string }[];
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
    /** Where it takes place, e.g. its event in the agenda. */
    url: string | null;
    user_id: number | null;
  }[];
}

export interface ChatterProps {
  model: string;
  id: number;
  context?: Record<string, unknown>;
}

type Mode = "comment" | "note" | "activity" | "files";

const EMAIL_LABELS: Record<string, string> = { outgoing: t("Sending"), sent: t("Sent"), failed: t("Not sent") };

function shown(change: ChatterChange, value: unknown): string {
  if (value === null || value === undefined || value === false) return change.type === "boolean" ? t("No") : "—";
  if (value === true) return t("Yes");
  if (Array.isArray(value)) return String(value[1] ?? value[0]);
  if (change.type === "datetime" && typeof value === "string") return when(value);
  if (typeof value === "number" && (change.type === "float" || change.type === "monetary")) {
    return value.toLocaleString(locale(), { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }
  return String(value);
}

function when(date: string | null): string {
  if (!date) return "";
  const moment = new Date(`${date.replace(" ", "T")}Z`);
  return Number.isNaN(moment.getTime()) ? date : moment.toLocaleString(locale());
}

/** What stands for the content of a message that has none left. */
function gone(message: ChatterMessage): string | null {
  if (message.deleted) return message.message_type === "note" ? t("Note deleted") : t("Message deleted");
  const written = message.message_type === "comment" || message.message_type === "note";
  return written && !message.body && !message.subject && !message.attachments.length ? t("File deleted") : null;
}

/** The query of a record's thread: the form asks for it along with the record. */
export function threadQuery({ model, id, context }: ChatterProps) {
  return {
    queryKey: ["chatter", model, id],
    queryFn: () => call<ChatterData>(model, "message_fetch", { ids: [id], context, together: true }),
  };
}

export function Chatter({ model, id, context }: ChatterProps) {
  const client = useQueryClient();
  const { queryKey: key, ...options } = threadQuery({ model, id, context });
  const query = useQuery({ queryKey: key, ...options });
  const refresh = () => client.invalidateQueries({ queryKey: key });
  const channel = query.data?.channel;
  useEffect(() => {
    if (!channel) return;
    return bus.subscribe(channel, () => client.invalidateQueries({ queryKey: ["chatter", model, id] }));
  }, [channel, client, model, id]);

  const confirm = useConfirm();
  const [mode, setMode] = useState<Mode | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const uploads = useUploads((failure) => setError((failure as Error).message));
  const picker = useRef<HTMLInputElement>(null);
  const [dropping, setDropping] = useState(false);
  const addFiles = (files: Iterable<File>) => {
    setError(null);
    uploads.add(files);
  };
  const written = Boolean(text.trim() || uploads.files.length);
  useUnsaved(written);
  // the activity being edited (null: a new one)
  const [editing, setEditing] = useState<ActivityValues | null>(null);
  const choose = (next: Mode | null) => {
    if (next !== "activity") setEditing(null);
    setError(null);
    setMode(next);
  };
  // whom the message is emailed to besides the followers
  const [also, setAlso] = useState<number[]>([]);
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
    if (!written || uploads.uploading || !mode) return;
    const kwargs: Record<string, unknown> = { message_type: mode };
    const mentioned = mentions.filter(([, name]) => text.includes(`@${name}`)).map(([userId]) => userId);
    if (mentioned.length) kwargs.mention_ids = [...new Set(mentioned)];
    if (mode === "comment" && also.length) kwargs.recipient_ids = also;
    const posted = uploads.files;
    if (posted.length) kwargs.attachment_ids = posted.map((file) => file.id);
    if (await run(() => call(model, "message_post", { ids: [id], args: [text], kwargs, context }))) {
      setText("");
      uploads.setFiles((all) => all.filter((file) => !posted.includes(file))); // one may have come since
      setMentions([]);
      setAlso([]);
      choose(null);
    }
  };

  const takeBack = (message: ChatterMessage) => {
    const note = message.message_type === "note";
    return confirm({
      title: note ? t("Delete this note?") : t("Delete this message?"),
      message: t("Its text and files are removed for everyone, and “{Message} deleted” stays in its place. This cannot be undone.", { Message: note ? t("Note") : t("Message") }),
      confirmLabel: t("Delete"),
      tone: "danger",
      action: async () => {
        await call(model, "message_delete", { ids: [id], args: [message.id], context });
        await refresh();
      },
    });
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

  const edit = (activity: ActivityValues) => {
    setEditing(activity);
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
  const note = mode === "note";
  return (
    <section className="md-chatter" aria-label={t("Discussion")}>
      <div className="md-chatter-bar">
        <ToggleBar
          label={t("Write")}
          className="md-chatter-modes"
          value={mode}
          onChange={choose}
          items={[
            { value: "comment", label: t("Send message"), icon: ChatIcon },
            { value: "note", label: t("Log note"), icon: LockIcon },
            { value: "activity", label: t("Activity"), icon: ClockIcon },
            { value: "files", label: t("Files"), icon: FileIcon, badge: data?.files?.length },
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
              {data.following ? t("Following") : t("Follow")}
            </Button>
          ) : null}
          <span className="md-chatter-followers">
            {data?.followers.length ? `Followers: ${data.followers.map((f) => f.name).join(", ")}` : t("No followers")}
            {search === null ? (
              <Button variant="link" size="sm" onClick={() => setSearch("")}>
                {t("Add")}
              </Button>
            ) : null}
          </span>
        </div>
      </div>
      {search !== null ? (
        <div className="md-chatter-follow">
          <TextInput
            aria-label={t("Add a follower")}
            placeholder={t("Contact name…")}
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
            {t("Cancel")}
          </Button>
        </div>
      ) : null}
      {mode === "comment" || mode === "note" ? (
        <div
          className={`md-composer${note ? " md-composer-note" : ""}`}
          role="group"
          aria-label={note ? t("New note") : t("New message")}
          data-dropping={dropping || undefined}
          onDragOver={(event) => {
            if (!event.dataTransfer.types.includes("Files")) return;
            event.preventDefault();
            setDropping(true);
          }}
          onDragLeave={(event) => !event.currentTarget.contains(event.relatedTarget as Node | null) && setDropping(false)}
          onDrop={(event) => {
            setDropping(false);
            if (!event.dataTransfer.files.length) return;
            event.preventDefault();
            addFiles([...event.dataTransfer.files]);
          }}
        >
          {note ? (
            <span className="md-team-only">
              <LockIcon size={16} /> {t("Team only")}
            </span>
          ) : null}
          <TextArea
            block
            aria-label={note ? t("Note") : t("Message")}
            placeholder={note ? t("Log an internal note… (@ to mention)") : t("Write to the followers… (@ to mention)")}
            value={text}
            autoFocus
            onChange={(e) => setText(e.target.value)}
            onPaste={(e: ClipboardEvent) => {
              const pasted = [...e.clipboardData.files];
              if (!pasted.length || e.clipboardData.getData("text/plain")) return;
              e.preventDefault();
              addFiles(pasted);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && mentionMatches.length) {
                e.preventDefault();
                mention(mentionMatches[0]);
              }
            }}
            rows={3}
          />
          {mentionMatches.length ? (
            <div className="md-mention-list" role="listbox" aria-label={t("Mention")}>
              {mentionMatches.map((match) => (
                <button key={match[0]} type="button" role="option" aria-selected={false} className="md-mention" onClick={() => mention(match)}>
                  <Avatar name={match[1]} size={24} />@{match[1]}
                </button>
              ))}
            </div>
          ) : null}
          {!note && data?.suggested?.length ? (
            <div className="md-composer-also" role="group" aria-label={t("Also email")}>
              {data.suggested.map(({ contact_id, name, email }) => (
                <Checkbox
                  key={contact_id}
                  checked={also.includes(contact_id)}
                  onChange={(on) => setAlso(on ? [...also, contact_id] : also.filter((other) => other !== contact_id))}
                  label={t("Email {name} ({email})", { name, email })}
                />
              ))}
            </div>
          ) : null}
          {uploads.files.length ? (
            <ul className="md-say-files" aria-label={note ? t("Kept with the note") : t("Sent with the message")}>
              {uploads.files.map((file) => (
                <ChosenFile key={file.key} name={file.name} size={file.size} sending={file.id === null} onRemove={() => uploads.remove(file.key)} />
              ))}
            </ul>
          ) : null}
          <div className="md-composer-buttons">
            <input
              ref={picker}
              type="file"
              multiple
              hidden
              aria-label={note ? t("Files to keep") : t("Files to send")}
              onChange={(event) => {
                addFiles([...(event.target.files ?? [])]);
                event.target.value = "";
              }}
            />
            <span className="md-composer-attach">
              <IconButton icon={ClipIcon} label={t("Attach files")} onClick={() => picker.current?.click()} />
            </span>
            <Button variant="quiet" onClick={() => choose(null)}>
              {t("Cancel")}
            </Button>
            <Button variant="primary" loading={busy} disabled={!written || uploads.uploading} onClick={post}>
              {note ? t("Log") : t("Send")}
            </Button>
          </div>
        </div>
      ) : null}
      {mode === "activity" ? (
        <ActivityComposer
          key={editing?.id ?? "new"}
          model={model}
          id={id}
          editing={editing}
          context={context}
          onCancel={() => choose(null)}
          onDone={async () => {
            await refresh();
            choose(null);
          }}
        />
      ) : null}
      {mode === "files" && data ? (
        <ChatterFiles model={model} id={id} context={context} files={data.files ?? []} canAdd={Boolean(data.can_attach)} when={when} onChange={refresh} />
      ) : null}
      {error ? (
        <div className="md-error" role="alert">
          {error}
        </div>
      ) : null}
      {data?.activities.length ? (
        <ul className="md-activities" aria-label={t("Activities")}>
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
                  {activity.url ? (
                    <a className="md-btn md-btn-quiet md-btn-sm" href={activity.url} aria-label={t("Open {summary}", { summary: activity.summary })}>
                      {t("Open")}
                    </a>
                  ) : null}
                  <IconButton icon={PencilIcon} label={t("Edit {summary}", { summary: activity.summary })} onClick={() => edit(activity)} />
                  <Button variant="quiet" size="sm" icon={CheckIcon} onClick={() => run(() => call("mail.activity", "action_done", { ids: [activity.id] }))}>
                    {t("Done")}
                  </Button>
                </div>
              </li>
            );
          })}
        </ul>
      ) : null}
      {query.error ? <div className="md-error">{(query.error as Error).message}</div> : null}
      <ol className="md-messages" aria-label={t("Messages")}>
        {data?.messages.map((message) => (
          <li key={message.id} className={`md-message md-message-${message.message_type}`}>
            <Avatar name={message.author || "?"} size={36} className="md-message-avatar" />
            <div className="md-message-main">
              <div className="md-message-head">
                <strong>{message.author}</strong> <time>{when(message.date)}</time>
                {message.message_type === "note" ? (
                  <span className="md-team-only">
                    <LockIcon size={14} /> {t("Team only")}
                  </span>
                ) : null}
                {message.email_state ? (
                  <span className={`md-email-state md-email-${message.email_state}`}>{EMAIL_LABELS[message.email_state]}</span>
                ) : null}
                {message.deletable ? (
                  <IconButton className="md-message-delete" icon={TrashIcon} label={message.message_type === "note" ? t("Delete note") : t("Delete message")} onClick={() => takeBack(message)} />
                ) : null}
              </div>
              {message.subject ? <div className="md-message-subject">{message.subject}</div> : null}
              {/* sanitized by the server when stored (modora.tools.html) */}
              {message.body ? <div className="md-message-body" dir="auto" dangerouslySetInnerHTML={{ __html: message.body }} /> : null}
              {gone(message) ? <p className="md-message-gone">{gone(message)}</p> : null}
              {message.changes?.length ? (
                <ul className="md-message-changes" aria-label={t("Changes")}>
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
              {message.recipients.length ? <div className="md-message-to">{rich("To: {recipients}", { recipients: message.recipients.join(", ") })}</div> : null}
              {message.attachments.length ? (
                <MessageFiles
                  files={message.attachments.map(({ id, name, mimetype, size }) => ({ id, name, size, type: mimetype, src: `/web/content/${id}`, download: `/web/content/${id}?download=1` }))}
                />
              ) : null}
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
