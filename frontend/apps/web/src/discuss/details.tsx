// SPDX-License-Identifier: Apache-2.0
/** About a room: what the user wants to hear of it, who is in it, what is pinned, and for its
 * owners its name and who may join. */

import { t } from "@modora/i18n";
import { call } from "@modora/core";
import {
  Avatar, BellIcon, BellOffIcon, Button, CloseIcon, Dialog, Field, IconButton, Menu, MoreIcon, SegmentedControl, Select, Switch, TextInput, useConfirm, useToast,
} from "@modora/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";
import { KINDS, PeopleInput } from "./rooms";
import { errorText, membersKey, type Message, patchRoom, type Person, pinnedKey, ROOMS, type Room, shortDate, usePresenceOf } from "./store";

type Member = Person & { role: "owner" | "member" };

const NOTIFY = [
  { value: "all", label: t("All messages") },
  { value: "mentions", label: t("Only mentions") },
  { value: "none", label: t("Nothing") },
];

export function RoomDetails({ room, uid, onClose, onJump, onLeft }: { room: Room; uid: number; onClose: () => void; onJump: (message: number) => void; onLeft: () => void }) {
  const client = useQueryClient();
  const confirm = useConfirm();
  const toast = useToast();
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState(false);
  const [limit, setLimit] = useState(50);
  const members = useQuery({
    queryKey: [...membersKey(room.id), limit],
    queryFn: () => call<{ length: number; members: Member[] }>("discuss.room", "members", { ids: [room.id], kwargs: { limit } }),
    placeholderData: (before) => before,
  });
  const pinned = useQuery({ queryKey: pinnedKey(room.id), queryFn: () => call<Message[]>("discuss.room", "pinned_messages", { ids: [room.id] }) });
  const run = async (method: string, args: unknown[] = [], kwargs: Record<string, unknown> = {}) => {
    try {
      await call("discuss.room", method, { ids: [room.id], args, kwargs });
      return true;
    } catch (error) {
      toast.show({ message: errorText(error), tone: "danger" });
      return false;
    } finally {
      client.invalidateQueries({ queryKey: membersKey(room.id) });
    }
  };
  const choose = async (choices: Partial<Pick<Room, "notify" | "muted" | "pinned">>) => {
    const before = { notify: room.notify, muted: room.muted, pinned: room.pinned };
    patchRoom(client, room.id, () => choices);
    if (!(await run("set_choices", [], choices))) patchRoom(client, room.id, () => before);
  };
  const direct = room.kind === "direct";
  const runs = !direct && (room.role === "owner" || Boolean(members.data && !members.data.members.some((member) => member.role === "owner")));
  const leave = async () => {
    const sure = await confirm({
      title: t("Leave {room}?", { room: room.name }),
      message: room.kind === "private" ? t("You need an invitation to come back.") : t("You can join again at any time."),
      confirmLabel: t("Leave"),
      tone: "warning",
    });
    if (sure && (await run("leave"))) {
      await client.invalidateQueries({ queryKey: ROOMS });
      onLeft();
    }
  };
  const close = async () => {
    const sure = await confirm({ title: t("Close {room}?", { room: room.name }), message: t("The room leaves everybody's list and nobody can write in it any more."), confirmLabel: t("Close the room"), tone: "danger" });
    if (sure && (await run("archive_room"))) {
      await client.invalidateQueries({ queryKey: ROOMS });
      onLeft();
    }
  };
  return (
    <aside className="md-room-details" aria-label={t("About this conversation")}>
      <header>
        <h2>{t("About")}</h2>
        <IconButton icon={CloseIcon} label={t("Close details")} onClick={onClose} />
      </header>
      {room.description ? <p>{room.description}</p> : null}
      <section>
        <h3>{t("Notifications")}</h3>
        <Select aria-label={t("Notify me about")} block value={room.notify} options={NOTIFY} onChange={(value) => value && void choose({ notify: value as Room["notify"] })} />
        <Switch label={t("Mute")} checked={room.muted} onChange={(muted) => void choose({ muted })} />
        <Switch label={t("Keep at the top")} checked={room.pinned} onChange={(value) => void choose({ pinned: value })} />
        <BrowserNotifications />
      </section>
      {pinned.data?.length ? (
        <section>
          <h3>{t("Pinned")}</h3>
          <ul className="md-room-pins">
            {pinned.data.map((message) => (
              <li key={message.id}>
                <button type="button" onClick={() => onJump(message.id)}>
                  <strong>{message.author?.name ?? t("Former user")}</strong> <time>{shortDate(message.date)}</time>
                  <span>{message.text || message.files.map((file) => file.name).join(", ")}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
      <section>
        <h3>
          {t("People")} {members.data ? <span className="md-muted">{members.data.length}</span> : null}
          {direct ? null : (
            <Button size="sm" variant="link" onClick={() => setAdding(true)}>
              {t("Add")}
            </Button>
          )}
        </h3>
        <ul className="md-room-members">
          {members.data?.members.map((member) => (
            <MemberRow
              key={member.id}
              member={member}
              you={member.id === uid}
              onRole={runs ? (role) => void run("set_role", [member.id, role]) : undefined}
              onRemove={
                runs && member.id !== uid
                  ? async () => {
                      if (await confirm({ title: t("Remove {member}?", { member: member.name }), message: t("They no longer see the room."), confirmLabel: t("Remove"), tone: "danger" })) void run("remove_member", [member.id]);
                    }
                  : undefined
              }
            />
          ))}
        </ul>
        {members.data && members.data.length > members.data.members.length ? (
          <Button size="sm" variant="link" onClick={() => setLimit(limit + 100)}>
            {t("Show more")}
          </Button>
        ) : null}
      </section>
      {direct ? null : (
        <footer>
          {runs ? <Button onClick={() => setEditing(true)}>{t("Room settings")}</Button> : null}
          {runs ? (
            <Button variant="quiet" onClick={() => void close()}>
              {t("Close the room")}
            </Button>
          ) : null}
          <Button variant="quiet" onClick={() => void leave()}>
            {t("Leave")}
          </Button>
        </footer>
      )}
      {adding ? <AddPeople onClose={() => setAdding(false)} onAdd={(people) => run("add_members", [people.map((person) => person.id)])} /> : null}
      {editing ? <Settings room={room} onClose={() => setEditing(false)} /> : null}
    </aside>
  );
}

function MemberRow({ member, you, onRole, onRemove }: { member: Member; you: boolean; onRole?: (role: "owner" | "member") => void; onRemove?: () => void }) {
  const presence = usePresenceOf(member.id);
  const entries = [
    ...(onRole ? [member.role === "owner" ? { label: t("Make a member"), onSelect: () => onRole("member") } : { label: t("Make an owner"), onSelect: () => onRole("owner") }] : []),
    ...(onRemove ? [{ label: t("Remove"), danger: true, onSelect: onRemove }] : []),
  ];
  return (
    <li>
      <Avatar name={member.name} size={30} presence={presence} labelled={Boolean(presence)} />
      <span className="md-room-text">
        <strong>
          {member.name}
          {you ? " (you)" : ""}
        </strong>
        {member.role === "owner" ? <small>{t("Owner")}</small> : null}
      </span>
      {entries.length ? <Menu label={member.name} trigger={<IconButton icon={MoreIcon} label={t("Change {member}", { member: member.name })} />} entries={entries} /> : null}
    </li>
  );
}

function BrowserNotifications() {
  const [state, setState] = useState(() => (typeof Notification === "undefined" ? "denied" : Notification.permission));
  if (state === "granted") return <p className="md-muted md-room-notify"><BellIcon size={16} /> {t("This browser tells you while Modora is in the background.")}</p>;
  if (state === "denied") return <p className="md-muted md-room-notify"><BellOffIcon size={16} /> {t("This browser does not allow notifications for this site.")}</p>;
  return (
    <Button size="sm" icon={BellIcon} onClick={async () => setState(await Notification.requestPermission())}>
      {t("Notify me in this browser")}
    </Button>
  );
}

function AddPeople({ onClose, onAdd }: { onClose: () => void; onAdd: (people: Person[]) => Promise<boolean> }) {
  const [people, setPeople] = useState<Person[]>([]);
  return (
    <Dialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={t("Add people")}
      description={t("They can read everything said in the room so far.")}
      actions={
        <>
          <Button onClick={onClose}>{t("Cancel")}</Button>
          <Button variant="primary" disabled={!people.length} onClick={async () => (await onAdd(people)) && onClose()}>
            {t("Add")}
          </Button>
        </>
      }
    >
      <PeopleInput people={people} onChange={setPeople} />
    </Dialog>
  );
}

interface RoomSettings {
  name: string;
  description: string;
  kind: "open" | "private";
  company_id: number | null;
  group_ids: [number, string][];
}

function Settings({ room, onClose }: { room: Room; onClose: () => void }) {
  const query = useQuery({ queryKey: ["discuss", "settings", room.id], staleTime: 0, gcTime: 0, queryFn: () => call<RoomSettings>("discuss.room", "room_settings", { ids: [room.id] }) });
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()} title={t("Room settings")}>
      {query.data ? <SettingsForm room={room} initial={query.data} onClose={onClose} /> : null}
      {query.error ? <div className="md-error">{errorText(query.error)}</div> : null}
    </Dialog>
  );
}

function SettingsForm({ room, initial, onClose }: { room: Room; initial: RoomSettings; onClose: () => void }) {
  const [values, setValues] = useState(initial);
  const [error, setError] = useState<string | null>(null);
  const set = (change: Partial<RoomSettings>) => setValues((now) => ({ ...now, ...change }));
  const save = async (event: FormEvent) => {
    event.preventDefault();
    try {
      await call("discuss.room", "change_room", { ids: [room.id], args: [{ name: values.name, description: values.description, kind: values.kind }] });
      onClose();
    } catch (failure) {
      setError(errorText(failure));
    }
  };
  return (
    <form className="md-room-form" onSubmit={save} aria-label={t("Room settings")}>
      <Field label={t("Name")}>
        <TextInput value={values.name} required maxLength={80} onChange={(event) => set({ name: event.target.value })} />
      </Field>
      <Field label={t("What is it for?")}>
        <TextInput value={values.description} maxLength={200} onChange={(event) => set({ description: event.target.value })} />
      </Field>
      <SegmentedControl label={t("Who may join")} value={values.kind} options={KINDS} onChange={(kind) => set({ kind })} />
      {values.kind === "open" && values.group_ids.length ? <p className="md-muted">{t("Only for {groups}.", { groups: values.group_ids.map(([, name]) => name).join(", ") })}</p> : null}
      {error ? (
        <div className="md-error" role="alert">
          {error}
        </div>
      ) : null}
      <div className="md-prefs-actions">
        <Button onClick={onClose}>{t("Cancel")}</Button>
        <Button type="submit" variant="primary" disabled={!values.name.trim()}>
          {t("Save")}
        </Button>
      </div>
    </form>
  );
}
