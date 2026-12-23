// SPDX-License-Identifier: Apache-2.0
/** Where messages are written: Enter sends, Shift+Enter starts a line, `@` proposes members,
 * files are dropped, pasted or picked, and what was not sent is kept as a draft. */

import { call, connection, PAGE as CLIENT, RpcError } from "@modora/core";
import { ArrowUpIcon, Avatar, ClipIcon, CloseIcon, cx, FileIcon, formatBytes, IconButton, LinkIcon, PencilIcon, ReplyIcon, SmileIcon } from "@modora/ui";
import { type ClipboardEvent, type KeyboardEvent, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from "react";
import { EmojiPicker } from "./emoji-picker";
import { errorText, type Message, type Person, readDraft, type RecordRef, type Room, writeDraft } from "./store";

export interface Outgoing {
  text: string;
  attachment_ids: number[];
  reply_to: number | null;
  mention_ids: number[];
  everyone: boolean;
  records: RecordRef[];
}

export interface ComposerHandle {
  focus: () => void;
  addFiles: (files: Iterable<File>) => void;
}

interface Sent {
  key: number;
  name: string;
  size: number;
  /** null: on its way. */
  id: number | null;
}

async function upload(file: File): Promise<number> {
  const form = new FormData();
  form.append("file", file, file.name);
  const headers: Record<string, string> = { "X-Modora-Client": CLIENT };
  if (connection.csrfToken) headers["X-CSRF-Token"] = connection.csrfToken;
  if (connection.database) headers["X-Modora-Database"] = connection.database;
  const response = await fetch("/web/upload", { method: "POST", headers, credentials: "same-origin", body: form });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new RpcError(data?.error?.message ?? `Could not send ${file.name}`, "UploadError", response.status);
  return (data as { id: number }[])[0].id;
}

/** The members mentioned in a message that is edited, from the names marked in it. */
function mentionedIn(message: Message): Person[] {
  const body = new DOMParser().parseFromString(message.body, "text/html").body;
  return [...body.querySelectorAll<HTMLElement>(".md-mention-name[data-user]")].map((name) => ({
    id: Number(name.dataset.user),
    name: (name.textContent ?? "").replace(/^@/, ""),
  }));
}

const ALL: Person = { id: 0, name: "all" };
const TYPING_EVERY = 4_000;

export function Composer({
  room, label, reply, editing, record, onRecordGone, onDone, onSend, onEdit, onEditLast, ref,
}: {
  room: Room;
  label: string;
  reply: Message | null;
  editing: Message | null;
  /** A record to talk about: it goes with the next message. */
  record?: (RecordRef & { label: string }) | null;
  onRecordGone?: () => void;
  /** The answer or the edit was given up. */
  onDone: () => void;
  onSend: (message: Outgoing) => Promise<void>;
  onEdit: (message: Message, text: string, mentions: number[]) => Promise<void>;
  /** Up in an empty composer: change the last thing one wrote. */
  onEditLast: () => void;
  ref?: React.Ref<ComposerHandle>;
}) {
  const [text, setText] = useState(() => readDraft(room.id));
  const [files, setFiles] = useState<Sent[]>([]);
  const [mentions, setMentions] = useState<Person[]>([]);
  const [found, setFound] = useState<Person[]>([]);
  const [pick, setPick] = useState(0);
  const [caret, setCaret] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [emoji, setEmoji] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const picker = useRef<HTMLInputElement>(null);
  const next = useRef(0);
  const typed = useRef(0);
  const before = useRef("");
  /** Where the caret goes once the text that was put in is drawn. */
  const placed = useRef<number | null>(null);

  const addFiles = (list: Iterable<File>) => {
    setError(null);
    for (const file of list) {
      const key = ++next.current;
      setFiles((all) => [...all, { key, name: file.name, size: file.size, id: null }]);
      upload(file).then(
        (id) => setFiles((all) => all.map((entry) => (entry.key === key ? { ...entry, id } : entry))),
        (failure) => {
          setFiles((all) => all.filter((entry) => entry.key !== key));
          setError(errorText(failure));
        },
      );
    }
  };
  useImperativeHandle(ref, () => ({ focus: () => input.current?.focus(), addFiles }));

  // the text of an edit takes the place of the draft, which comes back after it
  useEffect(() => {
    if (!editing) return;
    before.current = readDraft(room.id);
    setText(editing.text ?? "");
    setMentions(mentionedIn(editing));
    input.current?.focus();
    return () => {
      setText(before.current);
      setMentions([]);
    };
  }, [editing, room.id]);
  useEffect(() => {
    if (reply) input.current?.focus();
  }, [reply]);
  useLayoutEffect(() => {
    const area = input.current;
    if (!area) return;
    area.style.height = "auto";
    area.style.height = `${area.scrollHeight}px`;
    // with the text, not a frame later: keys pressed in between would land at the end
    if (placed.current !== null) area.setSelectionRange(placed.current, placed.current);
    placed.current = null;
  }, [text]);

  // ---------------------------------------------------------------- mentions
  const asked = /(?:^|\s)@([^\s@]*)$/.exec(text.slice(0, caret))?.[1] ?? null;
  useEffect(() => {
    if (asked === null) {
      setFound([]);
      return;
    }
    let live = true;
    const timer = setTimeout(() => {
      call<Person[]>("discuss.room", "can_mention", { ids: [room.id], args: [asked] }).then(
        (people) => {
          if (!live) return;
          const all = room.kind !== "direct" && "all".startsWith(asked.toLowerCase());
          setFound(all ? [...people, ALL] : people);
          setPick(0);
        },
        () => live && setFound([]),
      );
    }, 120);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [asked, room.id, room.kind]);

  const insert = (value: string, replaced = 0) => {
    const at = input.current?.selectionStart ?? text.length;
    const start = at - replaced;
    change(text.slice(0, start) + value + text.slice(input.current?.selectionEnd ?? at), start + value.length);
    placed.current = start + value.length;
    input.current?.focus();
    // the emoji picker gives the focus back to its button as it closes; the caret stays
    requestAnimationFrame(() => input.current?.focus());
  };
  const mention = (person: Person) => {
    insert(`@${person.name} `, (asked?.length ?? 0) + 1);
    if (person.id) setMentions((all) => [...all, person]);
    setFound([]);
  };

  const change = (value: string, at: number) => {
    setText(value);
    setCaret(at);
    if (editing) return;
    writeDraft(room.id, value);
    if (value.trim() && Date.now() - typed.current > TYPING_EVERY) {
      typed.current = Date.now();
      call("discuss.room", "typing", { ids: [room.id] }).catch(() => undefined);
    }
  };

  // ---------------------------------------------------------------- sending
  const uploading = files.some((file) => file.id === null);
  const ready = Boolean(text.trim() || files.length || record) && !uploading;
  const send = async () => {
    if (!ready) return;
    // links to this database work whatever name the reader knows it by
    const body = text.trim().replaceAll(`${window.location.origin}/web/`, "/web/");
    const ids = [...new Set(mentions.filter((person) => body.includes(`@${person.name}`)).map((person) => person.id))];
    setError(null);
    if (editing) {
      try {
        await onEdit(editing, body, ids);
        onDone();
      } catch (failure) {
        setError(errorText(failure));
      }
      return;
    }
    const kept = { text, files, mentions };
    typed.current = 0;
    setText("");
    setFiles([]);
    setMentions([]);
    writeDraft(room.id, "");
    onDone();
    onRecordGone?.();
    try {
      await onSend({
        text: body,
        attachment_ids: files.flatMap((file) => file.id ?? []),
        reply_to: reply?.id ?? null,
        mention_ids: ids,
        everyone: room.kind !== "direct" && /(^|\s)@all\b/.test(body),
        records: record ? [{ model: record.model, id: record.id }] : [],
      });
    } catch (failure) {
      // nothing that was written is lost
      setText((now) => now || kept.text);
      setFiles((now) => (now.length ? now : kept.files));
      setMentions(kept.mentions);
      writeDraft(room.id, kept.text);
      setError(errorText(failure));
    }
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.nativeEvent.isComposing) return;
    if (found.length) {
      const step = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : 0;
      if (step) {
        event.preventDefault();
        setPick((pick + step + found.length) % found.length);
        return;
      }
      if (event.key === "Enter" || event.key === "Tab") {
        event.preventDefault();
        mention(found[pick]);
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setFound([]);
        return;
      }
    }
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void send();
    } else if (event.key === "Escape" && (reply || editing)) {
      event.preventDefault();
      event.stopPropagation();
      onDone();
    } else if (event.key === "ArrowUp" && !text && !editing) {
      event.preventDefault();
      onEditLast();
    }
  };
  const onPaste = (event: ClipboardEvent) => {
    const pasted = [...event.clipboardData.files];
    if (!pasted.length || event.clipboardData.getData("text/plain")) return;
    event.preventDefault();
    addFiles(pasted);
  };
  const about = editing ?? reply;
  return (
    <form
      className="md-say"
      onSubmit={(event) => {
        event.preventDefault();
        void send();
      }}
    >
      {found.length ? (
        <div className="md-say-people md-glass md-glass-float" role="listbox" aria-label="Mention" id={`mention-${room.id}`}>
          {found.map((person, i) => (
            <button
              key={person.id}
              type="button"
              role="option"
              aria-selected={i === pick}
              className="md-say-person"
              onPointerDown={(event) => event.preventDefault()}
              onClick={() => mention(person)}
            >
              <Avatar name={person.name} size={26} />
              <span>{person.id ? person.name : "@all"}</span>
              {person.id ? null : <small>everyone in the room</small>}
            </button>
          ))}
        </div>
      ) : null}
      {error ? (
        <div className="md-error" role="alert">
          {error}
        </div>
      ) : null}
      {about ? (
        <div className="md-say-about">
          {editing ? <PencilIcon size={16} /> : <ReplyIcon size={16} />}
          <span>{editing ? "Editing your message" : `Answering ${about.author?.name ?? "someone"}: ${(about.text ?? "").slice(0, 80)}`}</span>
          <IconButton icon={CloseIcon} label={editing ? "Stop editing" : "Do not answer"} onClick={onDone} />
        </div>
      ) : null}
      {record || files.length ? (
        <ul className="md-say-files" aria-label="Sent with the message">
          {record ? (
            <li>
              <LinkIcon size={16} />
              <span>{record.label}</span>
              <IconButton icon={CloseIcon} label={`Leave out ${record.label}`} onClick={onRecordGone} />
            </li>
          ) : null}
          {files.map((file) => (
            <li key={file.key} data-busy={file.id === null || undefined}>
              <FileIcon size={16} />
              <span>{file.name}</span>
              <small>{file.id === null ? "Sending…" : formatBytes(file.size)}</small>
              <IconButton
                icon={CloseIcon}
                label={`Leave out ${file.name}`}
                onClick={() => {
                  setFiles((all) => all.filter((entry) => entry.key !== file.key));
                  if (file.id) call("sys.attachment", "unlink", { ids: [file.id] }).catch(() => undefined);
                }}
              />
            </li>
          ))}
        </ul>
      ) : null}
      <div className={cx("md-say-box", editing && "md-say-editing")}>
        <textarea
          ref={input}
          className="md-say-input"
          aria-label={label}
          placeholder={label}
          rows={1}
          value={text}
          aria-controls={found.length ? `mention-${room.id}` : undefined}
          onChange={(event) => change(event.target.value, event.target.selectionStart)}
          onSelect={(event) => setCaret(event.currentTarget.selectionStart)}
          onKeyDown={onKeyDown}
          onPaste={onPaste}
          onBlur={() => setFound([])}
        />
        <div className="md-say-tools">
          <input
            ref={picker}
            type="file"
            multiple
            hidden
            aria-label="Files to send"
            onChange={(event) => {
              addFiles([...(event.target.files ?? [])]);
              event.target.value = "";
            }}
          />
          {editing ? null : <IconButton icon={ClipIcon} label="Attach files" onClick={() => picker.current?.click()} />}
          <EmojiPicker open={emoji} onOpenChange={setEmoji} onPick={(value) => insert(value)} trigger={<IconButton icon={SmileIcon} label="Emoji" />} />
          <IconButton icon={ArrowUpIcon} label={editing ? "Save" : "Send"} type="submit" tone="primary" disabled={!ready} />
        </div>
      </div>
    </form>
  );
}
