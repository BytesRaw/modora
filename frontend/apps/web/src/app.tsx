// SPDX-License-Identifier: Apache-2.0
/** The web client shell: login, menus, and the action shown (state in the URL). */

import {
  type Action,
  loadAction,
  loadMenus,
  loadSession,
  logout,
  type Menu,
  type SessionInfo,
  SessionProvider,
  useSession,
} from "@modora/core";
import { ActionView } from "@modora/views";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { useQuery } from "@tanstack/react-query";
import {
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  RouterProvider,
  useNavigate,
  useSearch,
} from "@tanstack/react-router";
import { useCallback, useEffect, useState } from "react";
import { Login } from "./login";

interface Search {
  menu?: number;
  action?: number | string;
  view?: string;
  id?: number;
}

const toNumber = (value: unknown) => {
  const number = Number(value);
  return Number.isInteger(number) && number > 0 ? number : undefined;
};

const rootRoute = createRootRoute({ component: () => <Outlet /> });
const webRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/web",
  validateSearch: (search: Record<string, unknown>): Search => ({
    menu: toNumber(search.menu),
    action: toNumber(search.action) ?? (typeof search.action === "string" ? search.action : undefined),
    view: typeof search.view === "string" ? search.view : undefined,
    id: toNumber(search.id),
  }),
  component: Client,
});
const router = createRouter({ routeTree: rootRoute.addChildren([webRoute]) });

declare module "@tanstack/react-router" {
  interface Register {
    router: typeof router;
  }
}

/** Load the prebuilt widget modules of installed addons before the first view renders. */
async function loadAssets(session: SessionInfo) {
  await Promise.all(
    (session.assets ?? []).map((url) =>
      import(/* @vite-ignore */ url).catch((error) => console.error(`could not load ${url}`, error)),
    ),
  );
}

export function App() {
  const [session, setSession] = useState<SessionInfo | null | undefined>(undefined);
  const start = useCallback(async (info: SessionInfo | null) => {
    if (info) await loadAssets(info);
    setSession(info);
  }, []);
  useEffect(() => {
    loadSession().then(start, () => setSession(null));
  }, [start]);
  if (session === undefined) return <div className="md-loading">Loading…</div>;
  if (session === null) return <Login onLogin={start} />;
  return (
    <SessionProvider value={session}>
      <RouterProvider router={router} context={{}} />
    </SessionProvider>
  );
}

function findMenu(menus: Menu[], id: number | undefined): Menu[] {
  for (const menu of menus) {
    if (menu.id === id) return [menu];
    const path = findMenu(menu.children, id);
    if (path.length) return [menu, ...path];
  }
  return [];
}

function firstAction(menu: Menu): number | null {
  if (menu.action_id) return menu.action_id;
  for (const child of menu.children) {
    const found = firstAction(child);
    if (found) return found;
  }
  return null;
}

function MenuItems({ menus, onPick }: { menus: Menu[]; onPick: (menu: Menu) => void }) {
  return (
    <>
      {menus.map((menu) =>
        menu.children.length ? (
          <DropdownMenu.Sub key={menu.id}>
            <DropdownMenu.SubTrigger className="md-menu-item">{menu.name} ▸</DropdownMenu.SubTrigger>
            <DropdownMenu.Portal>
              <DropdownMenu.SubContent className="md-popover">
                <MenuItems menus={menu.children} onPick={onPick} />
              </DropdownMenu.SubContent>
            </DropdownMenu.Portal>
          </DropdownMenu.Sub>
        ) : (
          <DropdownMenu.Item key={menu.id} className="md-menu-item" onSelect={() => onPick(menu)}>
            {menu.name}
          </DropdownMenu.Item>
        ),
      )}
    </>
  );
}

function Navbar({ menus, path, onPick }: { menus: Menu[]; path: Menu[]; onPick: (menu: Menu) => void }) {
  const app = path[0];
  return (
    <header className="md-navbar">
      <DropdownMenu.Root modal={false}>
        <DropdownMenu.Trigger className="md-nav-button" aria-label="Apps">
          ☰
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content className="md-popover" sideOffset={4}>
            {menus.map((menu) => (
              <DropdownMenu.Item key={menu.id} className="md-menu-item" onSelect={() => onPick(menu)}>
                {menu.name}
              </DropdownMenu.Item>
            ))}
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>
      <span className="md-brand">{app?.name ?? "Modora"}</span>
      <nav className="md-app-menus" aria-label="Menu">
        {(app?.children ?? []).map((menu) =>
          menu.children.length ? (
            <DropdownMenu.Root key={menu.id} modal={false}>
              <DropdownMenu.Trigger className="md-nav-button">{menu.name} ▾</DropdownMenu.Trigger>
              <DropdownMenu.Portal>
                <DropdownMenu.Content className="md-popover" sideOffset={4}>
                  <MenuItems menus={menu.children} onPick={onPick} />
                </DropdownMenu.Content>
              </DropdownMenu.Portal>
            </DropdownMenu.Root>
          ) : (
            <button key={menu.id} type="button" className="md-nav-button" onClick={() => onPick(menu)}>
              {menu.name}
            </button>
          ),
        )}
      </nav>
      <UserMenu />
    </header>
  );
}

function UserMenu() {
  const session = useSession();
  return (
    <DropdownMenu.Root modal={false}>
      <DropdownMenu.Trigger className="md-nav-button md-user">{session.name}</DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content className="md-popover" align="end" sideOffset={4}>
          <DropdownMenu.Item
            className="md-menu-item"
            onSelect={async () => {
              await logout();
              window.location.assign("/web");
            }}
          >
            Log out
          </DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

function Home({ menus, onPick }: { menus: Menu[]; onPick: (menu: Menu) => void }) {
  return (
    <div className="md-home">
      {menus.map((menu) => (
        <button key={menu.id} type="button" className="md-app-tile" onClick={() => onPick(menu)}>
          <span className="md-app-icon" aria-hidden="true">
            {menu.icon || menu.name.slice(0, 1)}
          </span>
          {menu.name}
        </button>
      ))}
      {menus.length === 0 ? <p className="md-empty">No apps installed yet.</p> : null}
    </div>
  );
}

function Client() {
  const search = useSearch({ from: "/web" });
  const navigate = useNavigate({ from: "/web" });
  const menus = useQuery({ queryKey: ["menus"], queryFn: loadMenus, staleTime: Number.POSITIVE_INFINITY });
  const action = useQuery({
    enabled: search.action !== undefined,
    queryKey: ["action", search.action],
    queryFn: () => loadAction(search.action as number | string),
    staleTime: Number.POSITIVE_INFINITY,
  });
  const path = findMenu(menus.data ?? [], search.menu);

  const pick = (menu: Menu) => {
    const target = firstAction(menu);
    navigate({ search: { menu: menu.id, action: target ?? undefined } });
  };
  const openAction = async (next: Action | string) => {
    const resolved = typeof next === "string" ? await loadAction(next) : next;
    if (resolved.type === "url" && resolved.url) {
      window.open(resolved.url, "_blank", "noopener");
      return;
    }
    navigate({
      search: (prev) => ({
        menu: prev.menu,
        action: resolved.id,
        view: resolved.res_id ? "form" : undefined,
        id: resolved.res_id ?? undefined,
      }),
    });
  };

  return (
    <div className="md-app">
      <Navbar menus={menus.data ?? []} path={path} onPick={pick} />
      <main className="md-main">
        {menus.error ? <div className="md-error">{(menus.error as Error).message}</div> : null}
        {search.action === undefined ? (
          <Home menus={menus.data ?? []} onPick={pick} />
        ) : action.error ? (
          <div className="md-error" role="alert">
            {(action.error as Error).message}
          </div>
        ) : action.data ? (
          action.data.type === "window" ? (
            <ActionView
              key={action.data.id}
              action={action.data}
              view={search.view ?? null}
              recordId={search.id ?? null}
              onAction={openAction}
              onNavigate={({ view, id }) =>
                navigate({ search: (prev) => ({ ...prev, view, id: id ?? undefined }) })
              }
            />
          ) : (
            <div className="md-empty">This action type opens nothing here.</div>
          )
        ) : (
          <div className="md-loading">Loading…</div>
        )}
      </main>
    </div>
  );
}
