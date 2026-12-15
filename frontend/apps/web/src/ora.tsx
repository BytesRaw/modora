// SPDX-License-Identifier: Apache-2.0
/**
 * Ora, the assistant, in a side panel on every screen (PLAN P12.6).
 *
 * The top-bar button (or Ctrl/⌘+J) opens it. A question goes with what the user has on screen
 * (`screen`: the action, the open record or the selected rows). The answer streams over the
 * bus (`ai.chat/delta`, `message`, `action`, `done`, `open` on `user:<uid>`); changes Ora
 * proposes show as cards to approve or decline, and once applied the views showing those
 * models reload.
 */

import { bus, call, RpcError, recordsChanged, type Screen, screen, useSession } from "@modora/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { type ReactNode, useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { CloseIcon, HistoryIcon, PlusIcon, SparkleIcon } from "./icons";

interface PanelInfo {
  name: string;
  available: boolean;
  chats: { id: number; name: string; last_date: string | null }[];
}

interface Proposed {
  id: number;
  summary: string;
  state: "pending" | "approved" | "declined" | "done" | "failed";
  tool: string;
  /** Pictures the change sets, shown instead of their bytes. */
  images?: { label: string; src: string }[];
}

interface ChatMessage {
  id: number;
  role: "user" | "assistant";
  content: string;
  actions: Proposed[];
}

interface ChatData {
  id: number;
  name: string;
  messages: ChatMessage[];
  state: "running" | "waiting" | "done" | "error" | "limit" | "cancelled" | null;
  error: string | null;
}

// ------------------------------------------------------------------ panel state
/** Open or not, and the chat shown: kept across screens (each route renders its own shell). */
interface PanelState {
  open: boolean;
  chatId: number | null;
}

const OPEN_KEY = "modora.ora.open";
let state: PanelState = { open: readOpen(), chatId: null };
const listeners = new Set<() => void>();

function readOpen(): boolean {
  try {
    return window.sessionStorage.getItem(OPEN_KEY) === "1";
  } catch {
    return false;
  }
}

function setState(next: Partial<PanelState>) {
  state = { ...state, ...next };
  try {
    window.sessionStorage.setItem(OPEN_KEY, state.open ? "1" : "0");
  } catch {
    // private browsing: the panel just does not stay open across reloads
  }
  for (const listener of listeners) listener();
}

function usePanel(): PanelState {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => state,
  );
}

function useScreen(): Screen {
  return useSyncExternalStore(screen.subscribe, screen.get);
}

const PANEL_KEY = ["ora", "panel"];
const chatKey = (id: number | null) => ["ora", "chat", id];

function usePanelInfo(enabled: boolean) {
  return useQuery({
    queryKey: PANEL_KEY,
    enabled,
    staleTime: 60_000,
    queryFn: () => call<PanelInfo>("ai.chat", "panel"),
  });
}

// ------------------------------------------------------------------ top-bar button
/** The top-bar button (and the Ctrl/⌘+J shortcut) that opens the panel. */
export function OraButton() {
  const session = useSession();
  const installed = session.modules.includes("ai");
  const info = usePanelInfo(installed);
  const panel = usePanel();
  const available = installed && Boolean(info.data?.available);
  useEffect(() => {
    if (!available) return;
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === "j") {
        event.preventDefault();
        setState({ open: !state.open });
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [available]);
  if (!available) return null;
  const name = info.data?.name ?? "Ora";
  return (
    <button
      type="button"
      className="md-icon-button md-ora-button"
      aria-label={`Ask ${name}`}
      aria-pressed={panel.open}
      title={`Ask ${name} (Ctrl+J)`}
      onClick={() => setState({ open: !panel.open })}
    >
      <SparkleIcon />
    </button>
  );
}

// ------------------------------------------------------------------ the panel
/** Whether the panel is open: the shell makes room for it on wide screens. */
export function useOraOpen(): boolean {
  const session = useSession();
  const panel = usePanel();
  const installed = session.modules.includes("ai");
  const info = usePanelInfo(installed);
  return installed && panel.open && Boolean(info.data?.available);
}

/** The side panel; renders nothing while closed. */
export function OraPanel() {
  const session = useSession();
  const panel = usePanel();
  const installed = session.modules.includes("ai");
  const info = usePanelInfo(installed);
  if (!installed || !panel.open || !info.data?.available) return null;
  return <Panel info={info.data} chatId={panel.chatId} />;
}

function Panel({ info, chatId }: { info: PanelInfo; chatId: number | null }) {
  const session = useSession();
  const client = useQueryClient();
  const navigate = useNavigate();
  const seen = useScreen();
  const [history, setHistory] = useState(false);
  const [text, setText] = useState("");
  const [streamed, setStreamed] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const runRef = useRef<number | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const chat = useQuery({
    queryKey: chatKey(chatId),
    enabled: chatId !== null,
    queryFn: () => call<ChatData>("ai.chat", "load_chat", { ids: [chatId as number] }),
  });
  const reload = useCallback(() => {
    client.invalidateQueries({ queryKey: chatKey(chatId) });
  }, [client, chatId]);

  useEffect(
    () => bus.subscribe(`user:${session.uid}`, (message) => {
      if (!message.type.startsWith("ai.chat/")) return;
      const payload = (message.payload ?? {}) as {
        run_id?: number;
        chat_id?: number;
        text?: string;
        url?: string;
        changed?: string[];
      };
      const kind = message.type.slice("ai.chat/".length);
      const ours = payload.run_id === runRef.current || (payload.chat_id && payload.chat_id === chatId);
      if (kind === "done") {
        recordsChanged(payload.changed ?? []);
        client.invalidateQueries({ queryKey: PANEL_KEY });
      }
      if (!ours) return;
      if (kind === "delta") setStreamed((current) => current + (payload.text ?? ""));
      else if (kind === "open" && payload.url?.startsWith("/web/")) {
        navigate({ to: "/web/$", params: { _splat: payload.url.slice(5) } });
      } else {
        if (kind === "message" || kind === "done") setStreamed("");
        reload();
      }
    }),
    [session.uid, chatId, client, navigate, reload],
  );

  const messages = chat.data?.messages ?? [];
  const running = sending || chat.data?.state === "running";
  // keep the latest answer in view

  // (a block: scrolling returns a promise in recent browsers, and effects return cleanups only)
  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [messages.length, streamed, running]);
  useEffect(() => {
    inputRef.current?.focus();
  }, [chatId]);

  const send = async () => {
    const question = text.trim();
    if (!question || running) return;
    setError(null);
    setSending(true);
    try {
      let id = chatId;
      if (id === null) {
        [id] = await call<number[]>("ai.chat", "create", { args: [[{}]] });
        setState({ chatId: id });
      }
      const context = { action: seen.action, model: seen.model, id: seen.id ?? undefined, ids: seen.ids };
      setText("");
      setStreamed("");
      const result = await call<{ run_id: number }>("ai.chat", "send", {
        ids: [id as number],
        args: [question],
        kwargs: { context: seen.model ? context : null },
      });
      runRef.current = result.run_id;
      client.invalidateQueries({ queryKey: chatKey(id) });
      client.invalidateQueries({ queryKey: PANEL_KEY });
    } catch (err) {
      setText(question);
      setError(err instanceof RpcError || err instanceof Error ? err.message : String(err));
    } finally {
      setSending(false);
    }
  };

  const decide = async (action: Proposed, method: "approve" | "decline") => {
    setError(null);
    try {
      await call("ai.action", method, { ids: [action.id] });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
    reload();
  };

  const open = (url: string) => navigate({ to: "/web/$", params: { _splat: url.slice(5) } });
  const sees = seen.model
    ? [seen.action, seen.id ? seen.label || `#${seen.id}` : seen.ids?.length ? `${seen.ids.length} selected` : null]
        .filter(Boolean)
        .join(" · ")
    : null;

  return (
    <aside className="md-ora md-glass" aria-label={info.name}>
      <header className="md-ora-head">
        <SparkleIcon />
        <strong className="md-ora-title">{history ? "Chats" : (chat.data?.name ?? info.name)}</strong>
        <button
          type="button"
          className="md-icon-button"
          aria-label="Chat history"
          aria-pressed={history}
          onClick={() => {
            setHistory(!history);
            client.invalidateQueries({ queryKey: PANEL_KEY });
          }}
        >
          <HistoryIcon />
        </button>
        <button
          type="button"
          className="md-icon-button"
          aria-label="New chat"
          onClick={() => {
            setHistory(false);
            setStreamed("");
            setError(null);
            runRef.current = null;
            setState({ chatId: null });
          }}
        >
          <PlusIcon />
        </button>
        <button type="button" className="md-icon-button" aria-label={`Close ${info.name}`} onClick={() => setState({ open: false })}>
          <CloseIcon />
        </button>
      </header>
      {history ? (
        <nav className="md-ora-history" aria-label="Chats">
          {info.chats.length ? (
            info.chats.map((item) => (
              <button
                key={item.id}
                type="button"
                className="md-ora-chat"
                aria-current={item.id === chatId ? "true" : undefined}
                onClick={() => {
                  setHistory(false);
                  setStreamed("");
                  runRef.current = null;
                  setState({ chatId: item.id });
                }}
              >
                <span>{item.name}</span>
                <small className="md-muted">{item.last_date?.slice(0, 16) ?? ""}</small>
              </button>
            ))
          ) : (
            <p className="md-muted md-ora-empty">No chats yet.</p>
          )}
        </nav>
      ) : (
        <div className="md-ora-messages" role="log" aria-live="polite" aria-label="Conversation">
          {!messages.length && !running ? (
            <p className="md-muted md-ora-empty">
              Ask {info.name} about what you see, or to find, explain or change records. Changes wait for your approval.
            </p>
          ) : null}
          {messages.map((message) => (
            <div key={message.id} className={`md-ora-message md-ora-${message.role}`}>
              {message.content ? <RichText text={message.content} onOpen={open} /> : null}
              {message.actions.map((action) => (
                <ActionCard key={action.id} action={action} onDecide={decide} />
              ))}
            </div>
          ))}
          {streamed ? (
            <div className="md-ora-message md-ora-assistant" data-streaming="true">
              <RichText text={streamed} onOpen={open} />
            </div>
          ) : running ? (
            <div className="md-ora-thinking md-muted" role="status">
              {info.name} is thinking…
            </div>
          ) : null}
          {chat.data?.state === "error" && chat.data.error ? (
            <div className="md-error" role="alert">
              {chat.data.error}
            </div>
          ) : null}
          <div ref={endRef} />
        </div>
      )}
      <form
        className="md-ora-compose"
        onSubmit={(event) => {
          event.preventDefault();
          send();
        }}
      >
        {error ? (
          <div className="md-error" role="alert">
            {error}
          </div>
        ) : null}
        {sees ? (
          <div className="md-ora-sees" title={`${info.name} sees what you have open`}>
            Sees: {sees}
          </div>
        ) : null}
        <textarea
          ref={inputRef}
          className="md-input md-ora-input"
          aria-label={`Message ${info.name}`}
          placeholder={`Ask ${info.name}…`}
          rows={2}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              send();
            } else if (event.key === "Escape") setState({ open: false });
          }}
        />
        <button type="submit" className="md-button md-primary" disabled={running || !text.trim()}>
          Send
        </button>
      </form>
    </aside>
  );
}

const STATES: Record<Proposed["state"], string> = {
  pending: "Waiting for you",
  approved: "Approved",
  declined: "Declined",
  done: "Done",
  failed: "Failed",
};

function ActionCard({ action, onDecide }: { action: Proposed; onDecide: (action: Proposed, method: "approve" | "decline") => void }) {
  return (
    <section className="md-ora-card" aria-label="Proposed change" data-state={action.state}>
      <pre className="md-ora-summary">{action.summary}</pre>
      {action.images?.length ? (
        <div className="md-ora-images">
          {action.images.map((image, i) => (
            <figure key={i}>
              <img src={image.src} alt={image.label} />
              <figcaption>{image.label}</figcaption>
            </figure>
          ))}
        </div>
      ) : null}
      {action.state === "pending" ? (
        <div className="md-ora-card-buttons">
          <button type="button" className="md-button md-primary" onClick={() => onDecide(action, "approve")}>
            Approve
          </button>
          <button type="button" className="md-button" onClick={() => onDecide(action, "decline")}>
            Decline
          </button>
        </div>
      ) : (
        <span className="md-ora-state">{STATES[action.state]}</span>
      )}
    </section>
  );
}

// ------------------------------------------------------------------ answers
const LINK = /\[([^\]\n]+)\]\((\/web\/[^)\s]+)\)|(\/web\/[\w\-./]+)|\*\*([^*\n]+)\*\*/g;

/** Plain text with paragraphs, **bold** and links to records (`[name](/web/…)`). */
export function RichText({ text, onOpen }: { text: string; onOpen: (url: string) => void }) {
  return (
    <div className="md-ora-text">
      {text.split(/\n{2,}/).map((paragraph, i) => (

        <p key={i}>{inline(paragraph, onOpen)}</p>
      ))}
    </div>
  );
}

function inline(text: string, onOpen: (url: string) => void): ReactNode[] {
  const nodes: ReactNode[] = [];
  let last = 0;
  for (const match of text.matchAll(LINK)) {
    const start = match.index ?? 0;
    if (start > last) nodes.push(...lines(text.slice(last, start), nodes.length));
    const [, label, url, bare, bold] = match;
    if (bold) nodes.push(<strong key={nodes.length}>{bold}</strong>);
    else {
      const href = url ?? bare;
      nodes.push(
        <a
          key={nodes.length}
          href={href}
          onClick={(event) => {
            event.preventDefault();
            onOpen(href);
          }}
        >
          {label ?? href}
        </a>,
      );
    }
    last = start + match[0].length;
  }
  if (last < text.length) nodes.push(...lines(text.slice(last), nodes.length));
  return nodes;
}

function lines(text: string, offset: number): ReactNode[] {
  return text.split("\n").flatMap((line, i) => (i ? [<br key={`${offset}-${i}`} />, line] : [line]));
}
