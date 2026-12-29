// SPDX-License-Identifier: Apache-2.0
/** Ora's panel (PLAN P12.6, P16.11), loaded when Ora first opens; its state lives in `./ora`. */

import { rich, t } from "@modora/i18n";
import { bus, call, RpcError, recordsChanged, useSession, useUnsaved } from "@modora/core";
import { ArrowUpIcon, Button, CheckIcon, CloseIcon, cx, EyeIcon, HistoryIcon, IconButton, Orb, PlusIcon, SparkIcon } from "@modora/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { type ChatData, chatKey, PANEL_KEY, type PanelInfo, type Proposed, setBusy, setState, state, useScreen } from "./ora";

export default function Panel({ info, chatId, ask }: { info: PanelInfo; chatId: number | null; ask?: string }) {
  const session = useSession();
  const client = useQueryClient();
  const navigate = useNavigate();
  const seen = useScreen();
  const [history, setHistory] = useState(false);
  const [text, setText] = useState("");
  useUnsaved(text.trim() !== "");
  const [streamed, setStreamed] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const runRef = useRef<number | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const chat = useQuery({
    queryKey: chatKey(chatId),
    enabled: chatId !== null,
    staleTime: 0, // read again each time the panel opens: it may have gone on, or be deleted, elsewhere
    queryFn: () => call<ChatData | null>("ai.chat", "load_chat", { ids: [chatId as number] }),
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

  // deleted meanwhile (from the list of chats, another tab or device): a new chat
  const gone = chatId !== null && chat.data === null;
  useEffect(() => {
    if (gone) setState({ chatId: null });
  }, [gone]);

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

  const send = async (asked = text) => {
    const question = asked.trim();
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

  // a question from the palette is asked at once, in the new chat it opened
  useEffect(() => {
    if (!ask || chatId !== null) return;
    setState({ ask: undefined });
    void send(ask);
    // `send` changes with every render, the question once
  }, [ask, chatId]);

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
    ? [seen.action, seen.id ? seen.label || `#${seen.id}` : seen.ids?.length ? t("{count} selected", { count: seen.ids.length }) : null]
        .filter(Boolean)
        .join(" · ")
    : null;

  // the panel grows out of the orb when it opens (not when it stays open across screens)
  const [pop] = useState(() => !state.shown);
  useEffect(() => {
    state.shown = true;
  }, []);
  useEffect(() => {
    setBusy(running);
    return () => setBusy(false);
  }, [running]);

  return (
    <aside className={cx("md-ora md-glass", pop && "md-ora-pop", running && "md-ora-busy")} aria-label={info.name} aria-busy={running}>
      <header className="md-ora-head">
        <Orb size={28} busy={running} />
        <strong className="md-ora-title">{history ? t("Chats") : (chat.data?.name ?? info.name)}</strong>
        <IconButton
          icon={HistoryIcon}
          label={t("Chat history")}
          pressed={history}
          onClick={() => {
            setHistory(!history);
            client.invalidateQueries({ queryKey: PANEL_KEY });
          }}
        />
        <IconButton
          icon={PlusIcon}
          label={t("New chat")}
          onClick={() => {
            setHistory(false);
            setStreamed("");
            setError(null);
            runRef.current = null;
            setState({ chatId: null });
          }}
        />
        <IconButton icon={CloseIcon} label={t("Close {info}", { info: info.name })} onClick={() => setState({ open: false })} />
      </header>
      {history ? (
        <nav className="md-ora-history" aria-label={t("Chats")}>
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
                <small>{item.last_date?.slice(0, 16) ?? ""}</small>
              </button>
            ))
          ) : (
            <p className="md-ora-empty">{t("No chats yet.")}</p>
          )}
        </nav>
      ) : (
        <div className="md-ora-messages" role="log" aria-live="polite" aria-label={t("Conversation")}>
          {!messages.length && !running ? (
            <div className="md-ora-hello">
              <Orb size={88} />
              <h2>{t("What can I do for you?")}</h2>
              <p>{t("Ask about what you see, or to find, explain or change records. Nothing changes until you approve it.")}</p>
            </div>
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
              <RichText text={streamed} onOpen={open} caret />
            </div>
          ) : running ? (
            <p className="md-ora-thinking" role="status">
              <Orb size={18} busy /> {info.name} {t("is thinking…")}
            </p>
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
        <div className="md-ora-say">
          {sees ? (
            <div className="md-ora-sees" title={t("{info} sees what you have open", { info: info.name })}>
              <EyeIcon size={16} />
              <span>{rich("Sees: {sees}", { sees })}</span>
            </div>
          ) : null}
          <div className="md-ora-say-row">
            <textarea
              ref={inputRef}
              className="md-ora-input"
              aria-label={t("Message {info}", { info: info.name })}
              placeholder={t("Ask {info}…", { info: info.name })}
              rows={1}
              value={text}
              onChange={(event) => setText(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey) {
                  event.preventDefault();
                  send();
                } else if (event.key === "Escape") setState({ open: false });
              }}
            />
            <IconButton icon={ArrowUpIcon} label={t("Send")} type="submit" tone="primary" disabled={running || !text.trim()} />
          </div>
        </div>
      </form>
    </aside>
  );
}

const STATES: Record<Proposed["state"], string> = {
  pending: t("Waiting for you"),
  approved: t("Approved"),
  declined: t("Declined"),
  done: t("Done"),
  failed: t("Failed"),
};

function ActionCard({ action, onDecide }: { action: Proposed; onDecide: (action: Proposed, method: "approve" | "decline") => void }) {
  return (
    <section className="md-ora-card" aria-label={t("Proposed change")} data-state={action.state}>
      <header className="md-ora-card-head">
        <SparkIcon size={18} />
        <strong>{t("Proposed change")}</strong>
        <span className="md-ora-state">{STATES[action.state]}</span>
      </header>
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
          <Button variant="primary" icon={CheckIcon} onClick={() => onDecide(action, "approve")}>
            {t("Approve")}
          </Button>
          <Button onClick={() => onDecide(action, "decline")}>{t("Decline")}</Button>
        </div>
      ) : null}
    </section>
  );
}

// ------------------------------------------------------------------ answers
const LINK = /\[([^\]\n]+)\]\((\/web\/[^)\s]+)\)|(\/web\/[\w\-./]+)|\*\*([^*\n]+)\*\*/g;

/** Plain text with paragraphs, **bold** and links to records (`[name](/web/…)`). */
export function RichText({ text, onOpen, caret = false }: { text: string; onOpen: (url: string) => void; caret?: boolean }) {
  const paragraphs = text.split(/\n{2,}/);
  return (
    <div className="md-ora-text">
      {paragraphs.map((paragraph, i) => (
        <p key={i}>
          {inline(paragraph, onOpen)}
          {caret && i === paragraphs.length - 1 ? <span className="md-ora-caret" aria-hidden="true" /> : null}
        </p>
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
