// SPDX-License-Identifier: Apache-2.0
/** The company switcher in the top bar (PLAN P11.6): the current company, and the other
 * companies whose records are shown too. The choice is kept with the session; the page
 * reloads so every view reads again under the new companies. */

import { t } from "@modora/i18n";
import { BuildingIcon, Menu } from "@modora/ui";
import { switchCompanies, useSession } from "@modora/core";
import { useState } from "react";

export function CompanySwitcher() {
  const session = useSession();
  const [busy, setBusy] = useState(false);
  const companies = session.allowed_companies;
  if (companies.length < 2) return null;
  const chosen = session.company_ids?.length ? session.company_ids : session.company_id ? [session.company_id] : [];
  const current = companies.find((company) => company.id === chosen[0]);
  const apply = async (ids: number[]) => {
    setBusy(true);
    try {
      await switchCompanies(ids);
      window.location.reload();
    } finally {
      setBusy(false);
    }
  };
  const makeCurrent = (value: string) => {
    const id = Number(value);
    // the former current company leaves; the ones shown too stay
    if (id !== chosen[0]) apply([id, ...chosen.slice(1).filter((other) => other !== id)]);
  };
  const toggle = (id: number, checked: boolean) =>
    apply(checked ? [...chosen, id] : chosen.filter((other) => other !== id));
  return (
    <Menu
      label={t("Companies")}
      trigger={
        <button type="button" className="md-company" disabled={busy}>
          <span className="md-company-icon" aria-hidden="true">
            <BuildingIcon size={16} />
          </span>
          <span className="md-visually-hidden">{t("Companies:")} </span>
          <span className="md-company-name">{current?.name ?? t("Company")}</span>
          {chosen.length > 1 ? <span className="md-company-more">+{chosen.length - 1}</span> : null}
        </button>
      }
      entries={[
        {
          type: "radio",
          label: t("Current company"),
          value: String(chosen[0] ?? ""),
          options: companies.map((company) => ({ value: String(company.id), label: company.name })),
          onChange: makeCurrent,
        },
        { type: "separator" },
        { type: "label", label: t("Also show") },
        ...companies
          .filter((company) => company.id !== chosen[0])
          .map((company) => ({
            type: "check" as const,
            label: company.name,
            checked: chosen.includes(company.id),
            onChange: (checked: boolean) => toggle(company.id, checked),
          })),
      ]}
    />
  );
}
