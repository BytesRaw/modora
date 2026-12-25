// SPDX-License-Identifier: Apache-2.0
/** One call at a time (ARCHITECTURE §10): what a view's button started, until it has ended. */

import { useCallback, useRef, useState } from "react";

export interface Running<K> {
  /** What runs now (the button's node), null when nothing does. */
  running: K | null;
  /** Do `work`, unless something runs already: a second click is dropped, not queued. */
  run: (key: K, work: () => Promise<unknown>) => Promise<void>;
}

export function useRunning<K>(): Running<K> {
  const [running, setRunning] = useState<K | null>(null);
  // the state is one render late for a click right after the first
  const taken = useRef(false);
  const run = useCallback(async (key: K, work: () => Promise<unknown>) => {
    if (taken.current) return;
    taken.current = true;
    setRunning(() => key);
    try {
      await work();
    } finally {
      taken.current = false;
      setRunning(null);
    }
  }, []);
  return { running, run };
}
