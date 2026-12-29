// SPDX-License-Identifier: Apache-2.0
/** Records shown in messages: what the reader may see of them, asked for together. */

import { t } from "@modora/i18n";
import { call } from "@modora/core";
import { LinkIcon, LockIcon } from "@modora/ui";
import { useQuery } from "@tanstack/react-query";
import type { RecordRef } from "./store";

export interface Card extends RecordRef {
  name: string;
  label: string;
  url: string | null;
}

const MOST = 50;
let waiting = new Map<string, { ref: RecordRef; done: ((card: Card | null) => void)[]; failed: ((error: unknown) => void)[] }>();

function ask() {
  const batch = [...waiting.values()];
  waiting = new Map();
  for (let i = 0; i < batch.length; i += MOST) {
    const part = batch.slice(i, i + MOST);
    call<Card[]>("discuss.message", "cards", { args: [part.map(({ ref }) => ref)] }).then(
      (cards) => {
        for (const { ref, done } of part) {
          const card = cards.find((found) => found.model === ref.model && found.id === ref.id) ?? null;
          for (const tell of done) tell(card);
        }
      },
      (error) => {
        for (const { failed } of part) for (const tell of failed) tell(error);
      },
    );
  }
}

function loadCard(ref: RecordRef): Promise<Card | null> {
  return new Promise((done, failed) => {
    if (!waiting.size) setTimeout(ask, 10);
    const key = `${ref.model}:${ref.id}`;
    const entry = waiting.get(key) ?? { ref, done: [], failed: [] };
    entry.done.push(done);
    entry.failed.push(failed);
    waiting.set(key, entry);
  });
}

export function RecordCard({ of, onGo }: { of: RecordRef; onGo: (url: string) => void }) {
  const query = useQuery({ queryKey: ["discuss", "card", of.model, of.id], queryFn: () => loadCard(of), staleTime: 60_000 });
  if (query.isPending) return <span className="md-talk-card md-talk-card-off">…</span>;
  const card = query.data;
  if (!card) {
    return (
      <span className="md-talk-card md-talk-card-off">
        <LockIcon size={16} /> {t("A record you cannot open")}
      </span>
    );
  }
  const inside = (
    <>
      <LinkIcon size={16} />
      <span className="md-talk-card-text">
        <strong>{card.name}</strong>
        <small>{card.label}</small>
      </span>
    </>
  );
  if (!card.url) return <span className="md-talk-card">{inside}</span>;
  const url = card.url;
  return (
    <a
      className="md-talk-card"
      href={url}
      onClick={(event) => {
        if (event.ctrlKey || event.metaKey || event.shiftKey) return;
        event.preventDefault();
        event.stopPropagation();
        onGo(url);
      }}
    >
      {inside}
    </a>
  );
}
