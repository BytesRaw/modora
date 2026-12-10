// SPDX-License-Identifier: Apache-2.0
/** The search view interpreter: a search box with facets, filters and group-bys. */

import { type ArchNode, call, type Fields } from "@modora/core";
import { evalAttr, evalFlag, type Scope } from "@modora/expr";
import * as Popover from "@radix-ui/react-popover";
import { useEffect, useMemo, useRef, useState } from "react";
import { andDomains, orDomains } from "./arch";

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

export function SearchView({ arch, fields, scope, defaults = [], onChange, favorites }: SearchViewProps) {
  const { fieldNodes, filters, groupBys } = useMemo(() => analyse(arch), [arch]);
  const [text, setText] = useState("");
  const [active, setActive] = useState(0);
  const current = useRef<SearchState>({ domain: [], groupBy: [], context: {} });
  const [facets, setFacets] = useState<Facet[]>(() => {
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

  useEffect(() => {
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

  const toggleGroupBy = (node: ArchNode) => {
    const spec = node.attrs.field as string;
    const label = node.attrs.string ?? fields[spec]?.string ?? spec;
    setFacets((current) => {
      const facet = current.find((f) => f.kind === "groupby");
      if (!facet || facet.kind !== "groupby") return [...current, { kind: "groupby", specs: [spec], labels: [label] }];
      const has = facet.specs.includes(spec);
      const specs = has ? facet.specs.filter((s) => s !== spec) : [...facet.specs, spec];
      const labels = specs.map((s) => {
        const n = groupBys.find((g) => g.attrs.field === s);
        return n?.attrs.string ?? fields[s]?.string ?? s;
      });
      if (!specs.length) return current.filter((f) => f !== facet);
      return current.map((f) => (f === facet ? { ...facet, specs, labels } : f));
    });
  };

  const activeFavorite = facets.reduce<number | null>((id, f) => (f.kind === "favorite" ? f.favorite.id : id), null);
  const isActiveFilter = (name: string) => facets.some((f) => f.kind === "filter" && f.names.includes(name));
  const isActiveGroup = (spec: string) => facets.some((f) => f.kind === "groupby" && f.specs.includes(spec));

  return (
    <div className="md-search" role="search">
      <div className="md-searchbox">
        {facets.map((facet, index) => (
          <span key={index} className="md-facet">
            <span className="md-facet-kind">
              {facet.kind === "field" ? facet.label : facet.kind === "filter" ? "Filter" : facet.kind === "favorite" ? "★" : "Group by"}
            </span>
            {facet.kind === "field"
              ? facet.values.join(" or ")
              : facet.kind === "favorite"
                ? facet.favorite.name
                : facet.labels.join(facet.kind === "filter" ? " or " : " > ")}
            <button type="button" aria-label="Remove facet" onClick={() => setFacets(facets.filter((f) => f !== facet))}>
              ×
            </button>
          </span>
        ))}
        <input
          className="md-search-input"
          aria-label="Search"
          placeholder="Search…"
          value={text}
          onChange={(event) => {
            setText(event.target.value);
            setActive(0);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && text && visibleFields[active]) addFieldValue(visibleFields[active], text);
            else if (event.key === "ArrowDown") setActive((i) => Math.min(i + 1, visibleFields.length - 1));
            else if (event.key === "ArrowUp") setActive((i) => Math.max(i - 1, 0));
            else if (event.key === "Backspace" && !text && facets.length) setFacets(facets.slice(0, -1));
          }}
        />
        {filters.length || groupBys.length || favorites ? (
          <Popover.Root>
            <Popover.Trigger className="md-button" aria-label="Filters and grouping">
              ▾
            </Popover.Trigger>
            <Popover.Portal>
              <Popover.Content className="md-popover" align="end" sideOffset={4}>
                {filters.length ? (
                  <div className="md-panel">
                    <h4>Filters</h4>
                    {filters.map((item, i) => (
                      <div key={item.node.attrs.name}>
                        {i > 0 && filters[i - 1].group !== item.group ? <hr /> : null}
                        <button
                          type="button"
                          role="menuitemcheckbox"
                          aria-checked={isActiveFilter(item.node.attrs.name)}
                          className="md-menu-item"
                          onClick={() => toggleFilter(item)}
                        >
                          {isActiveFilter(item.node.attrs.name) ? "✓ " : ""}
                          {item.node.attrs.string}
                        </button>
                      </div>
                    ))}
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
                  />
                ) : null}
                {groupBys.length ? (
                  <div className="md-panel">
                    <h4>Group by</h4>
                    {groupBys.map((node) => (
                      <button
                        key={node.attrs.name}
                        type="button"
                        role="menuitemcheckbox"
                        aria-checked={isActiveGroup(node.attrs.field)}
                        className="md-menu-item"
                        onClick={() => toggleGroupBy(node)}
                      >
                        {isActiveGroup(node.attrs.field) ? "✓ " : ""}
                        {node.attrs.string ?? fields[node.attrs.field]?.string ?? node.attrs.field}
                      </button>
                    ))}
                  </div>
                ) : null}
              </Popover.Content>
            </Popover.Portal>
          </Popover.Root>
        ) : null}
      </div>
      {text ? (
        <ul className="md-dropdown md-search-suggestions" role="listbox">
          {visibleFields.map((node, i) => (
            <li
              key={node.attrs.name}
              role="option"
              aria-selected={i === active}
              className={i === active ? "md-active" : undefined}
              onMouseDown={(event) => {
                event.preventDefault();
                addFieldValue(node, text);
              }}
            >
              Search <b>{node.attrs.string ?? fields[node.attrs.name]?.string}</b> for: {text}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

/** The Favourites part of the search menu: saved searches to apply, and the current search
 * to save (personal or, for administrators, shared; optionally the default). */
function FavoritesPanel({
  favorites,
  active,
  onApply,
  current,
}: {
  favorites: NonNullable<SearchViewProps["favorites"]>;
  active: number | null;
  onApply: (favorite: Favorite) => void;
  current: () => SearchState;
}) {
  const [name, setName] = useState("");
  const [isDefault, setIsDefault] = useState(false);
  const [shared, setShared] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const save = async () => {
    const state = current();
    setError(null);
    try {
      await call("sys.saved_search", "create", {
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
    <div className="md-panel md-favorites">
      <h4>Favourites</h4>
      {favorites.items.map((favorite) => (
        <div key={favorite.id} className="md-favorite">
          <button
            type="button"
            role="menuitemcheckbox"
            aria-checked={active === favorite.id}
            className="md-menu-item"
            onClick={() => onApply(favorite)}
          >
            {active === favorite.id ? "✓ " : ""}
            {favorite.name}
            {favorite.is_default ? <span className="md-subtle"> (default)</span> : null}
            {favorite.shared ? <span className="md-subtle"> (shared)</span> : null}
          </button>
          {!favorite.shared || favorites.canShare ? (
            <button type="button" className="md-link" aria-label={`Delete ${favorite.name}`} onClick={() => remove(favorite)}>
              ×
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
        <input className="md-input" aria-label="Name of the search" placeholder="Save current search as…" value={name} onChange={(e) => setName(e.target.value)} />
        <label className="md-check">
          <input type="checkbox" checked={isDefault} onChange={(e) => setIsDefault(e.target.checked)} /> Default
        </label>
        {favorites.canShare ? (
          <label className="md-check">
            <input type="checkbox" checked={shared} onChange={(e) => setShared(e.target.checked)} /> Shared with everyone
          </label>
        ) : null}
        <button type="submit" className="md-button" disabled={!name.trim()}>
          Save
        </button>
        {error ? <div className="md-error" role="alert">{error}</div> : null}
      </form>
    </div>
  );
}
