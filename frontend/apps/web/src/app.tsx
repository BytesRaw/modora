// SPDX-License-Identifier: Apache-2.0
/** The web client shell: login, the home screen of apps, the sidebar of the current app, the
 * user menu, and the action shown (state in the URL). */

import {
  type Action,
  loadAction,
  loadMenus,
  loadSession,
  logout,
  type Menu,
  type SessionInfo,
  SessionProvider,
  type Theme,
  updatePreferences,
  useRefreshSession,
  useSession,
} from "@modora/core";
import { ActionView } from "@modora/views";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { useQuery } from "@tanstack/react-query";
import {
  createRootRoute,
  createRoute,
  createRouter,
  Link,
  Outlet,
  RouterProvider,
  useNavigate,
  useSearch,
} from "@tanstack/react-router";
import { type ReactElement, useCallback, useEffect, useMemo, useState } from "react";
import {
  AppsIcon,
  ChevronIcon,
  LogoutIcon,
  Logo,
  MonitorIcon,
  MoonIcon,
  SearchIcon,
  SidebarIcon,
  SunIcon,
  UserIcon,
} from "./icons";
import { AppIcon, Avatar } from "./avatar";
import { Login } from "./login";
import { ProfileDialog } from "./profile";
import { applyTheme, readFlag, writeFlag } from "./theme";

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
    if (info) {
      applyTheme(info.theme ?? "system");
      await loadAssets(info);
    }
    setSession(info);
  }, []);
  const refresh = useCallback(async () => {
    const info = await loadSession();
    if (info) applyTheme(info.theme ?? "system");
    setSession(info);
  }, []);
  useEffect(() => {
    loadSession().then(start, () => setSession(null));
  }, [start]);
  if (session === undefined) return <div className="md-loading">Loading…</div>;
  if (session === null) return <Login onLogin={start} />;
  return (
    <SessionProvider value={session} refresh={refresh}>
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

/** The URL state that opens a menu: the menu itself and its (first) action. */
const menuSearch = (menu: Menu): Search => ({ menu: menu.id, action: firstAction(menu) ?? undefined });

// ------------------------------------------------------------------ sidebar

function SideItems({ menus, active, onPick }: { menus: Menu[]; active?: number; onPick: () => void }) {
  return (
    <ul className="md-sidenav-list">
      {menus.map((menu) =>
        menu.children.length ? (
          <SideSection key={menu.id} menu={menu} active={active} onPick={onPick} />
        ) : (
          <li key={menu.id}>
            <Link
              to="/web"
              search={menuSearch(menu)}
              className="md-sidenav-link"
              aria-current={menu.id === active ? "page" : undefined}
              onClick={onPick}
            >
              {menu.name}
            </Link>
          </li>
        ),
      )}
    </ul>
  );
}

function SideSection({ menu, active, onPick }: { menu: Menu; active?: number; onPick: () => void }) {
  const [open, setOpen] = useState(true);
  return (
    <li className="md-sidenav-section">
      <button
        type="button"
        className="md-sidenav-heading"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <span className="md-chevron" data-open={open}>
          <ChevronIcon />
        </span>
        {menu.name}
      </button>
      {open ? <SideItems menus={menu.children} active={active} onPick={onPick} /> : null}
    </li>
  );
}

function Sidebar({ app, active, onPick }: { app: Menu; active?: number; onPick: () => void }) {
  return (
    <aside className="md-sidebar" aria-label={`${app.name} menu`}>
      <Link to="/web" search={menuSearch(app)} className="md-sidebar-head" onClick={onPick}>
        <AppIcon menu={app} size="sm" />
        <span className="md-sidebar-title">{app.name}</span>
      </Link>
      <nav className="md-sidenav" aria-label="Menu">
        <SideItems menus={app.children} active={active} onPick={onPick} />
      </nav>
      <div className="md-sidebar-foot">
        <Logo size={18} />
        <span>Modora</span>
      </div>
    </aside>
  );
}

// ------------------------------------------------------------------ top bar

const THEMES: { value: Theme; label: string; icon: () => ReactElement }[] = [
  { value: "system", label: "System", icon: MonitorIcon },
  { value: "light", label: "Light", icon: SunIcon },
  { value: "dark", label: "Dark", icon: MoonIcon },
];

function UserMenu() {
  const session = useSession();
  const refresh = useRefreshSession();
  const [profile, setProfile] = useState(false);
  const setTheme = async (value: string) => {
    const theme = value as Theme;
    const previous = session.theme ?? "system";
    applyTheme(theme);
    try {
      await updatePreferences({ theme });
      await refresh();
    } catch (error) {
      applyTheme(previous);
      console.error("could not save the theme", error);
    }
  };
  return (
    <>
      <DropdownMenu.Root modal={false}>
        <DropdownMenu.Trigger className="md-user" aria-label="User menu">
          <Avatar name={session.name} />
          <span className="md-user-name">{session.name}</span>
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content className="md-popover md-user-popover" align="end" sideOffset={6}>
            <div className="md-user-card">
              <Avatar name={session.name} size="lg" />
              <div>
                <strong>{session.name}</strong>
                <span>{session.email || session.login}</span>
              </div>
            </div>
            <DropdownMenu.Separator className="md-menu-separator" />
            <DropdownMenu.Item className="md-menu-item" onSelect={() => setProfile(true)}>
              <UserIcon /> My profile
            </DropdownMenu.Item>
            <DropdownMenu.Separator className="md-menu-separator" />
            <DropdownMenu.Label className="md-menu-label">Theme</DropdownMenu.Label>
            <DropdownMenu.RadioGroup value={session.theme ?? "system"} onValueChange={setTheme}>
              {THEMES.map(({ value, label, icon: ThemeIcon }) => (
                <DropdownMenu.RadioItem key={value} value={value} className="md-menu-item">
                  <ThemeIcon /> {label}
                  <DropdownMenu.ItemIndicator className="md-menu-check">✓</DropdownMenu.ItemIndicator>
                </DropdownMenu.RadioItem>
              ))}
            </DropdownMenu.RadioGroup>
            <DropdownMenu.Separator className="md-menu-separator" />
            <DropdownMenu.Item
              className="md-menu-item"
              onSelect={async () => {
                await logout();
                window.location.assign("/web");
              }}
            >
              <LogoutIcon /> Log out
            </DropdownMenu.Item>
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>
      {profile ? <ProfileDialog onClose={() => setProfile(false)} /> : null}
    </>
  );
}

function Topbar({ path, onToggleSidebar }: { path: Menu[]; onToggleSidebar?: () => void }) {
  const app = path[0];
  const section = path.length > 1 ? path[path.length - 1] : undefined;
  return (
    <header className="md-navbar">
      {onToggleSidebar ? (
        <button type="button" className="md-icon-button" aria-label="Toggle sidebar" onClick={onToggleSidebar}>
          <SidebarIcon />
        </button>
      ) : null}
      <Link to="/web" search={{}} className="md-icon-button" aria-label="Apps" title="All apps">
        <AppsIcon />
      </Link>
      <div className="md-topbar-trail">
        {app ? (
          <>
            <span className="md-topbar-app">{app.name}</span>
            {section ? (
              <>
                <span className="md-topbar-sep" aria-hidden="true">
                  /
                </span>
                <span className="md-topbar-section">{section.name}</span>
              </>
            ) : null}
          </>
        ) : (
          <span className="md-topbar-brand">
            <Logo size={22} /> Modora
          </span>
        )}
      </div>
      <UserMenu />
    </header>
  );
}

// ------------------------------------------------------------------ home

function greeting(hour: number): string {
  if (hour < 5) return "Good evening";
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

function Home({ menus, loading }: { menus: Menu[]; loading: boolean }) {
  const session = useSession();
  const navigate = useNavigate({ from: "/web" });
  const [query, setQuery] = useState("");
  const shown = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return needle ? menus.filter((menu) => menu.name.toLowerCase().includes(needle)) : menus;
  }, [menus, query]);
  const now = new Date();
  const date = new Intl.DateTimeFormat(undefined, {
    weekday: "long",
    month: "long",
    day: "numeric",
    timeZone: session.tz ?? undefined,
  }).format(now);
  return (
    <div className="md-home">
      <div className="md-home-head">
        <p className="md-home-date">{date}</p>
        <h1>
          {greeting(now.getHours())}, {session.name.split(" ")[0]}
        </h1>
        {menus.length > 6 || query ? (
          <label className="md-home-search">
            <SearchIcon />
            <input
              type="search"
              placeholder="Find an app…"
              aria-label="Find an app"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && shown[0]) navigate({ search: menuSearch(shown[0]) });
              }}
            />
          </label>
        ) : null}
      </div>
      <div className="md-app-grid">
        {shown.map((menu) => (
          <Link key={menu.id} to="/web" search={menuSearch(menu)} className="md-app-tile">
            <AppIcon menu={menu} />
            <span className="md-app-name">{menu.name}</span>
          </Link>
        ))}
      </div>
      {!loading && menus.length === 0 ? <p className="md-empty">No apps installed yet.</p> : null}
      {menus.length > 0 && shown.length === 0 ? <p className="md-empty">No app matches “{query}”.</p> : null}
    </div>
  );
}

// ------------------------------------------------------------------ client

const SIDEBAR_KEY = "modora.sidebar.collapsed";
const narrow = () => window.matchMedia("(max-width: 900px)").matches;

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
  const app = search.action !== undefined ? path[0] : undefined;
  const hasSidebar = Boolean(app?.children.length);
  const [collapsed, setCollapsed] = useState(() => readFlag(SIDEBAR_KEY));
  const [drawer, setDrawer] = useState(false);
  const toggleSidebar = () => {
    if (narrow()) setDrawer(!drawer);
    else {
      writeFlag(SIDEBAR_KEY, !collapsed);
      setCollapsed(!collapsed);
    }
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

  const classes = ["md-app"];
  if (!hasSidebar) classes.push("md-no-sidebar");
  else if (collapsed) classes.push("md-collapsed");
  if (drawer) classes.push("md-drawer-open");

  return (
    <div className={classes.join(" ")}>
      {app && hasSidebar ? <Sidebar app={app} active={search.menu} onPick={() => setDrawer(false)} /> : null}
      {drawer ? <div className="md-scrim" aria-hidden="true" onClick={() => setDrawer(false)} /> : null}
      <div className="md-workspace">
        <Topbar path={app ? path : []} onToggleSidebar={hasSidebar ? toggleSidebar : undefined} />
        <main className="md-main">
          {menus.error ? <div className="md-error">{(menus.error as Error).message}</div> : null}
          {search.action === undefined ? (
            <Home menus={menus.data ?? []} loading={menus.isPending} />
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
    </div>
  );
}
