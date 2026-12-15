// SPDX-License-Identifier: Apache-2.0
/** The web client shell: login, the home screen of apps (`/web`), the sidebar of the current
 * app, the user menu, and the actions opened in turn (`/web/<action>[/<id>]…`, see
 * `@modora/core` address.ts). */

import {
  type Action,
  actionRef,
  call,
  findMenuPath,
  firstActionMenu,
  formatSteps,
  loadAction,
  loadMenus,
  loadSession,
  logout,
  type Menu,
  menuRef,
  parseSteps,
  type SessionInfo,
  type Step,
  SessionProvider,
  type Glass,
  type Theme,
  updatePreferences,
  useRefreshSession,
  useSession,
  viewTypes,
  registry,
  reportUrl,
} from "@modora/core";
import { ActionView, type Breadcrumb } from "@modora/views";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { useQueries, useQuery } from "@tanstack/react-query";
import {
  createRootRoute,
  createRoute,
  createRouter,
  Link,
  Outlet,
  RouterProvider,
  useNavigate,
  useParams,
  useSearch,
} from "@tanstack/react-router";
import {
  type ComponentType,
  type ReactElement,
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useState,
  useSyncExternalStore,
} from "react";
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
import { MoreIcon } from "@modora/ui";
import { AppIcon, Avatar } from "./avatar";
import { CompanySwitcher } from "./companies";
import { Inbox } from "./inbox";
import { OraButton, OraPanel, useOraOpen } from "./ora";
import { Login } from "./login";
import { ProfileDialog } from "./profile";
import { applyGlass, applyTheme, readFlag, switchTheme, writeFlag } from "./theme";

interface ActionSearch {
  /** The view type of the last action, when not its first one. */
  view?: string;
}

const rootRoute = createRootRoute({ component: () => <Outlet /> });
const homeRoute = createRoute({ getParentRoute: () => rootRoute, path: "/web", component: HomePage });
const actionRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/web/$",
  validateSearch: (search: Record<string, unknown>): ActionSearch => ({
    view: typeof search.view === "string" ? search.view : undefined,
  }),
  component: ActionPage,
});
const router = createRouter({ routeTree: rootRoute.addChildren([homeRoute, actionRoute]) });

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
      applyGlass(info.glass ?? "clear");
      await loadAssets(info);
    }
    setSession(info);
  }, []);
  const refresh = useCallback(async () => {
    const info = await loadSession();
    if (info) {
      applyTheme(info.theme ?? "system");
      applyGlass(info.glass ?? "clear");
    }
    setSession(info);
  }, []);
  useEffect(() => {
    loadSession().then(start, () => setSession(null));
  }, [start]);
  const onLoginPage = window.location.pathname === "/web/login";
  const linkToken = onLoginPage && new URLSearchParams(window.location.search).has("token");
  if (session === undefined) return <div className="md-loading">Loading…</div>;
  if (session === null || linkToken) {
    return (
      <Login
        onLogin={(info) => {
          if (window.location.pathname === "/web/login") window.history.replaceState(null, "", "/web");
          start(info);
        }}
      />
    );
  }
  if (onLoginPage) window.history.replaceState(null, "", "/web");
  return (
    <SessionProvider value={session} refresh={refresh}>
      <RouterProvider router={router} context={{}} />
    </SessionProvider>
  );
}

/** The address (below `/web/`) a menu opens: its action, or its first submenu's. */
function menuTarget(menu: Menu): string | undefined {
  const target = firstActionMenu(menu);
  return target ? (menuRef(target) ?? undefined) : undefined;
}

function useMenus() {
  return useQuery({ queryKey: ["menus"], queryFn: loadMenus, staleTime: Number.POSITIVE_INFINITY });
}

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
              to="/web/$"
              params={{ _splat: menuTarget(menu) }}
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
    <aside className="md-sidebar md-glass" aria-label={`${app.name} menu`}>
      <Link to="/web/$" params={{ _splat: menuTarget(app) }} className="md-sidebar-head" onClick={onPick}>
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

/** The menu item of `menus` (or below) that is open, as the bottom bar shows it. */
function holds(menu: Menu, active?: number): boolean {
  return menu.id === active || menu.children.some((child) => holds(child, active));
}

/** Phones: the app's first menus in a bar at the bottom; "Menu" opens the whole sidebar. */
function BottomBar({ app, active, onMenu }: { app: Menu; active?: number; onMenu: () => void }) {
  const entries = app.children.filter((menu) => menuTarget(menu));
  const many = entries.length > 3 || entries.some((menu) => menu.children.length > 0);
  const shown = many ? entries.filter((menu) => !menu.children.length).slice(0, 3) : entries;
  return (
    <nav className="md-bottombar md-glass md-capsule" aria-label="Sections">
      {shown.map((menu) => (
        <Link
          key={menu.id}
          to="/web/$"
          params={{ _splat: menuTarget(menu) }}
          className="md-bottombar-link"
          aria-current={holds(menu, active) ? "page" : undefined}
        >
          {menu.name}
        </Link>
      ))}
      {many ? (
        <button type="button" className="md-bottombar-link" onClick={onMenu}>
          <MoreIcon /> Menu
        </button>
      ) : null}
    </nav>
  );
}

// ------------------------------------------------------------------ top bar

const THEMES: { value: Theme; label: string; icon: () => ReactElement }[] = [
  { value: "system", label: "System", icon: MonitorIcon },
  { value: "light", label: "Light", icon: SunIcon },
  { value: "dark", label: "Dark", icon: MoonIcon },
];

const GLASSES: { value: Glass; label: string }[] = [
  { value: "clear", label: "Clear glass" },
  { value: "tinted", label: "Tinted glass" },
];

function UserMenu() {
  const session = useSession();
  const refresh = useRefreshSession();
  const [profile, setProfile] = useState(false);
  const setTheme = async (value: string) => {
    const theme = value as Theme;
    const previous = session.theme ?? "system";
    const shown = switchTheme(theme);
    try {
      await updatePreferences({ theme });
      await shown;
      await refresh();
    } catch (error) {
      applyTheme(previous);
      console.error("could not save the theme", error);
    }
  };
  const setGlass = async (value: string) => {
    const glass = value as Glass;
    const previous = session.glass ?? "clear";
    applyGlass(glass);
    try {
      await updatePreferences({ glass });
      await refresh();
    } catch (error) {
      applyGlass(previous);
      console.error("could not save the glass", error);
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
            <DropdownMenu.Label className="md-menu-label">Glass</DropdownMenu.Label>
            <DropdownMenu.RadioGroup value={session.glass ?? "clear"} onValueChange={setGlass}>
              {GLASSES.map(({ value, label }) => (
                <DropdownMenu.RadioItem key={value} value={value} className="md-menu-item">
                  {label}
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
  const leaf = path.length > 1 ? path[path.length - 1] : undefined;
  const section = leaf && leaf.name !== app?.name ? leaf : undefined;
  const hasMail = useSession().modules.includes("mail");
  return (
    <header className="md-navbar">
      <div className="md-where md-glass md-capsule">
        {onToggleSidebar ? (
          <button
            type="button"
            className="md-icon-button md-sidebar-toggle"
            aria-label="Toggle sidebar"
            title="Toggle sidebar"
            onClick={onToggleSidebar}
          >
            <SidebarIcon />
          </button>
        ) : null}
        <Link to="/web" className="md-icon-button" aria-label="Apps" title="All apps">
          <AppsIcon />
        </Link>
        <div className="md-crumb">
          {app ? (
            <>
              <span>{app.name}</span>
              {section ? (
                <>
                  <span className="md-crumb-sep" aria-hidden="true">
                    /
                  </span>
                  <span className="md-crumb-section">{section.name}</span>
                </>
              ) : null}
            </>
          ) : (
            <span className="md-crumb-brand">
              <Logo size={22} /> Modora
            </span>
          )}
        </div>
      </div>
      <div className="md-navbar-tools md-glass md-capsule">
        <CompanySwitcher />
        <OraButton />
        {hasMail ? <Inbox /> : null}
        <UserMenu />
      </div>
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

/** The panels addons put beside the tiles (`registry.homePanels`, ARCHITECTURE §10). */
function HomePanels() {
  useSyncExternalStore(registry.homePanels.subscribe, registry.homePanels.snapshot);
  const keys = registry.homePanels.keys().sort();
  return (
    <div className="md-home-panels">
      {keys.map((key) => {
        const Panel = registry.homePanels.get(key) as ComponentType | undefined;
        return Panel ? <Panel key={key} /> : null;
      })}
    </div>
  );
}

function Home({ menus, loading }: { menus: Menu[]; loading: boolean }) {
  const session = useSession();
  const navigate = useNavigate();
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
          <label className="md-home-search md-glass md-capsule">
            <SearchIcon />
            <input
              type="search"
              placeholder="Find an app…"
              aria-label="Find an app"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => {
                const target = shown[0] && menuTarget(shown[0]);
                if (event.key === "Enter" && target) navigate({ to: "/web/$", params: { _splat: target } });
              }}
            />
          </label>
        ) : null}
      </div>
      <div className="md-home-deck">
        <nav className="md-app-grid md-glass" aria-label="Apps">
          {shown.map((menu) => (
            <Link key={menu.id} to="/web/$" params={{ _splat: menuTarget(menu) }} className="md-app-tile">
              <AppIcon menu={menu} />
              <span className="md-app-name">{menu.name}</span>
            </Link>
          ))}
        </nav>
        <HomePanels />
      </div>
      {!loading && menus.length === 0 ? <p className="md-empty">No apps installed yet.</p> : null}
      {menus.length > 0 && shown.length === 0 ? <p className="md-empty">No app matches “{query}”.</p> : null}
    </div>
  );
}

// ------------------------------------------------------------------ pages

const SIDEBAR_KEY = "modora.sidebar.collapsed";
const narrow = () => window.matchMedia("(max-width: 860px)").matches;

/** The frame of every page: the top bar, the sidebar of the current app (if any), the
 * stage, the bottom bar on phones, and the room Ora's panel takes when open. */
function Shell({ path, home = false, children }: { path: Menu[]; home?: boolean; children: ReactNode }) {
  const app = path[0];
  const hasSidebar = Boolean(app?.children.length);
  const [collapsed, setCollapsed] = useState(() => readFlag(SIDEBAR_KEY));
  const [drawer, setDrawer] = useState(false);
  const ora = useOraOpen();
  const toggleSidebar = () => {
    if (narrow()) setDrawer(!drawer);
    else {
      writeFlag(SIDEBAR_KEY, !collapsed);
      setCollapsed(!collapsed);
    }
  };
  useEffect(() => {
    if (!drawer) return;
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && setDrawer(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawer]);
  const classes = ["md-app"];
  if (!hasSidebar) classes.push("md-no-sidebar");
  else if (collapsed) classes.push("md-collapsed");
  if (drawer) classes.push("md-drawer-open");
  const active = path[path.length - 1]?.id;
  return (
    <div className={classes.join(" ")} data-ora={ora ? "" : undefined}>
      <Topbar path={path} onToggleSidebar={hasSidebar ? toggleSidebar : undefined} />
      {app && hasSidebar ? <Sidebar app={app} active={active} onPick={() => setDrawer(false)} /> : null}
      {drawer ? <div className="md-shell-scrim" aria-hidden="true" onClick={() => setDrawer(false)} /> : null}
      <main className={home ? "md-main md-home-main" : "md-main"}>{children}</main>
      {app && hasSidebar ? <BottomBar app={app} active={active} onMenu={() => setDrawer(true)} /> : null}
      <OraPanel />
    </div>
  );
}

function HomePage() {
  const menus = useMenus();
  return (
    <Shell path={[]} home>
      {menus.error ? <div className="md-error">{(menus.error as Error).message}</div> : null}
      <Home menus={menus.data ?? []} loading={menus.isPending} />
    </Shell>
  );
}

const errorText = (error: unknown) => (error instanceof Error ? error.message : String(error));

/** The actions of the address, the last one shown, the others as breadcrumbs. */
function ActionPage() {
  const { _splat } = useParams({ from: "/web/$" });
  const search = useSearch({ from: "/web/$" });
  const navigate = useNavigate();
  const steps = useMemo(() => parseSteps(_splat ?? ""), [_splat]);
  const menus = useMenus();
  const actions = useQueries({
    queries: steps.map((step, i) => {
      // the record open before this action: its `active_id`
      const before = i > 0 ? steps[i - 1].id : null;
      const activeId = typeof before === "number" ? before : null;
      return {
        queryKey: ["action", step.ref, activeId],
        queryFn: () => loadAction(step.ref, activeId),
        staleTime: Number.POSITIVE_INFINITY,
      };
    }),
  });
  // display names of the records open in earlier steps, for their breadcrumbs
  const names = useQueries({
    queries: steps.slice(0, -1).map((step, i) => {
      const model = actions[i]?.data?.res_model;
      return {
        queryKey: ["display-name", model, step.id],
        enabled: typeof step.id === "number" && Boolean(model),
        queryFn: async () => {
          const rows = await call<{ display_name: string }[]>(model as string, "read", {
            ids: [step.id as number],
            kwargs: { fields: ["display_name"] },
          });
          return rows[0]?.display_name ?? `#${step.id}`;
        },
      };
    }),
  });
  if (!steps.length) return <HomePage />; // `/web/` (an empty splat also matches `/web`)

  const go = (next: Step[], view?: string) =>
    navigate({ to: "/web/$", params: { _splat: formatSteps(next) }, search: view ? { view } : {} });
  const last = steps.length - 1;
  const step = steps[last];
  const current = actions[last];
  const menuPath = findMenuPath(menus.data ?? [], steps[0].ref, actions[0]?.data?.id);

  const breadcrumbs: Breadcrumb[] = steps.slice(0, -1).flatMap((earlier, i) => {
    const crumbs: Breadcrumb[] = [
      { label: actions[i]?.data?.name ?? "…", onClick: () => go([...steps.slice(0, i), { ref: earlier.ref, id: null }]) },
    ];
    if (earlier.id !== null) {
      const label = earlier.id === "new" ? "New" : (names[i]?.data ?? "…");
      crumbs.push({ label, onClick: () => go(steps.slice(0, i + 1)) });
    }
    return crumbs;
  });

  const openAction = async (next: Action | string) => {
    const resolved = typeof next === "string" ? await loadAction(next) : next;
    if (resolved.type === "url" && resolved.url) {
      if (resolved.target === "self") window.location.assign(resolved.url);
      else window.open(resolved.url, "_blank", "noopener");
      return;
    }
    if (resolved.type === "report" && resolved.report) {
      const ids = resolved.res_ids ?? (resolved.res_id ? [resolved.res_id] : []);
      if (ids.length) window.open(reportUrl(resolved.report, ids), "_blank", "noopener");
      return;
    }
    const opened = { ref: actionRef(resolved), id: resolved.res_id ?? null };
    go(resolved.target === "main" ? [opened] : [...steps, opened]);
  };

  const action = current?.data;
  return (
    <Shell path={menuPath}>
      {menus.error ? <div className="md-error">{errorText(menus.error)}</div> : null}
      {current?.error ? (
        <div className="md-error" role="alert">
          {errorText(current.error)}
        </div>
      ) : !action ? (
        <div className="md-loading">Loading…</div>
      ) : action.type === "window" ? (
        <ActionView
          key={`${last}-${step.ref}`}
          action={action}
          breadcrumbs={breadcrumbs}
          view={step.id !== null ? "form" : (search.view ?? null)}
          recordId={typeof step.id === "number" ? step.id : null}
          onAction={openAction}
          onNavigate={({ view, id }) => {
            const first = viewTypes(action).filter((type) => type !== "form")[0];
            const form = view === "form";
            go([...steps.slice(0, -1), { ref: step.ref, id: form ? (id ?? "new") : null }], form || view === first ? undefined : view);
          }}
        />
      ) : (
        <div className="md-empty">This action type opens nothing here.</div>
      )}
    </Shell>
  );
}
