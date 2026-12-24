// SPDX-License-Identifier: Apache-2.0
/** The web client shell: login, the home screen of apps (`/web`), the sidebar of the current
 * app, the user menu, and the actions opened in turn (`/web/<action>[/<id>]…`, see
 * `@modora/core` address.ts). */

import {
  type Action,
  actionRef,
  bus,
  call,
  connection,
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
  rememberScreensOf,
  screenMemory,
  studioOff,
  ScreenMemoryContext,
  type ScreenProps,
  type SessionInfo,
  type Step,
  SessionProvider,
  ShellSlotsContext,
  type Glass,
  type Theme,
  updatePreferences,
  useRefreshSession,
  useSession,
  viewTypes,
  recordsChanged,
  registry,
  reportUrl,
  runMessage,
  runRecordAction,
} from "@modora/core";
import type { Breadcrumb, Drill } from "@modora/views";
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createRootRoute,
  createRoute,
  createRouter,
  Link,
  Outlet,
  RouterProvider,
  useLocation,
  useNavigate,
} from "@tanstack/react-router";
import {
  type ComponentType,
  lazy,
  type ReactNode,
  Suspense,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import {
  AppsIcon,
  ChevronRightIcon,
  cx,
  Logo,
  LogoutIcon,
  MoonIcon,
  MoreIcon,
  Popover,
  prefersReducedMotion,
  SegmentedControl,
  SettingsIcon,
  SidebarIcon,
  SunIcon,
  UserIcon,
  ViewSkeleton,
} from "@modora/ui";
import { AppIcon, Avatar } from "./avatar";
import { CompanySwitcher } from "./companies";
import { Inbox } from "./inbox";
import { ConfirmIdentity } from "./confirm-identity";
import { DiscussButton, DiscussLive, DiscussPanel, useDiscussOpen } from "./discuss";
import { OraButton, OraPanel, useOraOpen } from "./ora";
import { Login } from "./login";
import { Palette } from "./palette";
import { MenuLink, newScreenId, routeOf, screenIds } from "./trail";
import { applyGlass, applyTheme, readFlag, switchTheme, writeFlag } from "./theme";

interface ActionSearch {
  /** The view type of the last action, when not its first one. */
  view?: string;
  /** The message a room is opened at. */
  message?: number;
}

// Not part of the first page: the views (list, form, kanban…) load with the first record page,
// the profile when it opens.
const ActionView = lazy(() => import("@modora/views").then((views) => ({ default: views.ActionView })));
const ActionDialog = lazy(() => import("@modora/views").then((views) => ({ default: views.ActionDialog })));
registry.screens.add("studio.menus", lazy(() => import("./menu-studio")));
const ProfileDialog = lazy(() => import("./profile").then((profile) => ({ default: profile.ProfileDialog })));

const rootRoute = createRootRoute({ component: () => <Outlet /> });
const homeRoute = createRoute({ getParentRoute: () => rootRoute, path: "/web", component: HomePage });
const actionRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/web/$",
  validateSearch: (search: Record<string, unknown>): ActionSearch => ({
    view: typeof search.view === "string" ? search.view : undefined,
    message: Number(search.message) || undefined,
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
      rememberScreensOf(`${connection.database ?? ""}:${info.uid}`);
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
      <DiscussLive onOpen={openRoom} />
      <ConfirmIdentity />
      <RouterProvider router={router} context={{}} />
    </SessionProvider>
  );
}

const openRoom = (room: number, message?: number) =>
  void router.navigate(routeOf(`/web/discuss/${room}${message ? `?message=${message}` : ""}`));

/** The address (below `/web/`) a menu opens: its action, or its first submenu's. */
function menuTarget(menu: Menu): string | undefined {
  const target = firstActionMenu(menu);
  return target ? (menuRef(target) ?? undefined) : undefined;
}

const NO_MENUS: Menu[] = [];

function useMenus() {
  const client = useQueryClient();
  // somebody arranged the menus: every open page shows them
  useEffect(
    () => bus.subscribe("broadcast", (message) => {
      if (message.type === "menus/changed") client.invalidateQueries({ queryKey: ["menus"] });
    }),
    [client],
  );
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
            <MenuLink
              target={menuTarget(menu)}
              className="md-sidenav-link"
              aria-current={menu.id === active ? "page" : undefined}
              onClick={onPick}
            >
              {menu.name}
            </MenuLink>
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
          <ChevronRightIcon size={14} />
        </span>
        {menu.name}
      </button>
      {open ? <SideItems menus={menu.children} active={active} onPick={onPick} /> : null}
    </li>
  );
}

function Sidebar({ app, active, onPick }: { app: Menu; active?: number; onPick: () => void }) {
  const { studio } = useSession();
  return (
    <aside className="md-sidebar md-glass" aria-label={`${app.name} menu`}>
      <MenuLink target={menuTarget(app)} className="md-sidebar-head" onClick={onPick}>
        <AppIcon menu={app} size="sm" />
        <span className="md-sidebar-title">{app.name}</span>
      </MenuLink>
      <nav className="md-sidenav" aria-label="Menu">
        <SideItems menus={app.children} active={active} onPick={onPick} />
      </nav>
      <div className="md-sidebar-foot">
        <Logo size={18} />
        <span>Modora</span>
        {studio && !studioOff() ? (
          <MenuLink target="arrange-menus" className="md-icon-button md-customize" aria-label="Arrange the menus" title="Arrange the menus" onClick={onPick}>
            <SettingsIcon size={16} />
          </MenuLink>
        ) : null}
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
        <MenuLink
          key={menu.id}
          target={menuTarget(menu)}
          className="md-bottombar-link"
          aria-current={holds(menu, active) ? "page" : undefined}
        >
          {menu.name}
        </MenuLink>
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

const THEMES: { value: Theme; label: string }[] = [
  { value: "system", label: "System" },
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
];

const GLASSES: { value: Glass; label: string }[] = [
  { value: "clear", label: "Clear" },
  { value: "tinted", label: "Tinted" },
];

/** Change and save the theme and the glass; the change shows at once and is undone when
 * saving fails. */
function usePreferences() {
  const session = useSession();
  const refresh = useRefreshSession();
  const setTheme = async (theme: Theme) => {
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
  const setGlass = async (glass: Glass) => {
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
  return { setTheme, setGlass };
}

/** Whether the dark theme shows now (`data-night` on <html>, whichever way it was chosen). */
function useNight(): boolean {
  return useSyncExternalStore(
    (notify) => {
      const observer = new MutationObserver(notify);
      observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-night"] });
      return () => observer.disconnect();
    },
    () => document.documentElement.hasAttribute("data-night"),
  );
}

/** The sun by day, the moon by night: one click turns to the other. */
function ThemeButton() {
  const night = useNight();
  const { setTheme } = usePreferences();
  const label = night ? "Switch to light" : "Switch to dark";
  return (
    <button
      type="button"
      className="md-icon-button md-theme-button"
      aria-label={label}
      title={label}
      onClick={() => setTheme(night ? "light" : "dark")}
    >
      <span className="md-theme-glyph" key={night ? "moon" : "sun"}>
        {night ? <MoonIcon /> : <SunIcon />}
      </span>
    </button>
  );
}

function UserMenu() {
  const session = useSession();
  const { setTheme, setGlass } = usePreferences();
  const [open, setOpen] = useState(false);
  const [profile, setProfile] = useState(false);
  return (
    <>
      <Popover
        label="User menu"
        align="end"
        className="md-user-pop"
        open={open}
        onOpenChange={setOpen}
        trigger={
          <button type="button" className="md-user" aria-expanded={open}>
            <Avatar name={session.name} />
            {/* the name says what the button is for (WCAG 2.5.3) */}
            <span className="md-visually-hidden">
              User menu: <span className="md-user-name">{session.name}</span>
            </span>
          </button>
        }
      >
        <div className="md-user-card">
          <Avatar name={session.name} size="lg" />
          <div>
            <strong>{session.name}</strong>
            <span>{session.email || session.login}</span>
          </div>
        </div>
        <div className="md-user-choice">
          <span aria-hidden="true">Theme</span>
          <SegmentedControl
            size="sm"
            label="Theme"
            value={session.theme ?? "system"}
            options={THEMES}
            onChange={(value) => setTheme(value)}
          />
        </div>
        <div className="md-user-choice">
          <span aria-hidden="true">Glass</span>
          <SegmentedControl
            size="sm"
            label="Glass"
            value={session.glass ?? "clear"}
            options={GLASSES}
            onChange={(value) => setGlass(value)}
          />
        </div>
        <div className="md-user-links">
          <button
            type="button"
            className="md-user-link"
            onClick={() => {
              setOpen(false);
              setProfile(true);
            }}
          >
            <UserIcon /> My profile
          </button>
          <button
            type="button"
            className="md-user-link"
            onClick={async () => {
              await logout();
              window.location.assign("/web");
            }}
          >
            <LogoutIcon /> Log out
          </button>
        </div>
      </Popover>
      {profile ? (
        <Suspense fallback={null}>
          <ProfileDialog onClose={() => setProfile(false)} />
        </Suspense>
      ) : null}
    </>
  );
}

/** The top bar: where the user is (the app, then the breadcrumbs of the page below, which
 * fills `slots.crumbs`), the search of the page in the middle (`slots.search`), and the
 * tools. */
function Topbar({
  path,
  named = false,
  wide = false,
  onToggleSidebar,
  crumbsRef,
  searchRef,
}: {
  path: Menu[];
  /** The page's trail starts with the app's name already. */
  named?: boolean;
  /** The page is the chat itself. */
  wide?: boolean;
  onToggleSidebar?: () => void;
  crumbsRef: (element: HTMLElement | null) => void;
  searchRef: (element: HTMLElement | null) => void;
}) {
  const app = path[0];
  const target = app ? menuTarget(app) : undefined;
  // an app whose menu or first action has the app's own name ("Contacts" in Contacts): the
  // page's trail starts with that name already
  const leaf = path[path.length - 1];
  const showApp = app && !named && !(path.length > 1 && leaf.name === app.name);
  const hasMail = useSession().modules.includes("mail");
  const menus = useMenus();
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
        <div className="md-trail">
          {app ? (
            !showApp ? null : target ? (
              <MenuLink target={target} className="md-trail-app">
                {app.name}
              </MenuLink>
            ) : (
              <span className="md-trail-app">{app.name}</span>
            )
          ) : (
            <span className="md-trail-brand">
              <Logo size={22} /> Modora
            </span>
          )}
          <span className="md-trail-slot" ref={crumbsRef} />
        </div>
      </div>
      <div className="md-navbar-search" ref={searchRef} />
      <div className="md-navbar-tools md-glass md-capsule">
        <CompanySwitcher />
        <Palette menus={menus.data ?? NO_MENUS} />
        <OraButton />
        <DiscussButton here={wide} />
        <ThemeButton />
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
  const now = new Date();
  const date = new Intl.DateTimeFormat(undefined, {
    weekday: "long",
    month: "long",
    day: "numeric",
    timeZone: session.tz ?? undefined,
  }).format(now);
  // apps and menus are found with the menu search of the top bar (Ctrl+K)
  return (
    <div className="md-home">
      <div className="md-home-head">
        <p className="md-home-date">{date}</p>
        <h1>
          {greeting(now.getHours())}, {session.name.split(" ")[0]}
        </h1>
      </div>
      <div className="md-home-deck">
        <nav className="md-app-grid md-glass" aria-label="Apps">
          {menus.map((menu) => (
            <MenuLink key={menu.id} target={menuTarget(menu)} className="md-app-tile">
              <AppIcon menu={menu} />
              <span className="md-app-name">{menu.name}</span>
            </MenuLink>
          ))}
        </nav>
        <HomePanels />
      </div>
      {!loading && menus.length === 0 ? <p className="md-empty">No apps installed yet.</p> : null}
    </div>
  );
}

// ------------------------------------------------------------------ pages

const SIDEBAR_KEY = "modora.sidebar.collapsed";
const narrow = () => window.matchMedia("(max-width: 860px)").matches;

/** Set once the first page has shown: later pages come in with the route transition. */
let entered = false;

/** The frame of every page: the top bar, the sidebar of the current app (if any), the
 * stage, the bottom bar on phones, and the room Ora's panel takes when open. A new screen
 * (`screen`: another action, or a form after a list) rises into place, as in the sample. */
function Shell({
  path,
  home = false,
  named = false,
  chat = false,
  screen,
  children,
}: {
  path: Menu[];
  home?: boolean;
  /** The page's breadcrumbs start with the app's name. */
  named?: boolean;
  /** The page is the chat itself: it fills the stage, and needs no panel. */
  chat?: boolean;
  screen: string;
  children: ReactNode;
}) {
  const app = path[0];
  const hasSidebar = Boolean(app?.children.length);
  const [collapsed, setCollapsed] = useState(() => readFlag(SIDEBAR_KEY));
  const [drawer, setDrawer] = useState(false);
  const [crumbs, setCrumbs] = useState<HTMLElement | null>(null);
  const [search, setSearch] = useState<HTMLElement | null>(null);
  const slots = useMemo(() => ({ crumbs, search }), [crumbs, search]);
  const main = useRef<HTMLElement>(null);
  const ora = useOraOpen();
  const discuss = useDiscussOpen() && !chat;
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
  useLayoutEffect(() => {
    if (!entered) {
      entered = true;
      return;
    }
    if (prefersReducedMotion() || typeof main.current?.animate !== "function") return;
    main.current.animate(
      [
        { transform: "scale(.97) translateY(10px)", opacity: 0.4 },
        { transform: "none", opacity: 1 },
      ],
      { duration: 450, easing: "cubic-bezier(.2,1.1,.4,1)" },
    );
  }, [screen]);
  const classes = ["md-app"];
  if (!hasSidebar) classes.push("md-no-sidebar");
  else if (collapsed) classes.push("md-collapsed");
  if (drawer) classes.push("md-drawer-open");
  const active = path[path.length - 1]?.id;
  return (
    <ShellSlotsContext.Provider value={slots}>
      <div className={classes.join(" ")} data-ora={ora || discuss ? "" : undefined}>
        <Topbar
          path={path}
          named={named}
          wide={chat}
          onToggleSidebar={hasSidebar ? toggleSidebar : undefined}
          crumbsRef={setCrumbs}
          searchRef={setSearch}
        />
        {app && hasSidebar ? <Sidebar app={app} active={active} onPick={() => setDrawer(false)} /> : null}
        {drawer ? <div className="md-shell-scrim" aria-hidden="true" onClick={() => setDrawer(false)} /> : null}
        <main ref={main} className={cx("md-main", home && "md-home-main", chat && "md-fill-main")}>
          {children}
        </main>
        {app && hasSidebar ? <BottomBar app={app} active={active} onMenu={() => setDrawer(true)} /> : null}
        <OraPanel />
        {chat ? null : <DiscussPanel />}
      </div>
    </ShellSlotsContext.Provider>
  );
}

function HomePage() {
  const menus = useMenus();
  return (
    <Shell path={[]} home screen="home">
      {menus.error ? <div className="md-error">{(menus.error as Error).message}</div> : null}
      <Home menus={menus.data ?? []} loading={menus.isPending} />
    </Shell>
  );
}

const errorText = (error: unknown) => (error instanceof Error ? error.message : String(error));

/** The actions of the address, the last one shown, the others as breadcrumbs. */
function ActionPage() {
  // the address and the history entry's ids, read together: they belong to each other
  const { pathname, search, state } = useLocation();
  const navigate = useNavigate();
  const steps = useMemo(() => parseSteps(pathname.replace(/^\/web\/?/, "")), [pathname]);
  const ids = screenIds(steps, state);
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
  const screenId = ids[ids.length - 1] ?? "";
  const memory = useMemo(() => screenMemory(screenId), [screenId]);
  const [dialog, setDialog] = useState<Action | null>(null);
  if (!steps.length) return <HomePage />; // `/web/` (an empty splat also matches `/web`)

  // the actions that stay keep their screens (`kept`, by default by their place in the trail)
  const go = (next: Step[], view?: string, kept = ids) =>
    navigate({
      to: "/web/$",
      params: { _splat: formatSteps(next) },
      search: view ? { view } : {},
      state: () => ({ trail: next.map((_, i) => kept[i] ?? newScreenId()) }),
    });
  /** The view the action of step `i` was left in, when not its first. */
  const leftIn = (i: number): string | undefined => {
    const view = screenMemory(ids[i]).get<string>("view");
    const opened = actions[i]?.data;
    return view && opened && viewTypes(opened).filter((type) => type !== "form")[0] !== view ? view : undefined;
  };
  const last = steps.length - 1;
  const step = steps[last];
  const closeDialog = () => {
    setDialog(null);
    // what the dialog did shows on the page under it
    const model = actions[last]?.data?.res_model;
    if (model) recordsChanged([model]);
  };
  const current = actions[last];
  const menuPath = findMenuPath(menus.data ?? [], steps[0].ref, actions[0]?.data?.id);

  const breadcrumbs: Breadcrumb[] = steps.slice(0, -1).flatMap((earlier, i) => {
    const crumbs: Breadcrumb[] = [
      { label: actions[i]?.data?.name ?? "…", onClick: () => go([...steps.slice(0, i), { ref: earlier.ref, id: null }], leftIn(i)) },
    ];
    if (earlier.id !== null) {
      const label = earlier.id === "new" ? "New" : (names[i]?.data ?? "…");
      crumbs.push({ label, onClick: () => go(steps.slice(0, i + 1)) });
    }
    return crumbs;
  });

  const openAction = async (next: Action | string, drill?: Drill): Promise<unknown> => {
    const resolved = typeof next === "string" ? await loadAction(next) : next;
    if (resolved.type === "url" && resolved.url) {
      if (resolved.target === "self") window.location.assign(resolved.url);
      else window.open(resolved.url, "_blank", "noopener");
      return;
    }
    if (resolved.type === "server") {
      // a button naming an action on records: it runs on the record that is open
      const id = steps[steps.length - 1].id;
      if (typeof id !== "number") return false;
      const run = await runRecordAction(resolved.id, [id]);
      if (run.state === "failed") throw new Error(runMessage(resolved.name, run));
      if (run.action) await openAction(run.action);
      return true; // it ran in place: the form reads its record again
    }
    if (resolved.type === "report" && resolved.report) {
      const ids = resolved.res_ids ?? (resolved.res_id ? [resolved.res_id] : []);
      if (ids.length) window.open(reportUrl(resolved.report, ids), "_blank", "noopener");
      return;
    }
    if (resolved.type === "close") return;
    const opened = { ref: actionRef(resolved), id: drill?.id ?? resolved.res_id ?? null };
    if (resolved.target === "new" && resolved.type === "window" && opened.ref !== step.ref) {
      setDialog(resolved);
      return;
    }
    if (!drill && opened.ref === step.ref && opened.id === step.id && typeof opened.id === "number" && resolved.res_model) {
      recordsChanged([resolved.res_model]); // the record on the screen: read it again
      return true;
    }
    if (drill && !drill.id) {
      // its list, on the records behind a number
      const id = newScreenId();
      screenMemory(id).set("drill", { conditions: drill.conditions, label: drill.label });
      go([...steps, opened], "list", [...ids, id]);
      return;
    }
    if (resolved.target === "main") go([opened], undefined, []);
    else go([...steps, opened]);
  };

  const action = current?.data;
  // a new screen: another action, or the form after the list (not the next record)
  const Screen = action?.type === "client" ? (registry.screens.get(action.tag) as ComponentType<ScreenProps> | undefined) : undefined;
  const screen = `${steps.map((s) => s.ref).join("/")}:${Screen ? "" : step.id !== null ? "form" : (search.view ?? "")}`;
  return (
    <Shell path={menuPath} screen={screen} chat={action?.tag === "discuss"} named={actions[0]?.data?.name === menuPath[0]?.name}>
      {menus.error ? <div className="md-error">{errorText(menus.error)}</div> : null}
      {studioOff() ? (
        <p className="md-notice md-studio-off" role="status">
          Screens are shown without the changes made in the studio.{" "}
          <button type="button" className="md-link" onClick={() => window.location.assign(`${window.location.pathname}?studio=on`)}>
            Show them
          </button>
        </p>
      ) : null}
      {current?.error ? (
        <div className="md-error" role="alert">
          {errorText(current.error)}
        </div>
      ) : !action ? (
        <ViewSkeleton kind={step.id !== null ? "form" : (search.view ?? "list")} />
      ) : action.type === "window" ? (
        <Suspense fallback={<ViewSkeleton kind={step.id !== null ? "form" : (search.view ?? "list")} />}>
        <ScreenMemoryContext.Provider value={memory}>
        <ActionView
          key={`${ids[last]}:${step.ref}`}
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
        </ScreenMemoryContext.Provider>
        </Suspense>
      ) : Screen ? (
        <Suspense fallback={<ViewSkeleton kind="list" />}>
          <Screen
            key={`${ids[last]}:${step.ref}`}
            action={action}
            id={typeof step.id === "number" ? step.id : null}
            query={new URLSearchParams(search.message ? { message: String(search.message) } : {})}
            onOpen={(id) => go([...steps.slice(0, -1), { ref: step.ref, id }])}
          />
        </Suspense>
      ) : (
        <div className="md-empty">This action type opens nothing here.</div>
      )}
      {dialog ? (
        <Suspense fallback={null}>
          <ActionDialog action={dialog} onClose={closeDialog} onAction={openAction} />
        </Suspense>
      ) : null}
    </Shell>
  );
}
