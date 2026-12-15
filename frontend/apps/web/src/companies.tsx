// SPDX-License-Identifier: Apache-2.0
/** The company switcher in the top bar (PLAN P11.6): the current company, and the other
 * companies whose records are shown too. The choice is kept with the session; the page
 * reloads so every view reads again under the new companies. */

import { BuildingIcon } from "@modora/ui";
import { switchCompanies, useSession } from "@modora/core";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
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
    <DropdownMenu.Root modal={false}>
      <DropdownMenu.Trigger className="md-company" aria-label="Companies" disabled={busy}>
        <span className="md-company-icon" aria-hidden="true">
          <BuildingIcon />
        </span>
        <span className="md-company-name">{current?.name ?? "Company"}</span>
        {chosen.length > 1 ? <span className="md-company-more">+{chosen.length - 1}</span> : null}
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content className="md-popover" align="end" sideOffset={6}>
          <DropdownMenu.Label className="md-menu-label">Current company</DropdownMenu.Label>
          <DropdownMenu.RadioGroup value={String(chosen[0] ?? "")} onValueChange={makeCurrent}>
            {companies.map((company) => (
              <DropdownMenu.RadioItem key={company.id} value={String(company.id)} className="md-menu-item">
                {company.name}
                <DropdownMenu.ItemIndicator className="md-menu-check">✓</DropdownMenu.ItemIndicator>
              </DropdownMenu.RadioItem>
            ))}
          </DropdownMenu.RadioGroup>
          <DropdownMenu.Separator className="md-menu-separator" />
          <DropdownMenu.Label className="md-menu-label">Also show</DropdownMenu.Label>
          {companies
            .filter((company) => company.id !== chosen[0])
            .map((company) => (
              <DropdownMenu.CheckboxItem
                key={company.id}
                className="md-menu-item"
                checked={chosen.includes(company.id)}
                onCheckedChange={(checked) => toggle(company.id, checked === true)}
              >
                {company.name}
                <DropdownMenu.ItemIndicator className="md-menu-check">✓</DropdownMenu.ItemIndicator>
              </DropdownMenu.CheckboxItem>
            ))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}
