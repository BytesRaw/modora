// SPDX-License-Identifier: Apache-2.0
/** The messages of a room, from the last ones back, and the composer below them. */

import { bus, call, useSession } from "@modora/core";
import {
  ArrowDownIcon, Avatar, ChatIcon, cx, EmptyState, FileIcon, fileKind, FileLinks, formatBytes, IconButton, LinkIcon, Menu, MoreIcon, Orb, PencilIcon, PinIcon, ReplyIcon, Skeleton,
  SmileIcon, TrashIcon, useConfirm, useToast,
} from "@modora/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type MouseEvent, memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { setState, useOra } from "../ora";
import { CallBar, CallMessage } from "./call/buttons";
import { RecordCard } from "./cards";
import { Composer, type ComposerHandle, type Outgoing } from "./composer";
import { QUICK } from "./emoji";
import { EmojiPicker } from "./emoji-picker";
import {
  addMessage, changeMessage, clock, dayName, errorText, type History, historyKey, isShown, merge, type Message, moment, PAGE, patchRoom, type RecordRef,
  type Room, showing, typists, usePresenceOf,
} from "./store";

export interface ConversationProps {
  room: Room;
  /** Go to an address of the client. */
  onGo: (url: string) => void;
  /** Show the messages around this one, and mark it. */
  around?: number | null;
  record?: (RecordRef & { label: string }) | null;
  onRecordGone?: () => void;
  autoFocus?: boolean;
}

const fetchHistory = (room: number, kwargs: Record<string, unknown>) => call<History>("discuss.room", "history", { ids: [room], kwargs: { limit: PAGE, ...kwargs } });

const GROUP = 5 * 60_000;
/** From how many unread messages on a summary is worth offering. */
const MISSED = 10;

export function Conversation({ room, onGo, around = null, record, onRecordGone, autoFocus = false }: ConversationProps) {
  const session = useSession();
  const client = useQueryClient();
  const confirm = useConfirm();
  const toast = useToast();
  const key = historyKey(room.id);
  const query = useQuery({ queryKey: key, queryFn: () => fetchHistory(room.id, {}), staleTime: Number.POSITIVE_INFINITY });
  const [reply, setReply] = useState<Message | null>(null);
  const [editing, setEditing] = useState<Message | null>(null);
  const [active, setActive] = useState<number | null>(null);
  const [marked, setMarked] = useState<number | null>(null);
  const [atEnd, setAtEnd] = useState(true);
  const [pending, setPending] = useState<{ key: number; text: string }[]>([]);
  const [dropping, setDropping] = useState(false);
  // the line "New": where the user had read to when they came
  const [readTo] = useState(() => (room.unread ? room.last_read_id : null));
  // much was said meanwhile: Ora can sum it up, in the user's own chat with it
  const ora = useOra();
  const [missed] = useState(() => room.unread >= MISSED && session.modules.includes("discuss_ai"));
  const summarise = useMemo(
    () =>
      ora && missed
        ? () => setState({ open: true, chatId: null, ask: `Summarise what I missed in ${room.name} (room ${room.id}, after message ${readTo ?? 0}).` })
        : undefined,
    [ora, missed, room.name, room.id, readTo],
  );
  const list = useRef<HTMLDivElement>(null);
  const inside = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const loading = useRef(false);
  const anchor = useRef<{ height: number; top: number } | null>(null);
  const composer = useRef<ComposerHandle>(null);
  const keys = useRef(0);
  const history = query.data;
  const messages = history?.messages;
  const newer = useRef(false);
  newer.current = Boolean(history?.newer);

  useEffect(() => showing(room.id), [room.id]);
  useEffect(() => {
    if (autoFocus) composer.current?.focus();
  }, [autoFocus]);

  // ---------------------------------------------------------------- the place in the list
  const toEnd = useCallback(() => {
    const element = list.current;
    if (element) element.scrollTop = element.scrollHeight;
  }, []);
  const reveal = useCallback((id: number) => {
    const element = list.current?.querySelector<HTMLElement>(`[data-message="${id}"]`);
    if (!element) return false;
    element.scrollIntoView({ block: "center" });
    const all = list.current as HTMLDivElement;
    // one of the last messages: the end is in view too, and so read
    stick.current = all.scrollHeight - all.scrollTop - all.clientHeight < 40 && !newer.current;
    setMarked(id);
    return true;
  }, []);
  const opened = useRef(false);
  useLayoutEffect(() => {
    const element = list.current;
    if (!element || !messages) return;
    if (anchor.current) {
      element.scrollTop = anchor.current.top + element.scrollHeight - anchor.current.height;
      anchor.current = null;
    } else if (!opened.current) {
      opened.current = true;
      const fresh = around ? null : element.querySelector<HTMLElement>(".md-talk-new");
      if (fresh) {
        fresh.scrollIntoView({ block: "center" });
        stick.current = element.scrollHeight - element.scrollTop - element.clientHeight < 40;
      } else toEnd();
    } else if (stick.current) toEnd();
  }, [messages, pending.length, around, toEnd]);
  // pictures that load below push the end away
  useEffect(() => {
    const content = inside.current;
    if (!content || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => stick.current && toEnd());
    observer.observe(content);
    return () => observer.disconnect();
  }, [toEnd, messages === undefined]);

  const jump = useCallback(
    async (id: number) => {
      if (reveal(id)) return;
      try {
        const page = await fetchHistory(room.id, { around: id });
        client.setQueryData<History>(historyKey(room.id), page);
        requestAnimationFrame(() => {
          if (!reveal(id)) toast.show("This message is no longer there.");
        });
      } catch (error) {
        toast.show({ message: errorText(error), tone: "danger" });
      }
    },
    [client, reveal, room.id, toast],
  );
  const ready = messages !== undefined;
  useEffect(() => {
    if (around && ready) void jump(around);
  }, [around, ready, jump]);
  useEffect(() => {
    if (!marked) return;
    const timer = setTimeout(() => setMarked(null), 2_500);
    return () => clearTimeout(timer);
  }, [marked]);

  const more = async (where: "older" | "newer") => {
    if (!history?.[where] || loading.current || !history.messages.length) return;
    loading.current = true;
    try {
      const from = where === "older" ? { before: history.messages[0].id } : { after: history.messages[history.messages.length - 1].id };
      const page = await fetchHistory(room.id, from);
      const element = list.current;
      if (where === "older" && element) anchor.current = { height: element.scrollHeight, top: element.scrollTop };
      client.setQueryData<History>(key, (now) => now && merge(now, page.messages, { [where]: page[where] }));
    } catch (error) {
      toast.show({ message: errorText(error), tone: "danger" });
    } finally {
      loading.current = false;
    }
  };
  const latest = async () => {
    stick.current = true;
    if (history?.newer) client.setQueryData<History>(key, await fetchHistory(room.id, {}));
    toEnd();
  };
  const onScroll = () => {
    const element = list.current;
    if (!element) return;
    const below = element.scrollHeight - element.scrollTop - element.clientHeight;
    stick.current = below < 40 && !history?.newer;
    setAtEnd(below < 200 && !history?.newer);
    if (element.scrollTop < 300) void more("older");
    if (below < 300) void more("newer");
  };

  // ---------------------------------------------------------------- read
  const last = messages?.[messages.length - 1]?.id ?? 0;
  const unread = room.last_read_id < last || room.mentions > 0;
  const read = useCallback(() => {
    if (!last || !unread || !stick.current || !isShown(room.id) || history?.newer) return;
    patchRoom(client, room.id, () => ({ last_read_id: last, unread: 0, mentions: 0 }));
    call("discuss.room", "mark_read", { ids: [room.id], args: [last] }).catch(() => undefined);
  }, [client, last, unread, room.id, history?.newer]);
  useEffect(() => {
    read();
    window.addEventListener("focus", read);
    document.addEventListener("visibilitychange", read);
    return () => {
      window.removeEventListener("focus", read);
      document.removeEventListener("visibilitychange", read);
    };
  }, [read, atEnd, marked]);
  // away for long: the messages the bus no longer has
  useEffect(() => bus.onReturn(() => stick.current && client.invalidateQueries({ queryKey: historyKey(room.id) })), [client, room.id]);

  // ---------------------------------------------------------------- changes
  const change = useCallback(
    async (message: Message, method: string, args: unknown[] = []) => {
      try {
        const next = await call<Message | boolean>("discuss.message", method, { ids: [message.id], args });
        if (typeof next === "object") changeMessage(client, next);
      } catch (error) {
        toast.show({ message: errorText(error), tone: "danger" });
      }
    },
    [client, toast],
  );
  const actions = useMemo<MessageActions>(
    () => ({
      react: (message, emoji) => void change(message, "react", [emoji]),
      reply: (message) => {
        setEditing(null);
        setReply(message);
      },
      edit: (message) => {
        setReply(null);
        setEditing(message);
      },
      pin: (message) => void change(message, "pin", [!message.pinned]),
      copy: (message) => {
        const url = `${window.location.origin}/web/discuss/${message.room_id}?message=${message.id}`;
        navigator.clipboard?.writeText(url).then(() => toast.show("Link copied"), () => toast.show(url));
      },
      remove: async (message) => {
        const sure = await confirm({ title: "Delete this message?", message: "Its text and files are gone for everyone.", confirmLabel: "Delete", tone: "danger" });
        if (sure) void change(message, "remove");
      },
      jump: (id) => void jump(id),
      go: onGo,
      activate: setActive,
    }),
    [change, confirm, jump, onGo, toast],
  );
  const finished = useCallback(() => {
    setReply(null);
    setEditing(null);
  }, []);
  const send = async (outgoing: Outgoing) => {
    const mine = { key: ++keys.current, text: outgoing.text };
    stick.current = true;
    if (history?.newer) await latest();
    setPending((all) => [...all, mine]);
    try {
      addMessage(client, await call<Message>("discuss.room", "post", { ids: [room.id], kwargs: { ...outgoing } }));
    } finally {
      setPending((all) => all.filter((entry) => entry !== mine));
    }
  };
  const onClick = (event: MouseEvent) => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.defaultPrevented) return;
    const link = (event.target as HTMLElement).closest("a");
    if (!link?.getAttribute("href")?.startsWith("/web/") || link.hasAttribute("data-file")) return;
    event.preventDefault();
    onGo(link.getAttribute("href") as string);
  };

  const name = room.kind === "direct" ? room.name : `#${room.name}`;
  return (
    <section
      className="md-talk"
      aria-label={`Conversation: ${room.name}`}
      data-dropping={dropping || undefined}
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes("Files")) return;
        event.preventDefault();
        setDropping(true);
      }}
      onDragLeave={(event) => !event.currentTarget.contains(event.relatedTarget as Node | null) && setDropping(false)}
      onDrop={(event) => {
        if (!event.dataTransfer.files.length) return;
        event.preventDefault();
        setDropping(false);
        composer.current?.addFiles([...event.dataTransfer.files]);
      }}
    >
      <CallBar room={room} />
      <div className="md-talk-list" ref={list} onScroll={onScroll} onClick={onClick} role="log" aria-label="Messages" aria-live="polite" tabIndex={0}>
        {query.isPending ? <Skeleton lines={6} /> : null}
        {query.error ? (
          <div className="md-error" role="alert">
            {errorText(query.error)}
          </div>
        ) : null}
        {history && !messages?.length && !pending.length ? (
          <EmptyState icon={ChatIcon} title={room.kind === "direct" ? "Say hello" : `This is the beginning of ${name}`}>
            {room.description || "Nothing was said here yet."}
          </EmptyState>
        ) : null}
        <div className="md-talk-messages" ref={inside} onPointerLeave={() => setActive(null)}>
          {messages?.map((message, i) => {
            const before = messages[i - 1];
            const newDay = !before || dayName(before.date) !== dayName(message.date);
            const fresh = readTo !== null && message.id > readTo && (!before || before.id <= readTo) && message.author?.id !== session.uid;
            const goesOn = Boolean(
              before && !newDay && !fresh && !message.reply && before.author?.id === message.author?.id && moment(message.date).getTime() - moment(before.date).getTime() < GROUP,
            );
            return (
              <Row
                key={message.id}
                message={message}
                room={message.call ? room : undefined}
                day={newDay ? dayName(message.date) : null}
                fresh={fresh}
                goesOn={goesOn}
                active={active === message.id}
                marked={marked === message.id}
                uid={session.uid}
                owner={room.role === "owner" && room.kind !== "direct"}
                actions={actions}
                onSummarise={fresh ? summarise : undefined}
              />
            );
          })}
          {pending.map((mine) => (
            <div key={`p${mine.key}`} className="md-talk-message md-talk-pending" aria-busy="true">
              <Avatar name={session.name} size={36} />
              <div className="md-talk-body">
                <p>{mine.text || "Sending…"}</p>
              </div>
            </div>
          ))}
        </div>
      </div>
      {atEnd ? null : (
        <button type="button" className="md-talk-latest md-glass md-glass-float" onClick={() => void latest()}>
          <ArrowDownIcon size={18} /> {room.unread ? `${room.unread > 99 ? "99+" : room.unread} new` : "Latest"}
        </button>
      )}
      <Typing room={room.id} />
      <Composer
        ref={composer}
        room={room}
        label={`Message ${name}`}
        reply={reply}
        editing={editing}
        record={record}
        onRecordGone={onRecordGone}
        onDone={finished}
        onSend={send}
        onEdit={async (message, text, mentions) => changeMessage(client, await call<Message>("discuss.message", "edit", { ids: [message.id], args: [text, mentions] }))}
        onEditLast={() => {
          const mine = [...(messages ?? [])].reverse().find((message) => message.author?.id === session.uid && !message.deleted && message.text !== null);
          if (mine) actions.edit(mine);
        }}
      />
    </section>
  );
}

function Typing({ room }: { room: number }) {
  const who = typists.use()[room] ?? [];
  const names = who.map((person) => person.name.split(" ")[0]);
  return (
    <p className="md-talk-typing" aria-live="polite">
      {names.length === 0 ? "" : names.length === 1 ? `${names[0]} is typing…` : names.length === 2 ? `${names[0]} and ${names[1]} are typing…` : "Several people are typing…"}
    </p>
  );
}

// ------------------------------------------------------------------ one message
interface MessageActions {
  react: (message: Message, emoji: string) => void;
  reply: (message: Message) => void;
  edit: (message: Message) => void;
  pin: (message: Message) => void;
  copy: (message: Message) => void;
  remove: (message: Message) => void;
  jump: (id: number) => void;
  go: (url: string) => void;
  activate: (id: number | null) => void;
}

const Row = memo(function Row({
  message, room, day, fresh, goesOn, active, marked, uid, owner, actions, onSummarise,
}: {
  message: Message;
  /** Only for the line of a call. */
  room?: Room;
  day: string | null;
  fresh: boolean;
  goesOn: boolean;
  active: boolean;
  marked: boolean;
  uid: number;
  owner: boolean;
  actions: MessageActions;
  onSummarise?: () => void;
}) {
  const presence = usePresenceOf(message.author?.id);
  const name = message.author?.name ?? "Former user";
  const mentioned = message.everyone || message.mentions.includes(uid);
  return (
    <>
      {day ? (
        <div className="md-talk-day" role="separator" aria-label={day}>
          <span>{day}</span>
        </div>
      ) : null}
      {fresh ? (
        <div className="md-talk-new" role="separator" aria-label="New messages">
          {onSummarise ? (
            <button type="button" onClick={onSummarise}>
              <Orb size={16} /> Summarise
            </button>
          ) : null}
          <span>New</span>
        </div>
      ) : null}
      <div
        className={cx("md-talk-message", goesOn && "md-talk-goes-on", mentioned && message.author?.id !== uid && "md-talk-mentioned", marked && "md-talk-marked")}
        data-message={message.id}
        tabIndex={-1}
        onPointerEnter={() => actions.activate(message.id)}
        onPointerDown={() => actions.activate(message.id)}
        onFocus={() => actions.activate(message.id)}
      >
        {goesOn ? <time className="md-talk-time">{clock(message.date)}</time> : message.author?.bot ? <Orb size={36} /> : <Avatar name={name} size={36} presence={presence} />}
        <div className="md-talk-main">
          {goesOn ? null : (
            <div className="md-talk-head">
              <strong>{name}</strong>
              <time dateTime={message.date} title={moment(message.date).toLocaleString()}>
                {clock(message.date)}
              </time>
              {message.pinned ? <PinIcon size={14} aria-label="Pinned" /> : null}
            </div>
          )}
          {message.reply ? (
            <button type="button" className="md-talk-reply" onClick={() => actions.jump((message.reply as { id: number }).id)}>
              <ReplyIcon size={14} />
              <strong>{message.reply.author ?? "Former user"}</strong>
              <span>{message.reply.text === null ? "Deleted message" : message.reply.text || "Files"}</span>
            </button>
          ) : null}
          {message.deleted ? (
            <p className="md-talk-gone">Message deleted</p>
          ) : message.call && room ? (
            <CallMessage message={message} line={message.call} room={room} />
          ) : (
            <>
              {/* made by the server from the escaped text (discuss.text), or sanitized there */}
              {message.body ? <div className="md-talk-body" dangerouslySetInnerHTML={{ __html: message.body }} /> : null}
              {message.edited ? <small className="md-talk-edited">edited</small> : null}
              {message.records.map((record) => (
                <RecordCard key={`${record.model}:${record.id}`} of={record} onGo={actions.go} />
              ))}
              {message.files.length ? <Files files={message.files} /> : null}
              {message.reactions.length ? (
                <div className="md-talk-reactions">
                  {message.reactions.map(({ emoji, users }) => {
                    const names = users.map((user) => (user.id === uid ? "You" : user.name)).join(", ");
                    return (
                      <button
                        key={emoji}
                        type="button"
                        className="md-talk-reaction"
                        aria-pressed={users.some((user) => user.id === uid)}
                        aria-label={`${emoji} ${users.length}: ${names}`}
                        title={names}
                        onClick={() => actions.react(message, emoji)}
                      >
                        <span aria-hidden="true">{emoji}</span> {users.length}
                      </button>
                    );
                  })}
                </div>
              ) : null}
            </>
          )}
        </div>
        {!message.deleted ? (
          active ? (
            <Tools message={message} mine={message.author?.id === uid} owner={owner} actions={actions} />
          ) : (
            // the keyboard gets here, and the tools appear
            <button type="button" className="md-talk-tools-hook" aria-label={`Actions on the message of ${name}`} onFocus={() => actions.activate(message.id)} />
          )
        ) : null}
      </div>
    </>
  );
});

function Tools({ message, mine, owner, actions }: { message: Message; mine: boolean; owner: boolean; actions: MessageActions }) {
  const [emoji, setEmoji] = useState(false);
  return (
    <div className="md-talk-tools md-glass md-glass-float" role="toolbar" aria-label="Message">
      {QUICK.slice(0, 3).map((value) => (
        <button key={value} type="button" className="md-talk-quick" aria-label={`React with ${value}`} onClick={() => actions.react(message, value)}>
          {value}
        </button>
      ))}
      <EmojiPicker open={emoji} onOpenChange={setEmoji} onPick={(value) => actions.react(message, value)} trigger={<IconButton icon={SmileIcon} label="React" />} />
      <IconButton icon={ReplyIcon} label="Answer" onClick={() => actions.reply(message)} />
      <Menu
        label="Message"
        trigger={<IconButton icon={MoreIcon} label="More" />}
        entries={[
          { label: "Copy link", icon: LinkIcon, onSelect: () => actions.copy(message) },
          { label: message.pinned ? "Unpin" : "Pin", icon: PinIcon, onSelect: () => actions.pin(message) },
          ...(mine && message.text !== null ? [{ label: "Edit", icon: PencilIcon, onSelect: () => actions.edit(message) }] : []),
          ...(mine || owner ? [{ label: "Delete", icon: TrashIcon, danger: true, onSelect: () => actions.remove(message) }] : []),
        ]}
      />
    </div>
  );
}

/** The files of a message: a press shows them here, one after the other. */
function Files({ files }: { files: Message["files"] }) {
  const viewed = files.map(({ id, name, mimetype, size }) => ({ id, name, size, type: mimetype, src: `/web/content/${id}`, download: `/web/content/${id}?download=1` }));
  return (
    <FileLinks files={viewed} className="md-talk-files">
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
