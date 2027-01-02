// SPDX-License-Identifier: Apache-2.0
/** The bell in the top bar (PLAN P11.3, P16.9): a panel with two tabs, Inbox (mentions,
 * assignments, messages on followed records, activities due) and Activities (the user's own,
 * per model as late, today and planned, then each with Done and Tomorrow). The unread count
 * is kept live by the bus (`user:<uid>`); a new item also arrives as a banner. */

import { locale, plural, t } from "@modora/i18n";
import { bus, call, isQuiet, screenMemory, useSession } from "@modora/core";
import {
  Avatar,
  BellIcon,
  Button,
  CheckIcon,
  ChevronRightIcon,
  cx,
  iconFor,
  Popover,
  Tabs,
  useBanner,
  Skeleton,
  useToast,
} from "@modora/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useEffect, useRef, useState } from "react";
import { newScreenId, routeOf } from "./trail";

/** What can be done about an item where it is, without opening it. */
interface InboxButton {
  label: string;
  model: string;
  method: string;
  ids: number[];
  primary?: boolean;
  /** The question whose answer the method takes. */
  ask?: string;
}

interface InboxItem {
  id: number;
  kind: string;
  date: string | null;
  summary: string;
  /** Sanitized by the server. */
  body: string;
  record_name: string;
  url: string | null;
  author: string | null;
  is_read: boolean;
  buttons?: InboxButton[];
}

interface InboxData {
  unread: number;
  /** Of these, the notices of activities due. */
  unread_due: number;
  items: InboxItem[];
}

interface MyActivity {
  id: number;
  summary: string;
  date_deadline: string | null;
  state: "overdue" | "today" | "planned";
  kind: string | null;
  icon: string | null;
  res_model: string;
  model_label: string;
  res_id: number;
  record_name: string;
  url: string | null;
  /** The record's action has an activity view. */
  board: boolean;
}

const KEY = ["inbox"];
const ACTIVITIES = ["my-activities"];

function ago(date: string | null): string {
  if (!date) return "";
  const moment = new Date(`${date.replace(" ", "T")}Z`);
  const minutes = Math.round((Date.now() - moment.getTime()) / 60_000);
  if (Number.isNaN(minutes)) return date;
  if (minutes < 1) return "now";
  if (minutes < 60) return t("{minutes} min", { minutes });
  if (minutes < 24 * 60) return `${Math.round(minutes / 60)} h`;
  return moment.toLocaleDateString(locale());
}

/** The text of server-sanitized HTML, for a banner. */
function textOf(html: string): string {
  return new DOMParser().parseFromString(html, "text/html").body.textContent?.trim() ?? "";
}

function day(value: string | null): string {
  if (!value) return "";
  const date = new Date(`${value}T00:00:00`);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString(locale(), { day: "numeric", month: "short" });
}

/** What waits for the user and how to show it: the bell shows it in a popover, a phone in a
 * sheet. Nothing (`null`) without the module (`enabled`); live and announced by banners as long
 * as it is mounted. */
export function useInbox(enabled = true) {
  const session = useSession();
  const client = useQueryClient();
  const navigate = useNavigate();
  const banner = useBanner();
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<"inbox" | "activities">("inbox");
  const query = useQuery({
    queryKey: KEY,
    enabled,
    queryFn: () => call<InboxData>("mail.inbox", "load", { kwargs: { limit: 30 }, together: true }),
  });
  const waiting = query.data?.unread;
  useEffect(() => {
    if (waiting === undefined) return;
    // the count on the icon of the installed app
    const badge = navigator as { setAppBadge?: (count: number) => Promise<void> };
    badge.setAppBadge?.(waiting).catch(() => undefined);
  }, [waiting]);
  const activities = useQuery({
    queryKey: ACTIVITIES,
    enabled,
    queryFn: () => call<MyActivity[]>("mail.activity", "load_mine", { kwargs: { limit: 100 }, together: true }),
    refetchInterval: 30 * 60_000, // what was planned for tomorrow is due after midnight
  });
  useEffect(
    () =>
      bus.subscribe(`user:${session.uid}`, (message) => {
        if (message.type === "mail.inbox/changed") client.invalidateQueries({ queryKey: KEY });
        if (message.type === "mail.inbox/changed" || message.type === "mail.activity/changed") {
          client.invalidateQueries({ queryKey: ACTIVITIES });
        }
      }),
    [client, session.uid],
  );

  // what came after the first load and before the server followed the channel was told to nobody
  useEffect(() => {
    if (!enabled) return;
    return bus.whenFollowing(`user:${session.uid}`, async () => {
      const again = () => Promise.all([KEY, ACTIVITIES].map((queryKey) => client.invalidateQueries({ queryKey })));
      // a load under way may have read before: this waits for it, and the next one reads anew
      if (client.isFetching({ queryKey: KEY })) await again();
      await again();
    });
  }, [client, enabled, session.uid]);

  const go = (url: string | null) => {
    if (url?.startsWith("/web/")) navigate(routeOf(url));
  };
  /** The user's activities on the records of a model: its activity view, or its list. */
  const goModel = (list: string, board: boolean) => {
    const id = newScreenId();
    const memory = screenMemory(id);
    if (board) memory.set("activities-mine", true);
    else memory.set("drill", { conditions: [["activity_user_ids", "in", [session.uid]]], label: "My activities" });
    navigate({ to: "/web/$", params: { _splat: list.slice(5) }, search: { view: board ? "activity" : "list" }, state: () => ({ trail: [id] }) });
  };
  const openItem = async (item: InboxItem) => {
    setOpen(false);
    if (!item.is_read) await call("mail.inbox", "mark_read", { ids: [item.id] });
    client.invalidateQueries({ queryKey: KEY });
    go(item.url);
  };

  // a new unread item, after the first load, arrives as a banner (not while the panel shows it)
  const seen = useRef<Set<number> | null>(null);
  const openRef = useRef(open);
  openRef.current = open;
  const openItemRef = useRef(openItem);
  openItemRef.current = openItem;
  useEffect(() => {
    const items = query.data?.items;
    if (!items) return;
    if (seen.current === null) {
      seen.current = new Set(items.map((item) => item.id));
      return;
    }
    const known = seen.current;
    const fresh = items.filter((item) => !known.has(item.id) && !item.is_read);
    for (const item of items) known.add(item.id);
    if (openRef.current || isQuiet(session)) return;
    for (const item of fresh.slice(0, 3).reverse()) {
      banner.show({
        title: item.summary,
        // a question says itself what it is about
        body: [item.buttons?.length ? "" : item.record_name, textOf(item.body)].filter(Boolean).join(" · "),
        leading: item.author ? <Avatar name={item.author} size={36} /> : <BellIcon />,
        actions: [
          { label: t("Open"), onClick: () => openItemRef.current(item) },
          {
            label: t("Mark as read"),
            onClick: async () => {
              await call("mail.inbox", "mark_read", { ids: [item.id] });
              client.invalidateQueries({ queryKey: KEY });
            },
          },
        ],
      });
    }
  }, [query.data, banner, client, session]);

  const unread = query.data?.unread ?? 0;
  const due = (activities.data ?? []).filter((activity) => activity.state !== "planned").length;
  // an activity due counts once: its unread notice in the inbox is about the same thing
  const count = Math.max(0, unread - (query.data?.unread_due ?? 0)) + due;
  const label = [t("Inbox"), unread ? t("{unread} unread", { unread }) : "", due ? plural(due, "1 activity due", "{count} activities due") : ""].filter(Boolean).join(", ");
  if (!enabled) return null;
  const content = (
      <Tabs
        label={t("Notifications")}
        value={tab}
        onChange={setTab}
        fill
        tabs={[
          { value: "inbox", label: t("Inbox"), count: unread || undefined },
          { value: "activities", label: t("Activities"), count: due || undefined },
        ]}
      >
        {tab === "inbox" ? (
          <InboxList data={query.data} loading={query.isLoading} onOpen={openItem} />
        ) : (
          <ActivityList
            rows={activities.data}
            loading={activities.isLoading}
            onOpen={(url) => {
              setOpen(false);
              go(url);
            }}
            onOpenModel={(list, board) => {
              setOpen(false);
              goModel(list, board);
            }}
          />
        )}
      </Tabs>
  );
  return { count, label, open, setOpen, content };
}

export function Inbox() {
  const inbox = useInbox();
  if (!inbox) return null;
  const { count, label, open, setOpen, content } = inbox;
  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      align="end"
      label={t("Notifications")}
      className="md-notify-panel"
      trigger={
        <button type="button" className="md-icon-button md-inbox-button" aria-label={label}>
          <BellIcon />
          {count ? (
            <span className="md-inbox-badge" data-testid="inbox-unread">
              {count > 99 ? "99+" : count}
            </span>
          ) : null}
        </button>
      }
    >
      {content}
    </Popover>
  );
}

function InboxList({ data, loading, onOpen }: { data?: InboxData; loading: boolean; onOpen: (item: InboxItem) => void }) {
  const client = useQueryClient();
  if (!data?.items.length) return loading ? <Skeleton lines={3} className="md-notify-loading" /> : <p className="md-notify-empty">{t("Nothing new")}</p>;
  return (
    <>
      {data.unread ? (
        <div className="md-notify-head">
          <Button
            variant="link"
            size="sm"
            onClick={async () => {
              await call("mail.inbox", "mark_all_read");
              client.invalidateQueries({ queryKey: KEY });
            }}
          >
            {t("Mark all read")}
          </Button>
        </div>
      ) : null}
      <ul className="md-notify-list">
        {data.items.map((item) => (
          <li key={item.id}>
            <button
              type="button"
              className={cx("md-notify-item md-inbox-item", `md-inbox-${item.kind}`, !item.is_read && "md-unread")}
              onClick={() => onOpen(item)}
            >
              {item.author ? <Avatar name={item.author} size={32} /> : <span className="md-notify-icon"><BellIcon size={18} /></span>}
              <span className="md-notify-text">
                <span className="md-notify-summary">
                  <strong>{item.summary}</strong>
                  <time>{ago(item.date)}</time>
                </span>
                {item.record_name && !item.buttons?.length ? <span className="md-notify-record">{item.record_name}</span> : null}
                {/* sanitized by the server (modora.tools.html) */}
                {item.body ? <span className="md-notify-body" dir="auto" dangerouslySetInnerHTML={{ __html: item.body }} /> : null}
              </span>
            </button>
            {item.buttons?.length ? <InboxButtons item={item} buttons={item.buttons} /> : null}
          </li>
        ))}
      </ul>
    </>
  );
}

/** The buttons of an item; one that asks something first shows a field for the answer. */
function InboxButtons({ item, buttons }: { item: InboxItem; buttons: InboxButton[] }) {
  const client = useQueryClient();
  const toast = useToast();
  const [asking, setAsking] = useState<InboxButton | null>(null);
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const run = async (button: InboxButton, args: unknown[] = []) => {
    setBusy(true);
    try {
      await call(button.model, button.method, { ids: button.ids, args });
      setAsking(null);
    } catch (error) {
      toast.show({ message: error instanceof Error ? error.message : String(error), tone: "danger" });
    } finally {
      setBusy(false);
      // the record may be on the screen behind the panel
      client.invalidateQueries();
    }
  };
  if (asking) {
    return (
      <form
        className="md-inbox-ask"
        onSubmit={(event) => {
          event.preventDefault();
          if (answer.trim()) run(asking, [answer]);
        }}
      >
        <input
          className="md-input"
          autoFocus
          aria-label={asking.ask}
          placeholder={asking.ask}
          value={answer}
          onChange={(event) => setAnswer(event.target.value)}
        />
        <Button size="sm" type="submit" disabled={busy || !answer.trim()}>
          {asking.label}
        </Button>
        <Button size="sm" variant="quiet" onClick={() => setAsking(null)}>
          {t("Cancel")}
        </Button>
      </form>
    );
  }
  return (
    <span className="md-notify-actions">
      {buttons.map((button) => (
        <Button
          key={button.method}
          size="sm"
          variant={button.primary ? "primary" : "quiet"}
          disabled={busy}
          aria-label={`${button.label}: ${item.summary}`}
          onClick={() => (button.ask ? setAsking(button) : run(button))}
        >
          {button.label}
        </Button>
      ))}
    </span>
  );
}

const STATES = [
  { value: "overdue", label: t("Late") },
  { value: "today", label: t("Today") },
  { value: "planned", label: t("Planned") },
] as const;

function ActivityList({ rows, loading, onOpen, onOpenModel }: { rows?: MyActivity[]; loading: boolean; onOpen: (url: string | null) => void; onOpenModel: (list: string, board: boolean) => void }) {
  const client = useQueryClient();
  const toast = useToast();
  if (!rows?.length) return loading ? <Skeleton lines={3} className="md-notify-loading" /> : <p className="md-notify-empty">{t("No activities")}</p>;
  // per model: how many are late, today and planned; a row opens the model's list
  const models = new Map<string, { label: string; list: string | null; board: boolean; counts: Record<string, number> }>();
  for (const row of rows) {
    const entry = models.get(row.res_model) ?? {
      label: row.model_label,
      list: row.url ? row.url.replace(/\/\d+$/, "") : null,
      board: row.board,
      counts: { overdue: 0, today: 0, planned: 0 },
    };
    entry.counts[row.state] += 1;
    models.set(row.res_model, entry);
  }
  const refresh = () => {
    client.invalidateQueries({ queryKey: ACTIVITIES });
    client.invalidateQueries({ queryKey: KEY });
  };
  const done = async (activity: MyActivity) => {
    await call("mail.activity", "action_done", { ids: [activity.id] });
    refresh();
    toast.show({ message: `Done: ${activity.summary}`, tone: "success" });
  };
  const tomorrow = async (activity: MyActivity) => {
    await call("mail.activity", "action_tomorrow", { ids: [activity.id] });
    refresh();
    toast.show({
      message: `Moved to tomorrow: ${activity.summary}`,
      action: {
        label: "Undo",
        onClick: async () => {
          await call("mail.activity", "write", { ids: [activity.id], args: [{ date_deadline: activity.date_deadline }] });
          refresh();
        },
      },
    });
  };
  const open = rows.filter((row) => row.state !== "planned");
  return (
    <>
      <ul className="md-notify-models" aria-label={t("Activities by model")}>
        {[...models.entries()].map(([model, entry]) => (
          <li key={model}>
            <button type="button" className="md-notify-model" disabled={!entry.list} onClick={() => entry.list && onOpenModel(entry.list, entry.board)}>
              <strong>{entry.label}</strong>
              <span className="md-notify-counts">
                {STATES.map((state) =>
                  entry.counts[state.value] ? (
                    <span key={state.value} className={`md-notify-count md-notify-${state.value}`}>
                      {entry.counts[state.value]} {state.label.toLowerCase()}
                    </span>
                  ) : null,
                )}
              </span>
              <ChevronRightIcon size={18} />
            </button>
          </li>
        ))}
      </ul>
      {open.length ? (
        <>
          <h3 className="md-notify-section">{t("Due")}</h3>
          <ul className="md-notify-list">
            {open.map((activity) => {
              const Icon = iconFor(activity.icon, "clock");
              return (
                <li key={activity.id} className={cx("md-notify-activity", `md-notify-activity-${activity.state}`)}>
                  <button type="button" className="md-notify-item" onClick={() => onOpen(activity.url)}>
                    <span className="md-notify-icon">
                      <Icon size={18} />
                    </span>
                    <span className="md-notify-text">
                      <span className="md-notify-summary">
                        <strong>{activity.summary}</strong>
                        <time>{activity.state === "today" ? t("Today") : day(activity.date_deadline)}</time>
                      </span>
                      <span className="md-notify-record">{activity.record_name || activity.model_label}</span>
                    </span>
                  </button>
                  <span className="md-notify-actions">
                    <Button size="sm" icon={CheckIcon} onClick={() => done(activity)} aria-label={`Done: ${activity.summary}`}>
                      {t("Done")}
                    </Button>
                    <Button size="sm" variant="quiet" onClick={() => tomorrow(activity)} aria-label={`Tomorrow: ${activity.summary}`}>
                      {t("Tomorrow")}
                    </Button>
                  </span>
                </li>
              );
            })}
          </ul>
        </>
      ) : null}
    </>
  );
}
