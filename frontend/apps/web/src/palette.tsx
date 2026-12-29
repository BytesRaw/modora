// SPDX-License-Identifier: Apache-2.0
/** `Ctrl+K` (⌘K): the palette that finds anything the user may open: menus by their name or the
 * names above them, the records opened last, actions, and records by any part of their name,
 * email, reference… (the search fields of their model). What it does not find, Ora may answer.
 * The top bar's button opens it too. */

import { t } from "@modora/i18n";
import { call, type Menu, menuPlaces, searchMenus, useSession } from "@modora/core";
import { ClockIcon, CommandPalette, MenuSearchIcon, Orb, type PaletteItem, FileIcon } from "@modora/ui";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useNavigate } from "@tanstack/react-router";
import { useEffect, useMemo, useState } from "react";
import { AppIcon } from "./avatar";
import { setState, useOra } from "./ora";
import { readRecents, useRecents } from "./recents";
import { freshTrail } from "./trail";

interface Found {
  actions: { id: number; name: string; path: string }[];
  records: { model: string; name: string; path: string; records: { id: number; name: string; detail: string | null }[] }[];
}

/** A row of the palette and what it opens: an address below `/web/`, or a question for Ora. */
interface Row extends PaletteItem {
  to?: string;
  ask?: string;
}

/** Shorter words are not in the search index. */
const MIN_WORD = 3;
const MENUS = 6;
const RECENTS = 5;

export function Palette({ menus }: { menus: Menu[] }) {
  const navigate = useNavigate();
  const session = useSession();
  const ora = useOra();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  useRecents(session);
  const places = useMemo(() => menuPlaces(menus), [menus]);
  const question = text.trim();
  const searched = useSettled(question, 150);
  const long = question.split(/\s+/).some((word) => word.length >= MIN_WORD);
  const found = useQuery({
    queryKey: ["palette", searched],
    queryFn: () => call<Found>("sys.search", "find", { args: [searched] }),
    enabled: open && long && searched !== "",
    placeholderData: keepPreviousData,
  });
  // read again each time the palette opens
  const recents = useMemo(() => (open ? readRecents(session).slice(0, RECENTS * 2) : []), [open, session]);
  const names = useQuery({
    queryKey: ["palette-recents", recents],
    queryFn: () => call<{ model: string; id: number; name: string }[]>("sys.search", "names", { args: [recents.map(({ model, id }) => ({ model, id }))] }),
    enabled: recents.length > 0,
    staleTime: 0, // renamed or deleted since the palette was last open
  });

  const rows = useMemo(() => {
    const result: Row[] = [];
    const matching = searchMenus(places, text);
    const add = (group: string, rows: Row[]) => result.push(...rows.map((row) => ({ ...row, group })));
    if (!question) {
      const named = (names.data ?? []).slice(0, RECENTS);
      add(
        "Opened last",
        named.map((row) => ({
          key: `recent-${row.model}-${row.id}`,
          label: row.name,
          icon: <ClockIcon />,
          to: `${recents.find((recent) => recent.model === row.model && recent.id === row.id)?.ref}/${row.id}`,
        })),
      );
    }
    add(
      "Menus",
      (question ? matching.slice(0, MENUS) : matching).map((place) => ({
        key: `menu-${place.id}`,
        label: place.name,
        detail: place.path.join(" › "),
        icon: <AppIcon menu={place.app} size="sm" />,
        to: place.ref,
      })),
    );
    if (question && long && found.data) {
      const inMenus = new Set(places.map((place) => place.ref));
      add(
        "Actions",
        found.data.actions.filter((action) => !inMenus.has(action.path)).map((action) => ({ key: `action-${action.id}`, label: action.name, icon: <MenuSearchIcon />, to: action.path })),
      );
      for (const group of found.data.records) {
        add(
          group.name,
          group.records.map((record) => ({
            key: `record-${group.model}-${record.id}`,
            label: record.name,
            detail: record.detail ?? undefined,
            icon: <FileIcon />,
            to: `${group.path}/${record.id}`,
          })),
        );
      }
    }
    if (ora && question.length >= MIN_WORD) add(ora, [{ key: "ora", label: `Ask ${ora}: “${question}”`, icon: <Orb size={22} />, ask: question }]);
    return result;
  }, [places, text, question, long, names.data, recents, found.data, ora]);

  const show = (next: boolean) => {
    setText("");
    setOpen(next);
  };
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      // the text editor has its own Ctrl+K (a link), and says so by preventing the default
      if (event.defaultPrevented || !(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey) return;
      if (event.key.toLowerCase() !== "k") return;
      event.preventDefault();
      setText("");
      setOpen((now) => !now);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const waiting = long && (found.isFetching || searched !== question);
  return (
    <>
      <button
        type="button"
        className="md-icon-button md-palette-button"
        aria-label={t("Search everything")}
        aria-keyshortcuts="Control+K Meta+K"
        title={t("Search everything (Ctrl+K)")}
        onClick={() => show(true)}
      >
        <MenuSearchIcon />
      </button>
      <CommandPalette
        open={open}
        onOpenChange={show}
        label={t("Search everything")}
        placeholder={t("Search menus and records…")}
        text={text}
        onTextChange={setText}
        items={rows}
        empty={waiting ? t("Searching…") : t("Nothing matches “{question}”.", { question })}
        onSelect={(item, { newTab }) => {
          const row = rows.find((one) => one.key === item.key);
          if (row?.ask) {
            show(false);
            setState({ open: true, chatId: null, ask: row.ask });
          } else if (row?.to && newTab) {
            window.open(`/web/${row.to}`, "_blank", "noopener");
          } else if (row?.to) {
            show(false);
            navigate({ to: "/web/$", params: { _splat: row.to }, state: freshTrail });
          }
        }}
      />
    </>
  );
}

/** `value` once it has not changed for `ms`: a search per pause, not per key. */
function useSettled<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), ms);
    return () => window.clearTimeout(timer);
  }, [value, ms]);
  return settled;
}
