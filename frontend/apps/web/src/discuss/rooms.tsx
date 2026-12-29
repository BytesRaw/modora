// SPDX-License-Identifier: Apache-2.0
/** The user's rooms and direct chats, with one search for rooms, people and messages; and the
 * dialogs that make or find a room. */

import { plural, t } from "@modora/i18n";
import { call } from "@modora/core";
import {
  Avatar, Button, CountBadge, cx, Dialog, EmptyState, Field, HashIcon, IconButton, LockIcon, Menu, PhoneIcon, PlusIcon, SearchIcon, SegmentedControl, Skeleton, TagInput,
  TextInput, UsersIcon, useToast,
} from "@modora/ui";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useEffect, useState } from "react";
import { counted, errorText, type Found, type Person, ROOMS, type Room, shortDate, usePresenceOf, useRooms } from "./store";

/** `value`, once it stayed the same for a moment. */
function useSettled(value: string, delay = 250): string {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return settled;
}

/** Open the direct chat with these people; it is made when there is none. */
export function useOpenDirect(onOpen: (room: number) => void) {
  const client = useQueryClient();
  const toast = useToast();
  return async (people: number[]) => {
    try {
      const id = await call<number>("discuss.room", "open_direct", { args: [people] });
      await client.invalidateQueries({ queryKey: ROOMS });
      onOpen(id);
    } catch (error) {
      toast.show({ message: errorText(error), tone: "danger" });
    }
  };
}

export function RoomFace({ room, uid, size = 36 }: { room: Room; uid: number; size?: number }) {
  const other = room.kind === "direct" && room.people.length < 3 ? (room.people.find((person) => person.id !== uid) ?? room.people[0]) : null;
  const presence = usePresenceOf(other?.id);
  if (other) return <Avatar name={other.name} size={size} presence={presence} />;
  const Icon = room.kind === "direct" ? UsersIcon : room.kind === "open" ? HashIcon : LockIcon;
  return (
    <span className="md-room-face" style={{ width: size, height: size }} aria-hidden="true">
      <Icon size={size / 2} />
    </span>
  );
}

export interface RoomListProps {
  uid: number;
  current: number | null;
  onOpen: (room: number, message?: number) => void;
}

export function RoomList({ uid, current, onOpen }: RoomListProps) {
  const rooms = useRooms();
  const [text, setText] = useState("");
  const [dialog, setDialog] = useState<"new" | "browse" | null>(null);
  const openDirect = useOpenDirect((id) => {
    setText("");
    onOpen(id);
  });
  const words = text.trim().toLowerCase();
  const asked = useSettled(text.trim());
  const people = useQuery({
    queryKey: ["discuss", "people", asked],
    enabled: asked.length > 0,
    queryFn: () => call<Person[]>("discuss.room", "find_people", { args: [asked] }),
    placeholderData: keepPreviousData,
  });
  const found = useQuery({
    queryKey: ["discuss", "found", asked],
    enabled: asked.length > 1,
    queryFn: () => call<Found[]>("discuss.room", "find_messages", { args: [asked] }),
    placeholderData: keepPreviousData,
  });
  // a direct chat nobody wrote in yet shows to the one who opened it
  const all = (rooms.data ?? []).filter((room) => room.kind !== "direct" || room.last || room.mine || room.id === current);
  const matching = words ? all.filter((room) => room.name.toLowerCase().includes(words)) : all;
  const groups: [string, Room[]][] = words
    ? [[t("Rooms and chats"), matching]]
    : [
        [t("Pinned"), matching.filter((room) => room.pinned)],
        [t("Rooms"), matching.filter((room) => !room.pinned && room.kind !== "direct")],
        [t("Direct chats"), matching.filter((room) => !room.pinned && room.kind === "direct")],
      ];
  return (
    <nav className="md-rooms" aria-label={t("Rooms and chats")}>
      <div className="md-rooms-head">
        <TextInput
          block
          type="search"
          prefix={<SearchIcon size={18} />}
          aria-label={t("Search rooms, people and messages")}
          placeholder={t("Search")}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => event.key === "Escape" && text && (event.stopPropagation(), setText(""))}
        />
        <Menu
          label={t("New")}
          trigger={<IconButton icon={PlusIcon} label={t("New room or browse")} />}
          entries={[
            { label: t("New room"), icon: PlusIcon, onSelect: () => setDialog("new") },
            { label: t("Browse open rooms"), icon: HashIcon, onSelect: () => setDialog("browse") },
          ]}
        />
      </div>
      <div className="md-rooms-list">
        {rooms.isPending ? <Skeleton lines={5} /> : null}
        {rooms.error ? <div className="md-error">{errorText(rooms.error)}</div> : null}
        {rooms.data && !words && !all.length ? (
          <EmptyState title={t("No conversations yet")} action={<Button onClick={() => setDialog("browse")}>{t("Browse open rooms")}</Button>}>
            {t("Search for a colleague to start a chat, or join a room.")}
          </EmptyState>
        ) : null}
        {groups.map(([title, entries]) =>
          entries.length ? (
            <section key={title} aria-label={title}>
              <h2>{title}</h2>
              <ul>
                {entries.map((room) => (
                  <RoomRow key={room.id} room={room} uid={uid} current={room.id === current} onOpen={() => onOpen(room.id)} />
                ))}
              </ul>
            </section>
          ) : null,
        )}
        {words && people.data?.length ? (
          <section aria-label={t("People")}>
            <h2>{t("People")}</h2>
            <ul>
              {people.data.map((person) => (
                <li key={person.id}>
                  <PersonRow person={person} hint={person.id === uid ? t("Notes to yourself") : undefined} onClick={() => void openDirect([person.id])} />
                </li>
              ))}
            </ul>
          </section>
        ) : null}
        {words.length > 1 && found.data?.length ? (
          <section aria-label={t("Messages found")}>
            <h2>{t("Messages")}</h2>
            <ul>
              {found.data.map((message) => (
                <li key={message.id}>
                  <button type="button" className="md-room md-room-found" onClick={() => onOpen(message.room_id, message.id)}>
                    <Avatar name={message.author?.name ?? "?"} size={30} />
                    <span className="md-room-text">
                      <span className="md-room-name">
                        <strong>{message.author?.name ?? t("Former user")}</strong>
                        <time>{shortDate(message.date)}</time>
                      </span>
                      <span className="md-room-last" dir="auto">{message.text}</span>
                      <small>{message.room}</small>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        ) : null}
        {words && !matching.length && people.data && !people.data.length && !found.data?.length ? <p className="md-rooms-none">{t("Nothing found for “{text}”.", { text: text.trim() })}</p> : null}
      </div>
      {dialog === "new" ? <NewRoom onClose={() => setDialog(null)} onOpen={onOpen} /> : null}
      {dialog === "browse" ? <BrowseRooms onClose={() => setDialog(null)} onOpen={onOpen} onNew={() => setDialog("new")} /> : null}
    </nav>
  );
}

export function PersonRow({ person, hint, onClick }: { person: Person; hint?: string; onClick: () => void }) {
  const presence = usePresenceOf(person.id);
  return (
    <button type="button" className="md-room" onClick={onClick}>
      <Avatar name={person.name} size={30} presence={presence} />
      <span className="md-room-text">
        <strong>{person.name}</strong>
        {hint || presence ? <small>{hint ?? (presence === "online" ? t("Online") : t("Away"))}</small> : null}
      </span>
    </button>
  );
}

function RoomRow({ room, uid, current, onOpen }: { room: Room; uid: number; current: boolean; onOpen: () => void }) {
  const count = counted(room);
  const said = room.last
    ? `${room.last.author_id === uid ? "You: " : room.kind === "direct" && room.people.length < 3 ? "" : `${room.last.author?.split(" ")[0] ?? t("Someone")}: `}${room.last.text || t("Files")}`
    : room.description;
  return (
    <li>
      <button type="button" className={cx("md-room", (count > 0 || room.unread > 0) && "md-room-unread", room.muted && "md-room-muted")} aria-current={current || undefined} onClick={onOpen}>
        <RoomFace room={room} uid={uid} />
        <span className="md-room-text">
          <span className="md-room-name">
            <strong>{room.name}</strong>
            <time>{shortDate(room.last?.date ?? null)}</time>
          </span>
          <span className="md-room-last" dir="auto">{room.call ? t("Call in progress") : said}</span>
        </span>
        {room.call ? <PhoneIcon size={16} className="md-room-call" /> : null}
        {count ? <CountBadge count={count} label={t("{count} unread", { count: count > 99 ? t("more than 99") : count })} className={room.mentions ? "md-room-mentions" : undefined} /> : null}
      </button>
    </li>
  );
}

/** People to invite, as tags. */
export function PeopleInput({ people, onChange, label = t("People") }: { people: Person[]; onChange: (people: Person[]) => void; label?: string }) {
  return (
    <TagInput
      label={label}
      placeholder={t("Add people…")}
      tags={people.map((person) => ({ key: person.id, label: person.name }))}
      load={async (text) =>
        (await call<Person[]>("discuss.room", "find_people", { args: [text] }))
          .filter((person) => !people.some((known) => known.id === person.id))
          .map((person) => ({ key: person.id, label: person.name, avatar: { name: person.name } }))
      }
      onAdd={(option) => onChange([...people, { id: Number(option.key), name: option.label }])}
      onRemove={(key) => onChange(people.filter((person) => person.id !== key))}
    />
  );
}

export const KINDS = [
  { value: "open" as const, label: t("Open"), icon: HashIcon },
  { value: "private" as const, label: t("By invitation"), icon: LockIcon },
];

function NewRoom({ onClose, onOpen }: { onClose: () => void; onOpen: (room: number) => void }) {
  const client = useQueryClient();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [kind, setKind] = useState<"open" | "private">("open");
  const [people, setPeople] = useState<Person[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const create = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const id = await call<number>("discuss.room", "create_room", { args: [name], kwargs: { kind, description, user_ids: people.map((person) => person.id) } });
      await client.invalidateQueries({ queryKey: ROOMS });
      onClose();
      onOpen(id);
    } catch (failure) {
      setError(errorText(failure));
      setBusy(false);
    }
  };
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()} title={t("New room")}>
      <form className="md-room-form" onSubmit={create} aria-label={t("New room")}>
        <Field label={t("Name")}>
          <TextInput value={name} required autoFocus maxLength={80} onChange={(event) => setName(event.target.value)} />
        </Field>
        <Field label={t("What is it for?")}>
          <TextInput value={description} maxLength={200} onChange={(event) => setDescription(event.target.value)} />
        </Field>
        <div>
          <SegmentedControl label={t("Who may join")} value={kind} options={KINDS} onChange={setKind} />
          <p className="md-muted">{kind === "open" ? t("Everyone in the company can find and join it.") : t("Only the people invited see it.")}</p>
        </div>
        <PeopleInput people={people} onChange={setPeople} />
        {error ? (
          <div className="md-error" role="alert">
            {error}
          </div>
        ) : null}
        <div className="md-prefs-actions">
          <Button onClick={onClose}>{t("Cancel")}</Button>
          <Button type="submit" variant="primary" loading={busy} disabled={!name.trim()}>
            {t("Create")}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function BrowseRooms({ onClose, onOpen, onNew }: { onClose: () => void; onOpen: (room: number) => void; onNew: () => void }) {
  const client = useQueryClient();
  const toast = useToast();
  const [text, setText] = useState("");
  const asked = useSettled(text.trim());
  const rooms = useQuery({
    queryKey: ["discuss", "browse", asked],
    queryFn: () => call<{ id: number; name: string; description: string; members: number }[]>("discuss.room", "browse_rooms", { args: [asked] }),
    placeholderData: keepPreviousData,
    staleTime: 0,
  });
  const join = async (id: number) => {
    try {
      await call("discuss.room", "join", { ids: [id] });
      await client.invalidateQueries({ queryKey: ROOMS });
      onClose();
      onOpen(id);
    } catch (error) {
      toast.show({ message: errorText(error), tone: "danger" });
    }
  };
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()} title={t("Open rooms")}>
      <TextInput block type="search" aria-label={t("Find a room")} placeholder={t("Find a room")} value={text} onChange={(event) => setText(event.target.value)} />
      <ul className="md-browse">
        {rooms.data?.map((room) => (
          <li key={room.id}>
            <span className="md-room-text">
              <strong dir="auto">#{room.name}</strong>
              <small>
                {plural(room.members, "1 member", "{count} members")}
                {room.description ? ` · ${room.description}` : ""}
              </small>
            </span>
            <Button size="sm" aria-label={t("Join {room}", { room: room.name })} onClick={() => void join(room.id)}>
              {t("Join")}
            </Button>
          </li>
        ))}
      </ul>
      {rooms.data && !rooms.data.length ? (
        <EmptyState title={asked ? t("No open room by this name") : t("You are in every open room")} action={<Button onClick={onNew}>{t("New room")}</Button>} />
      ) : null}
    </Dialog>
  );
}
