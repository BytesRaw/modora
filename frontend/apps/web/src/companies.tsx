// SPDX-License-Identifier: Apache-2.0
/** The company switcher in the top bar (ARCHITECTURE §10): the current company, which new records
 * belong to, and the companies whose records are shown. Quick choices show the company, its group
 * or all of them; any other choice is ticked and applied at once. The choice is kept with the
 * session; the page reloads so every view reads again under the new companies. */

import { bus, type Company, switchCompanies, useRefreshSession, useSession } from "@modora/core";
import { plural, t } from "@modora/i18n";
import { Avatar, Button, BuildingIcon, CheckCircleIcon, Checkbox, cx, EyeIcon, Popover, TextInput } from "@modora/ui";
import { type CSSProperties, useEffect, useState } from "react";
import { companyRows, companyScopes, sameCompanies, withCurrent } from "./company-tree";

/** From this many companies on the list has a search. */
const SEARCH_FROM = 9;

/** An administrator gave or took a company: the switcher of every open page knows. */
export function CompaniesLive() {
  const { uid } = useSession();
  const refresh = useRefreshSession();
  useEffect(
    () => bus.subscribe(`user:${uid}`, (message) => {
      if (message.type === "session/companies") void refresh();
    }),
    [uid, refresh],
  );
  return null;
}

/** The logo of a company, else its initials: a branch in a lighter shade of its company's colour. */
function CompanyMark({ company, root, branch, size }: { company: Company; root: Company; branch: boolean; size: number }) {
  return (
    <Avatar
      name={company.name}
      hueOfName={root.name}
      src={company.logo ? `/web/content/org.company/${company.id}/logo` : null}
      size={size}
      className={cx("md-company-mark", branch && !company.logo && "md-company-mark-branch")}
    />
  );
}

export function CompanySwitcher() {
  const session = useSession();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  // the companies ticked so far; null: one click chooses
  const [ticked, setTicked] = useState<number[] | null>(null);
  const [search, setSearch] = useState("");
  const companies = session.allowed_companies;
  if (companies.length < 2) return null;

  const rows = companyRows(companies);
  const chosen = session.company_ids?.length ? session.company_ids : session.company_id ? [session.company_id] : [];
  const current = rows.find(({ company }) => company.id === chosen[0]);
  const scopes = current ? companyScopes(rows, current.company.id) : [];
  const names = {
    one: t("This one"),
    group: current?.depth ? t("Whole group") : t("With branches"),
    all: t("All"),
  };
  const words = search.trim().toLocaleLowerCase();
  const found = words ? rows.filter(({ company }) => company.name.toLocaleLowerCase().includes(words)) : rows;

  const toggle = (next: boolean) => {
    setOpen(next);
    setTicked(null);
    setSearch("");
  };
  const apply = async (ids: number[]) => {
    if (ids[0] === chosen[0] && sameCompanies(ids, chosen)) return toggle(false);
    setBusy(true);
    try {
      await switchCompanies(ids);
      window.location.reload();
    } finally {
      setBusy(false);
    }
  };

  return (
    <Popover
      label={t("Companies")}
      align="end"
      sheet
      open={open}
      onOpenChange={toggle}
      className="md-companies"
      trigger={
        <button type="button" className="md-company" disabled={busy}>
          {current ? (
            <CompanyMark company={current.company} root={current.root} branch={current.company.parent_id !== null} size={26} />
          ) : (
            <BuildingIcon size={16} />
          )}
          <span className="md-visually-hidden">{t("Companies:")} </span>
          <span className="md-company-name">{current?.company.name ?? t("Company")}</span>
          {chosen.length > 1 ? <span className="md-company-more">+{chosen.length - 1}</span> : null}
        </button>
      }
    >
      {ticked === null && scopes.length ? (
        <div className="md-company-scopes" role="group" aria-label={t("Show records of")}>
          {scopes.map(({ key, ids }) => (
            <button key={key} type="button" className="md-segment" aria-pressed={sameCompanies(ids, chosen)} disabled={busy} onClick={() => apply(ids)}>
              {names[key]}
            </button>
          ))}
        </div>
      ) : null}
      {companies.length >= SEARCH_FROM ? (
        <TextInput type="search" aria-label={t("Search companies")} placeholder={t("Search companies")} value={search} onChange={(event) => setSearch(event.target.value)} />
      ) : null}
      <ul className="md-company-list">
        {found.map(({ company, depth, root }) => {
          const here = company.id === chosen[0];
          const shown = chosen.includes(company.id);
          const branch = company.parent_id !== null;
          const what = (
            <>
              <CompanyMark company={company} root={root} branch={branch} size={32} />
              <span className="md-company-text">
                <span className="md-company-title">{company.name}</span>
                <span className="md-company-kind">{branch ? t("Branch") : t("Main company")}</span>
              </span>
              {here ? (
                <span className="md-company-here" title={t("Current company")}>
                  <CheckCircleIcon size={20} />
                  <span className="md-visually-hidden">{t("Current company")}</span>
                </span>
              ) : shown && ticked === null ? (
                <span className="md-company-shown" title={t("Shown too")}>
                  <EyeIcon size={18} />
                  <span className="md-visually-hidden">{t("Shown too")}</span>
                </span>
              ) : null}
            </>
          );
          return (
            <li key={company.id} style={{ "--md-company-depth": words ? 0 : Math.min(depth, 3) } as CSSProperties}>
              {ticked === null ? (
                <button type="button" className="md-company-row" aria-current={here || undefined} disabled={busy} onClick={() => apply(withCurrent(chosen, company.id))}>
                  {what}
                </button>
              ) : (
                <label className="md-company-row" aria-current={here || undefined}>
                  <Checkbox
                    checked={ticked.includes(company.id)}
                    disabled={here || busy}
                    onChange={(checked) => setTicked(checked ? [...ticked, company.id] : ticked.filter((id) => id !== company.id))}
                  />
                  {what}
                </label>
              )}
            </li>
          );
        })}
        {found.length ? null : <li className="md-company-none">{t("No company has this name.")}</li>}
      </ul>
      {ticked !== null ? (
        <div className="md-company-foot">
          <Button variant="plain" disabled={busy} onClick={() => setTicked(ticked.length < rows.length ? (scopes[scopes.length - 1]?.ids ?? ticked) : chosen.slice(0, 1))}>
            {ticked.length < rows.length ? t("Select all") : t("Clear")}
          </Button>
          <Button variant="primary" disabled={busy} onClick={() => apply(ticked)}>
            {plural(ticked.length, "Show 1 company", "Show {count} companies")}
          </Button>
        </div>
      ) : companies.length > 2 ? (
        <div className="md-company-foot">
          <Button variant="plain" disabled={busy} onClick={() => setTicked(chosen)}>
            {t("Choose companies…")}
          </Button>
        </div>
      ) : null}
    </Popover>
  );
}
