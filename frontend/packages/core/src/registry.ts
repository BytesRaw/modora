// SPDX-License-Identifier: Apache-2.0
/** Named registries the client looks components up in; addons add to them (ARCHITECTURE §10). */

type Listener = () => void;

export class Registry<T> {
  private readonly items = new Map<string, T>();
  private readonly listeners = new Set<Listener>();
  private version = 0;

  constructor(readonly name: string) {}

  /** Add (or replace) `key`; returns the registry so calls chain. */
  add(key: string, item: T): this {
    this.items.set(key, item);
    this.version += 1;
    for (const listener of this.listeners) listener();
    return this;
  }

  get(key: string | undefined | null): T | undefined {
    return key ? this.items.get(key) : undefined;
  }

  has(key: string): boolean {
    return this.items.has(key);
  }

  keys(): string[] {
    return [...this.items.keys()];
  }

  /** For `useSyncExternalStore`: widgets loaded later re-render the views using them. */
  subscribe = (listener: Listener): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  snapshot = (): number => this.version;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Component = (props: any) => unknown;

/** `registry.fields`: field widgets by name (a field type is the default widget name).
 * `registry.homePanels`: panels beside the app tiles of the root menu, in key order; a panel
 * that renders nothing takes no room. */
export const registry = {
  fields: new Registry<Component>("fields"),
  homePanels: new Registry<Component>("homePanels"),
};
