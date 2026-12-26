// SPDX-License-Identifier: Apache-2.0
/** How the user arranged the client (the columns of a list, the folded columns of a board):
 * `sys.user_setting` rows, read once, so they follow the user to every browser. */

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { call } from "./rpc";

const KEY = ["user-settings"];

/** Changes are sent one after another: two quick ones never overtake each other. */
let sending: Promise<unknown> = Promise.resolve();

/** The setting `name` (`fallback` until loaded, or when never set) and its setter;
 * `null` forgets it. A setting that cannot be saved still holds until the page reloads. */
export function useUserSetting<T>(name: string, fallback: T): [T, (value: T | null) => void] {
  const client = useQueryClient();
  const query = useQuery({
    queryKey: KEY,
    queryFn: () => call<Record<string, unknown>>("sys.user_setting", "get_mine", { together: true }).catch(() => ({}) as Record<string, unknown>),
    staleTime: Number.POSITIVE_INFINITY,
  });
  const set = (value: T | null) => {
    client.setQueryData<Record<string, unknown>>(KEY, (all) => {
      const next = { ...all };
      if (value === null) delete next[name];
      else next[name] = value;
      return next;
    });
    sending = sending.then(() => call("sys.user_setting", "set_mine", { args: [name, value] })).catch(() => undefined);
  };
  return [(query.data?.[name] as T | undefined) ?? fallback, set];
}
