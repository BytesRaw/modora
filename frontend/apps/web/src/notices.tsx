// SPDX-License-Identifier: Apache-2.0
/** What the app says about itself: that the device is offline, and that another release is
 * ready (`./pwa`). */

import { unsaved } from "@modora/core";
import { AlertIcon, Button, RefreshIcon } from "@modora/ui";
import { useState, useSyncExternalStore } from "react";
import { moveToRelease, useOnline, useReleaseReady } from "./pwa";

export function AppNotices() {
  const online = useOnline();
  const ready = useReleaseReady();
  const writing = useSyncExternalStore(unsaved.subscribe, unsaved.count) > 0;
  const [later, setLater] = useState(false);
  return (
    <div className="md-notices" aria-live="polite">
      {online ? null : (
        <p className="md-notice-bar md-glass md-glass-float">
          <AlertIcon size={18} />
          <span>You are offline. What you write stays here; save it once you are connected again.</span>
        </p>
      )}
      {online && ready && !later ? (
        <p className="md-notice-bar md-glass md-glass-float">
          <RefreshIcon size={18} />
          <span>{writing ? "A new version is ready. Save what you are writing, then update." : "A new version is ready."}</span>
          <Button variant="primary" disabled={writing} onClick={moveToRelease}>
            Update
          </Button>
          <Button variant="quiet" onClick={() => setLater(true)}>
            Later
          </Button>
        </p>
      ) : null}
    </div>
  );
}

/** Instead of the first page when the server cannot be reached. */
export function Unreachable({ onRetry }: { onRetry: () => void }) {
  const online = useOnline();
  return (
    <main className="md-unreachable">
      <div className="md-glass md-glass-float">
        <h1>{online ? "Modora does not answer" : "You are offline"}</h1>
        <p>{online ? "The server cannot be reached. It may be starting again." : "Your records are on the server: they show once you are connected."}</p>
        <Button variant="primary" icon={RefreshIcon} onClick={onRetry}>
          Try again
        </Button>
      </div>
    </main>
  );
}
