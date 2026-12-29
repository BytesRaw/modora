// SPDX-License-Identifier: Apache-2.0
/** The search view interpreter: a search box with facets, filters and group-bys. */

import { rich, t } from "@modora/i18n";
import { type ArchNode, call, type Fields, useKept } from "@modora/core";
import { evalAttr, evalFlag, type Scope } from "@modora/expr";
import { Button, Checkbox, CheckIcon, CloseIcon, Dialog, FilterIcon, PivotIcon, PlusIcon, SearchIcon, Select, StarIcon, TextInput, usePhone } from "@modora/ui";
import * as Popover from "@radix-ui/react-popover";
import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { andDomains, orDomains } from "./arch";
import { type CustomFilter, CustomFilterDialog, filterableFields, filterDomain, filterLabel, labelled } from "./custom-filter";
import { defaultSpec, isDate, PERIODS, specLabel } from "./groups";

export interface SearchState {
  domain: unknown[];
  groupBy: string[];
  context: Record<string, unknown>;
}

/** A saved search (`sys.saved_search`) of the action, as `get_saved` returns it. */
export interface Favorite {
  id: number;
  name: string;
  domain: unknown[] | null;
  group_by: string[] | null;
  context: Record<string, unknown> | null;
  shared: boolean;
  is_default: boolean;
}

type Facet =
  | { kind: "field"; name: string; label: string; values: string[] }
  | { kind: "filter"; group: number; names: string[]; labels: string[] }
  | { kind: "groupby"; specs: string[]; labels: string[] }
  | { kind: "custom"; filter: CustomFilter }
  | { kind: "favorite"; favorite: Favorite };

export interface SearchViewProps {
  arch: ArchNode;
  fields: Fields;
  scope: Scope;
  /** Names of the filters and group-bys active when the view opens. */
  defaults?: string[];
  onChange: (state: SearchState) => void;
  /** Saved searches: the model and action they belong to, and those the user sees (the
   * default one is applied when the view opens, instead of `defaults`). */
  favorites?: { model: string; actionId: number | null; items: Favorite[]; canShare: boolean; onSaved: () => void };
  /** The records behind a number of a pivot or graph are shown: what they are, on top of the
   * search, until the user takes it away. */
  drill?: { label: string; onRemove: () => void };
}

interface FilterItem {
  node: ArchNode;
  group: number;
}

function analyse(arch: ArchNode) {
  const fieldNodes: ArchNode[] = [];
  const filters: FilterItem[] = [];
  const groupBys: ArchNode[] = [];
  let group = 0;
  for (const node of arch.children) {
    if (node.tag === "field") fieldNodes.push(node);
    else if (node.tag === "filter") filters.push({ node, group });
    else if (node.tag === "group_by") groupBys.push(node);
    else if (node.tag === "separator") group += 1;
  }
  return { fieldNodes, filters, groupBys };
}

export function SearchView({ arch, fields, scope, defaults = [], onChange, favorites, drill }: SearchViewProps) {
  const { fieldNodes, filters, groupBys } = useMemo(() => analyse(arch), [arch]);
  const [text, setText] = useState("");
  const [active, setActive] = useState(0);
  const current = useRef<SearchState>({ domain: [], groupBy: [], context: {} });
  const [panel, setPanel] = useState(false);
  // the custom filter being written: a new one, or that of a facet
  const [editing, setEditing] = useState<{ facet: Facet | null } | null>(null);
  const [facets, setFacets] = useKept<Facet[]>("facets", () => {
    const preferred = favorites?.items.find((item) => item.is_default);
    if (preferred) return [{ kind: "favorite", favorite: preferred }];
    const initial: Facet[] = [];
    for (const { node, group } of filters) {
      if (defaults.includes(node.attrs.name)) {
        initial.push({ kind: "filter", group, names: [node.attrs.name], labels: [node.attrs.string] });
      }
    }
    for (const node of groupBys) {
      if (defaults.includes(node.attrs.name)) {
        const label = node.attrs.string ?? fields[node.attrs.field]?.string ?? node.attrs.field;
        initial.push({ kind: "groupby", specs: [node.attrs.field], labels: [label] });
      }
    }
    return initial;
  });

  const visibleFields = fieldNodes.filter((node) => fields[node.attrs.name] && !evalFlag(node.attrs.invisible, scope));

  // before the browser paints, so the records never load without the search
  useLayoutEffect(() => {
    const domains: unknown[][] = [];
    const groupBy: string[] = [];
    let context: Record<string, unknown> = {};
    for (const facet of facets) {
      if (facet.kind === "field") {
        const node = fieldNodes.find((n) => n.attrs.name === facet.name);
        const parts = facet.values.map((value) => {
          if (node?.attrs.filter_domain) {
            const domain = evalAttr(node.attrs.filter_domain, { ...scope, self: value });
            return Array.isArray(domain) ? domain : [];
          }
          return [[facet.name, node?.attrs.operator ?? "ilike", value]];
        });
        domains.push(orDomains(parts));
      } else if (facet.kind === "filter") {
        const parts: unknown[][] = [];
        for (const name of facet.names) {
          const node = filters.find((f) => f.node.attrs.name === name)?.node;
          if (!node) continue;
          const domain = evalAttr(node.attrs.domain, scope);
          if (Array.isArray(domain)) parts.push(domain);
          const ctx = evalAttr(node.attrs.context, scope);
          if (ctx && typeof ctx === "object") context = { ...context, ...(ctx as object) };
        }
        domains.push(orDomains(parts));
      } else if (facet.kind === "custom") {
        domains.push(filterDomain(facet.filter, fields));
      } else if (facet.kind === "favorite") {
        const saved = facet.favorite;
        if (Array.isArray(saved.domain) && saved.domain.length) domains.push(saved.domain);
        groupBy.push(...(saved.group_by ?? []));
        if (saved.context) context = { ...context, ...saved.context };
      } else {
        groupBy.push(...facet.specs);
      }
    }
    current.current = { domain: andDomains(...domains), groupBy, context };
    onChange(current.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [facets]);

  const addFieldValue = (node: ArchNode, value: string) => {
    const name = node.attrs.name as string;
    const label = node.attrs.string ?? fields[name]?.string ?? name;
    setFacets((current) => {
      const existing = current.find((f) => f.kind === "field" && f.name === name);
      if (existing && existing.kind === "field") {
        return current.map((f) => (f === existing ? { ...existing, values: [...existing.values, value] } : f));
      }
      return [...current, { kind: "field", name, label, values: [value] }];
    });
    setText("");
  };

  const toggleFilter = (item: FilterItem) => {
    const name = item.node.attrs.name as string;
    setFacets((current) => {
      const facet = current.find((f) => f.kind === "filter" && f.group === item.group);
      if (!facet || facet.kind !== "filter") {
        return [...current, { kind: "filter", group: item.group, names: [name], labels: [item.node.attrs.string] }];
      }
      const has = facet.names.includes(name);
      const names = has ? facet.names.filter((n) => n !== name) : [...facet.names, name];
      const labels = names.map((n) => filters.find((f) => f.node.attrs.name === n)?.node.attrs.string ?? n);
      if (!names.length) return current.filter((f) => f !== facet);
      return current.map((f) => (f === facet ? { ...facet, names, labels } : f));
    });
  };

  const groupName = (spec: string): string => groupBys.find((g) => g.attrs.field === spec)?.attrs.string ?? specLabel(fields, spec);
  /** Change the groupings (the first one is the outermost). */
  const changeGroups = (change: (specs: string[]) => string[]) =>
    setFacets((current) => {
      const facet = current.find((f) => f.kind === "groupby");
      const specs = [...new Set(change(facet?.kind === "groupby" ? facet.specs : []))];
      const next: Facet = { kind: "groupby", specs, labels: specs.map(groupName) };
      if (!facet) return specs.length ? [...current, next] : current;
      return specs.length ? current.map((f) => (f === facet ? next : f)) : current.filter((f) => f !== facet);
    });
  const toggleGroup = (spec: string) =>
    changeGroups((specs) => (specs.includes(spec) ? specs.filter((s) => s !== spec) : [...specs, spec]));

  const activeFavorite = facets.reduce<number | null>((id, f) => (f.kind === "favorite" ? f.favorite.id : id), null);
  const isActiveFilter = (name: string) => facets.some((f) => f.kind === "filter" && f.names.includes(name));
  const activeGroups = facets.flatMap((f) => (f.kind === "groupby" ? f.specs : []));
  // groupings the view does not offer itself: fields the user picked
  const ownGroups = activeGroups.filter((spec) => !groupBys.some((node) => node.attrs.field === spec));
  const groupable = useMemo(() => labelled(fields, (name, field) => field.groupable && name !== "id"), [fields]);
  const filterable = useMemo(() => filterableFields(fields).length > 0, [fields]);

  const hasPanel = Boolean(filters.length || groupBys.length || filterable || groupable.length || favorites);
  const phone = usePhone();
  const content = (
    <>
      {filters.length || filterable ? (
        <div className="md-search-column">
          <h4>
            <FilterIcon size={16} /> {t("Filters")}
          </h4>
          {filters.map((item, i) => (
            <div key={item.node.attrs.name}>
              {i > 0 && filters[i - 1].group !== item.group ? <hr /> : null}
              <Choice checked={isActiveFilter(item.node.attrs.name)} onClick={() => toggleFilter(item)}>
                {item.node.attrs.string}
              </Choice>
            </div>
          ))}
          {filterable ? (
            <>
              {filters.length ? <hr /> : null}
              <button
                type="button"
                className="md-search-choice"
                onClick={() => {
                  setPanel(false);
                  setEditing({ facet: null });
                }}
              >
                <span className="md-search-check" aria-hidden="true">
                  <PlusIcon size={16} />
                </span>
                <span className="md-search-choice-label">{t("Custom filter…")}</span>
              </button>
            </>
          ) : null}
        </div>
      ) : null}
      {groupBys.length || groupable.length ? (
        <div className="md-search-column">
          <h4>{t("Group by")}</h4>
          {groupBys.map((node) => (
            <Choice key={node.attrs.name} checked={activeGroups.includes(node.attrs.field)} onClick={() => toggleGroup(node.attrs.field)}>
              {groupName(node.attrs.field)}
            </Choice>
          ))}
          {ownGroups.map((spec) => {
            const [name, period] = spec.split(":");
            return (
              <div key={name} className="md-own-group">
                <Choice checked onClick={() => toggleGroup(spec)}>
                  {fields[name]?.string ?? name}
                </Choice>
                {isDate(fields[name]) ? (
                  <Select
                    block={false}
                    aria-label={t("Period of {string}", { string: fields[name]?.string ?? name })}
                    value={period ?? "day"}
                    options={PERIODS}
                    onChange={(next) => next && changeGroups((specs) => specs.map((s) => (s === spec ? `${name}:${next}` : s)))}
                  />
                ) : null}
              </div>
            );
          })}
          {groupable.length ? (
            <div className="md-custom-group">
              <Select
                aria-label={t("Custom group")}
                value={null}
                placeholder={t("Custom group…")}
                options={groupable.filter(({ value }) => !activeGroups.some((spec) => spec.split(":")[0] === value))}
                onChange={(name) => name && changeGroups((specs) => [...specs, defaultSpec(fields, name)])}
              />
            </div>
          ) : null}
        </div>
      ) : null}
      {favorites ? (
        <FavoritesPanel
          favorites={favorites}
          active={activeFavorite}
          onApply={(favorite) =>
            setFacets((all) =>
              all.some((f) => f.kind === "favorite" && f.favorite.id === favorite.id) ? [] : [{ kind: "favorite", favorite }],
            )
          }
          current={() => current.current}
          onSave={(favorite) => setFacets([{ kind: "favorite", favorite }])}
        />
      ) : null}
    </>
  );
  const trigger = (
    <button type="button" className="md-icon-button" aria-label={t("Filters and grouping")} title={t("Filters and grouping")}>
      <FilterIcon />
    </button>
  );
  return (
    <div className="md-search" role="search">
      <div className="md-searchbox md-glass md-capsule">
        <span className="md-searchbox-icon" aria-hidden="true">
          <SearchIcon />
        </span>
        <div className="md-facets">
          {drill ? (
            <span className="md-facet" data-kind="drill">
              <span className="md-facet-kind">
                <PivotIcon size={14} />
              </span>
              <span className="md-facet-text">{drill.label}</span>
              <button type="button" aria-label={t("Remove facet")} onClick={drill.onRemove}>
                <CloseIcon size={14} />
              </button>
            </span>
          ) : null}
          {facets.map((facet, index) => (
            <span key={index} className="md-facet" data-kind={facet.kind}>
              <span className="md-facet-kind">
                {facet.kind === "field" ? (
                  facet.label
                ) : facet.kind === "filter" || facet.kind === "custom" ? (
                  <FilterIcon size={14} />
                ) : facet.kind === "favorite" ? (
                  <StarIcon size={14} />
                ) : (
                  t("Group by")
                )}
              </span>
              {facet.kind === "custom" ? (
                <button
                  type="button"
                  className="md-facet-edit"
                  title={t("{fields} (change)", { fields: filterLabel(facet.filter, fields) })}
                  onClick={() => setEditing({ facet })}
                >
                  {filterLabel(facet.filter, fields)}
                </button>
              ) : (
                <span className="md-facet-text">
                  {facet.kind === "field"
                    ? facet.values.join(" or ")
                    : facet.kind === "favorite"
                      ? facet.favorite.name
                      : facet.labels.join(facet.kind === "filter" ? " or " : " > ")}
                </span>
              )}
              <button type="button" aria-label={t("Remove facet")} onClick={() => setFacets(facets.filter((f) => f !== facet))}>
                <CloseIcon size={14} />
              </button>
            </span>
          ))}
        </div>
        <input
          className="md-search-input"
          type="search"
          aria-label={t("Search")}
          placeholder={facets.length ? "" : t("Search…")}
          value={text}
          autoComplete="off"
          onChange={(event) => {
            setText(event.target.value);
            setActive(0);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && text && visibleFields[active]) addFieldValue(visibleFields[active], text);
            else if (event.key === "ArrowDown") setActive((i) => Math.min(i + 1, visibleFields.length - 1));
            else if (event.key === "ArrowUp") setActive((i) => Math.max(i - 1, 0));
            else if (event.key === "Escape") setText("");
            else if (event.key === "Backspace" && !text && facets.length) setFacets(facets.slice(0, -1));
            else if (event.key === "Backspace" && !text) drill?.onRemove();
          }}
        />
        {hasPanel ? (
          phone ? (
            <Dialog
              variant="bottom"
              className="md-search-sheet"
              title={t("Filters and grouping")}
              open={panel}
              onOpenChange={setPanel}
              trigger={trigger}
              actions={
                <Button variant="primary" onClick={() => setPanel(false)}>
                  {t("Show the results")}
                </Button>
              }
            >
              {content}
            </Dialog>
          ) : (
          <Popover.Root open={panel} onOpenChange={setPanel}>
            <Popover.Trigger asChild>{trigger}</Popover.Trigger>
            <Popover.Portal>
              <Popover.Content
                className="md-glass md-glass-float md-search-panel"
                align="end"
                sideOffset={10}
                collisionPadding={8}
                aria-label={t("Filters and grouping")}
                onCloseAutoFocus={(event) => {
                  // it comes a moment after closing: leave a user who is typing a search already
                  if (document.activeElement && document.activeElement !== document.body) event.preventDefault();
                }}
              >
                {content}
              </Popover.Content>
            </Popover.Portal>
          </Popover.Root>
          )
        ) : null}
      </div>
      {editing ? (
        <CustomFilterDialog
          fields={fields}
          first={visibleFields[0]?.attrs.name}
          filter={editing.facet?.kind === "custom" ? editing.facet.filter : undefined}
          onClose={() => setEditing(null)}
          onApply={(filter) => {
            const facet: Facet = { kind: "custom", filter };
            setFacets((all) => (editing.facet ? all.map((f) => (f === editing.facet ? facet : f)) : [...all, facet]));
            setEditing(null);
          }}
        />
      ) : null}
      {text ? (
        <ul className="md-search-suggestions md-glass md-glass-float" role="listbox" aria-label={t("Search in")}>
          {visibleFields.map((node, i) => (
            <li
              key={node.attrs.name}
              role="option"
              aria-selected={i === active}
              className={i === active ? "md-hot" : undefined}
              onMouseDown={(event) => {
                event.preventDefault();
                addFieldValue(node, text);
              }}
            >
              <SearchIcon size={16} />
              <span>
                {rich("Search {string} for: {text}", { string: <b>{node.attrs.string ?? fields[node.attrs.name]?.string}</b>, text })}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

/** A filter, group-by or favourite of the panel: a check mark when active. */
function Choice({ checked, onClick, children }: { checked: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" role="checkbox" aria-checked={checked} className="md-search-choice" onClick={onClick}>
      <span className="md-search-check" aria-hidden="true">
        {checked ? <CheckIcon size={16} /> : null}
      </span>
      <span className="md-search-choice-label">{children}</span>
    </button>
  );
}

/** The Favourites part of the search menu: saved searches to apply, and the current search
 * to save (personal or, for administrators, shared; optionally the default). */
function FavoritesPanel({
  favorites,
  active,
  onApply,
  current,
  onSave,
}: {
  favorites: NonNullable<SearchViewProps["favorites"]>;
  active: number | null;
  onApply: (favorite: Favorite) => void;
  current: () => SearchState;
  /** The search was saved: it is the favourite now. */
  onSave: (favorite: Favorite) => void;
}) {
  const [name, setName] = useState("");
  const [isDefault, setIsDefault] = useState(false);
  const [shared, setShared] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = async () => {
    const state = current();
    setError(null);
    try {
      const created = await call<number | number[]>("sys.saved_search", "create", {
        args: [
          {
            name: name.trim(),
            model: favorites.model,
            action_id: favorites.actionId,
            domain: state.domain,
            group_by: state.groupBy,
            context: state.context,
            is_default: isDefault,
            ...(shared ? { user_id: false } : {}),
          },
        ],
      });
      onSave({
        id: Array.isArray(created) ? created[0] : created,
        name: name.trim(),
        domain: state.domain,
        group_by: state.groupBy,
        context: state.context,
        shared,
        is_default: isDefault,
      });
      setName("");
      setIsDefault(false);
      setShared(false);
      favorites.onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };
  const remove = async (favorite: Favorite) => {
    await call("sys.saved_search", "unlink", { ids: [favorite.id] });
    favorites.onSaved();
  };
  return (
    <div className="md-search-column md-favorites">
      <h4>
        <StarIcon size={16} /> {t("Favourites")}
      </h4>
      {favorites.items.map((favorite) => (
        <div key={favorite.id} className="md-favorite">
          <Choice checked={active === favorite.id} onClick={() => onApply(favorite)}>
            {favorite.name}
            {favorite.is_default ? <span className="md-subtle"> {t("(default)")}</span> : null}
            {favorite.shared ? <span className="md-subtle"> {t("(shared)")}</span> : null}
          </Choice>
          {!favorite.shared || favorites.canShare ? (
            <button type="button" className="md-icon-button" aria-label={t("Delete {favorite}", { favorite: favorite.name })} title={t("Delete")} onClick={() => remove(favorite)}>
              <CloseIcon size={16} />
            </button>
          ) : null}
        </div>
      ))}
      <form
        className="md-favorite-save"
        onSubmit={(event) => {
          event.preventDefault();
          if (name.trim()) save();
        }}
      >
        <TextInput aria-label={t("Name of the search")} placeholder={t("Save current search as…")} value={name} onChange={(e) => setName(e.target.value)} block />
        <Checkbox label={t("Default")} checked={isDefault} onChange={setIsDefault} />
        {favorites.canShare ? <Checkbox label={t("Shared with everyone")} checked={shared} onChange={setShared} /> : null}
        <Button type="submit" disabled={!name.trim()}>
          {t("Save")}
        </Button>
        {error ? (
          <div className="md-error" role="alert">
            {error}
          </div>
        ) : null}
      </form>
    </div>
  );
}
