// SPDX-License-Identifier: Apache-2.0
/** A new record from just its name, where the user is (a day of a calendar, a column of a
 * board); a record that needs more opens its form. */

import { t } from "@modora/i18n";
import { Button, TextInput } from "@modora/ui";
import { useState } from "react";

export function QuickCreate({ label, onCreate, onForm }: { label: string; onCreate: (name: string) => Promise<void>; onForm: (name: string) => void }) {
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <form
      onSubmit={async (event) => {
        event.preventDefault();
        if (!name.trim() || busy) return;
        setBusy(true);
        try {
          await onCreate(name.trim());
        } catch (err) {
          // a field the form has and a name does not fill
          setError(err instanceof Error ? err.message : String(err));
          setBusy(false);
        }
      }}
    >
      <TextInput aria-label={label} placeholder={label} value={name} onChange={(event) => setName(event.target.value)} autoFocus />
      {error ? (
        <p className="md-cal-error" role="alert">
          {error}
        </p>
      ) : null}
      <div className="md-cal-actions">
        <Button type="submit" variant="primary" disabled={!name.trim() || busy}>
          {t("Create")}
        </Button>
        <Button variant="quiet" onClick={() => onForm(name.trim())}>
          {t("More options")}
        </Button>
      </div>
    </form>
  );
}
