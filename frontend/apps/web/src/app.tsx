// SPDX-License-Identifier: Apache-2.0
/** The web client shell: login, the home screen of apps (`/web`), the sidebar of the current
 * app, the user menu, and the actions opened in turn (`/web/<action>[/<id>]…`, see
 * `@modora/core` address.ts). */

import { locale, rememberLanguage, rich, t } from "@modora/i18n";
import {
  type Action,
  type ActionOptions,
  actionRef,
  bus,
  call,
  connection,
  findMenuPath,
  firstActionMenu,
  formatSteps,
  keepTimeZone,
  loadAction,
  loadMenus,
  loadSession,
  RpcError,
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
  useSession,
  viewTypes,
  recordsChanged,
  registry,
  reportUrl,
  runMessage,
  runRecordAction,
} from "@modora/core";
import type { Breadcrumb } from "@modora/views";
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
  Fragment,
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
  Dialog,
  DownloadIcon,
  Logo,
  LogoutIcon,
  MoonIcon,
  MoreIcon,
  openSheets,
  useOpenSheet,
  Popover,
  prefersReducedMotion,
  SegmentedControl,
  SettingsIcon,
  SidebarIcon,
  SunIcon,
  usePhone,
  UserIcon,
  ViewSkeleton,
} from "@modora/ui";
import { AppIcon, Avatar } from "./avatar";
import { CompaniesLive, CompanySwitcher } from "./companies";
import { Inbox } from "./inbox";
import { ConfirmIdentity } from "./confirm-identity";
import { closeChat, DiscussButton, DiscussLive, DiscussPanel, useDiscussOpen } from "./discuss";
import { OraButton, OraPanel, setState as setOra, useOraOpen } from "./ora";
import { Login } from "./login";
import { Palette } from "./palette";
import { MenuLink, newScreenId, isPage, routeOf, screenIds } from "./trail";
import { GLASSES, THEMES, useNight, usePreferences } from "./preferences";
import { applyGlass, applyTheme, readFlag, writeFlag } from "./theme";
import { AppNotices, Unreachable } from "./notices";
import { keepDevice } from "./push";
import { startApp, useInstall, useOnline } from "./pwa";
import { HowToInstall, You } from "./you";

interface ActionSearch {
  /** The view type of the last action, when not its first one. */
  view?: string;
  /** The message a room is opened at. */
  message?: number;
  /** The room is opened to call in it (`meet`: without ringing). */
  call?: string;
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
    call: search.call ? String(search.call) : undefined,
  }),
  component: ActionPage,
});
const router = createRouter({ routeTree: rootRoute.addChildren([homeRoute, actionRoute]) });

declare module "@tanstack/react-router" {
  interface Register {
    router: typeof router;
  }
}

startApp((url) => {
  const { pathname, searchParams } = new URL(url, window.location.origin);
  // what waits for an approval is in Ora's panel, on whatever screen the user is
  if (searchParams.get("ora") === "open") setOra({ open: true });
  else void router.navigate({ to: pathname, search: Object.fromEntries(searchParams) } as never);
});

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
  const [unreachable, setUnreachable] = useState(false);
  const start = useCallback(async (info: SessionInfo | null) => {
    if (info && rememberLanguage(info.lang)) return window.location.reload(); // in the language of the user
    if (info) {
      rememberScreensOf(`${connection.database ?? ""}:${info.uid}`);
      applyTheme(info.theme ?? "system");
      applyGlass(info.glass ?? "clear");
      [info] = await Promise.all([keepTimeZone(info), loadAssets(info)]);
    }
    setSession(info);
    if (info) keepDevice(info).catch(() => undefined); // it is tried again at the next start
  }, []);
  const refresh = useCallback(async () => {
    const info = await loadSession();
    if (info && rememberLanguage(info.lang)) return window.location.reload();
    if (info) {
      applyTheme(info.theme ?? "system");
      applyGlass(info.glass ?? "clear");
    }
    setSession(info);
  }, []);
  const begin = useCallback(() => {
    setUnreachable(false);
    // an answer that is an error leads to the login page; no answer does not sign anybody out
    loadSession().then(start, (error) => (error instanceof RpcError && error.status < 500 ? setSession(null) : setUnreachable(true)));
  }, [start]);
  useEffect(begin, [begin]);
  const online = useOnline();
  useEffect(() => {
    if (!unreachable) return;
    if (!online) return;
    const timer = setTimeout(begin, 5_000); // the server may be starting
    return () => clearTimeout(timer);
  }, [unreachable, online, begin]);
  const onLoginPage = window.location.pathname === "/web/login";
  const linkToken = onLoginPage && new URLSearchParams(window.location.search).has("token");
  if (unreachable) return <Unreachable onRetry={begin} />;
  if (session === undefined) return <div className="md-loading">{t("Loading…")}</div>;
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
  if (new URLSearchParams(window.location.search).get("ora") === "open") {
    setOra({ open: true }); // a notification opened Modora
    window.history.replaceState(null, "", window.location.pathname);
  }
  if (onLoginPage) window.history.replaceState(null, "", "/web");
  return (
    <SessionProvider value={session} refresh={refresh}>
      <DiscussLive onOpen={openRoom} />
      <ConfirmIdentity />
      <BackClosesSheets />
      <AppNotices />
      <CompaniesLive />
      <RouterProvider router={router} context={{}} />
    </SessionProvider>
  );
}

/** While a sheet is open on a phone, the browser's back closes it and stays on the page.
 *
 * Back can only be answered while it stays within this document: on the page it was opened with,
 * the first sheet puts the page into the history once more, and going back past that second
 * entry goes on to the page before it. */
function BackClosesSheets() {
  useEffect(() => {
    const { history } = router;
    const first = history.location.state.__TSR_index;
    let repeated = false;
    const unsubscribe = history.subscribe(({ location, action }) => {
      if (action.type !== "BACK" || !repeated || location.state.__TSR_index !== first) return;
      repeated = false;
      window.history.back();
    });
    let release: (() => void) | undefined;
    const follow = () => {
      if (!openSheets.count()) {
        release?.();
        release = undefined;
      } else {
        const { href, state } = history.location;
        if (state.__TSR_index === first) {
          repeated = true;
          history.push(href, { ...state, repeats: state.repeats ?? state.__TSR_key });
        }
        release ??= history.block({
          enableBeforeUnload: false,
          blockerFn: ({ action }) => {
            if (action !== "BACK" || !openSheets.count()) return false;
            openSheets.closeTop();
            return true;
          },
        });
      }
    };
    follow();
    const stop = openSheets.subscribe(follow);
    return () => {
      stop();
      unsubscribe();
      release?.();
    };
  }, []);
  return null;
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
    <aside className="md-sidebar md-glass" aria-label={t("{app} menu", { app: app.name })}>
      <MenuLink target={menuTarget(app)} className="md-sidebar-head" onClick={onPick}>
        <AppIcon menu={app} size="sm" />
        <span className="md-sidebar-title">{app.name}</span>
      </MenuLink>
      <nav className="md-sidenav" aria-label={t("Menu")}>
        <SideItems menus={app.children} active={active} onPick={onPick} />
      </nav>
      <div className="md-sidebar-foot">
        <Logo size={18} />
        <span>{t("Modora")}</span>
        {studio && !studioOff() ? (
          <MenuLink target="arrange-menus" className="md-icon-button md-customize" aria-label={t("Arrange the menus")} title={t("Arrange the menus")} onClick={onPick}>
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

/** Every menu of the app, and the way to the others, in a sheet from the bottom. */
function MenuSheet({ app, active, open, onOpenChange }: { app?: Menu; active?: number; open: boolean; onOpenChange: (open: boolean) => void }) {
  const { studio } = useSession();
  const close = () => onOpenChange(false);
  return (
    <Dialog variant="bottom" className="md-menus" open={open} onOpenChange={onOpenChange} title={app?.name ?? t("Menu")}>
      {app?.children.length ? (
        <nav className="md-sidenav" aria-label={t("Menu")}>
          <SideItems menus={app.children} active={active} onPick={close} />
        </nav>
      ) : null}
      <div className="md-menus-foot">
        <Link to="/web" className="md-sidenav-link" onClick={close}>
          <AppsIcon /> {t("All apps")}
        </Link>
        {app && studio && !studioOff() ? (
          <MenuLink target="arrange-menus" className="md-sidenav-link" onClick={close}>
            <SettingsIcon /> {t("Arrange the menus")}
          </MenuLink>
        ) : null}
      </div>
    </Dialog>
  );
}

/** Phones: the app's first menus in a bar at the bottom, and the button for all of them. What
 * the page puts into `actionsRef` (the actions of a record, or of the chosen ones) takes the
 * place of the menus; their button stays. */
function PhoneBar({ app, active, actionsRef }: { app?: Menu; active?: number; actionsRef: (element: HTMLElement | null) => void }) {
  const [menus, setMenus] = useState(false);
  const shown = (app?.children ?? []).filter((menu) => menuTarget(menu) && !menu.children.length).slice(0, 3);
  return (
    <>
      <nav className="md-bottombar md-phonebar md-glass md-capsule" aria-label={t("Sections")}>
        <div className="md-phonebar-actions" ref={actionsRef} />
        {shown.map((menu) => (
          <MenuLink key={menu.id} target={menuTarget(menu)} className="md-bottombar-link" aria-current={holds(menu, active) ? "page" : undefined}>
            <span>{menu.name}</span>
          </MenuLink>
        ))}
        <button type="button" className="md-icon-button md-phonebar-menu" aria-label={t("Menu")} aria-haspopup="dialog" aria-expanded={menus} onClick={() => setMenus(true)}>
          <SidebarIcon />
        </button>
      </nav>
      <MenuSheet app={app} active={active} open={menus} onOpenChange={setMenus} />
    </>
  );
}

/** Narrow screens: the app's first menus in a bar at the bottom; "Menu" opens the whole sidebar. */
function BottomBar({ app, active, onMenu }: { app: Menu; active?: number; onMenu: () => void }) {
  const entries = app.children.filter((menu) => menuTarget(menu));
  const many = entries.length > 3 || entries.some((menu) => menu.children.length > 0);
  const shown = many ? entries.filter((menu) => !menu.children.length).slice(0, 3) : entries;
  return (
    <nav className="md-bottombar md-glass md-capsule" aria-label={t("Sections")}>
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
          <MoreIcon /> {t("Menu")}
        </button>
      ) : null}
    </nav>
  );
}

// ------------------------------------------------------------------ top bar

/** The sun by day, the moon by night: one click turns to the other. */
function ThemeButton() {
  const night = useNight();
  const { setTheme } = usePreferences();
  const label = night ? t("Switch to light") : t("Switch to dark");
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
  const install = useInstall();
  const [how, setHow] = useState<"ios" | "mac" | null>(null);
  const { setTheme, setGlass } = usePreferences();
  const [open, setOpen] = useState(false);
  const [profile, setProfile] = useState(false);
  return (
    <>
      <Popover
        label={t("User menu")}
        align="end"
        className="md-user-pop"
        open={open}
        onOpenChange={setOpen}
        trigger={
          <button type="button" className="md-user" aria-expanded={open}>
            <Avatar name={session.name} />
            {/* the name says what the button is for (WCAG 2.5.3) */}
            <span className="md-visually-hidden">
              {rich("User menu: {session}", { session: <span className="md-user-name">{session.name}</span> })}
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
          <span aria-hidden="true">{t("Theme")}</span>
          <SegmentedControl
            size="sm"
            label={t("Theme")}
            value={session.theme ?? "system"}
            options={THEMES}
            onChange={(value) => setTheme(value)}
          />
        </div>
        <div className="md-user-choice">
          <span aria-hidden="true">{t("Glass")}</span>
          <SegmentedControl
            size="sm"
            label={t("Glass")}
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
            <UserIcon /> {t("My profile")}
          </button>
          {install ? (
            <button
              type="button"
              className="md-user-link"
              onClick={() => {
                setOpen(false);
                if (typeof install === "string") setHow(install);
                else install();
              }}
            >
              <DownloadIcon /> {t("Install the app")}
            </button>
          ) : null}
          <button
            type="button"
            className="md-user-link"
            onClick={async () => {
              await logout();
              window.location.assign("/web");
            }}
          >
            <LogoutIcon /> {t("Log out")}
          </button>
        </div>
      </Popover>
      {how ? <HowToInstall on={how} onClose={() => setHow(null)} /> : null}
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
  const phone = usePhone();
  // one capsule on a phone, two with the page's search between them on wider screens
  const Line = phone ? "div" : Fragment;
  const capsule = phone ? "" : " md-glass md-capsule";
  return (
    <header className="md-navbar">
      <Line {...(phone ? { className: "md-topline md-glass md-capsule" } : {})}>
      <div className={`md-where${capsule}`}>
        {onToggleSidebar ? (
          <button
            type="button"
            className="md-icon-button md-sidebar-toggle"
            aria-label={t("Toggle sidebar")}
            title={t("Toggle sidebar")}
            onClick={onToggleSidebar}
          >
            <SidebarIcon />
          </button>
        ) : null}
        <Link to="/web" className="md-icon-button md-apps" aria-label={t("Apps")} title={t("All apps")}>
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
              <Logo size={22} /> {t("Modora")}
            </span>
          )}
          <span className="md-trail-slot" ref={crumbsRef} />
        </div>
      </div>
      {phone ? null : <div className="md-navbar-search" ref={searchRef} />}
      <div className={`md-navbar-tools${capsule}`}>
        {phone ? null : <CompanySwitcher />}
        <Palette menus={menus.data ?? NO_MENUS} />
        {phone ? (
          <You inChat={wide} />
        ) : (
          <>
            <OraButton />
            <DiscussButton here={wide} />
            <ThemeButton />
            {hasMail ? <Inbox /> : null}
            <UserMenu />
          </>
        )}
      </div>
      </Line>
      {phone ? <div className="md-navbar-search" ref={searchRef} /> : null}
    </header>
  );
}

// ------------------------------------------------------------------ home

function greeting(hour: number): string {
  if (hour < 5) return t("Good evening");
  if (hour < 12) return t("Good morning");
  if (hour < 18) return t("Good afternoon");
  return t("Good evening");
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
  const date = new Intl.DateTimeFormat(locale(), {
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
          {t("{greeting}, {name}", { greeting: greeting(now.getHours()), name: session.name.split(" ")[0] })}
        </h1>
      </div>
      <div className="md-home-deck">
        <nav className="md-app-grid md-glass" aria-label={t("Apps")}>
          {menus.map((menu) => (
            <MenuLink key={menu.id} target={menuTarget(menu)} className="md-app-tile">
              <AppIcon menu={menu} />
              <span className="md-app-name">{menu.name}</span>
            </MenuLink>
          ))}
        </nav>
        <HomePanels />
      </div>
      {!loading && menus.length === 0 ? <p className="md-empty">{t("No apps installed yet.")}</p> : null}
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
  const [actions, setActions] = useState<HTMLElement | null>(null);
  const slots = useMemo(() => ({ crumbs, search, actions }), [crumbs, search, actions]);
  const phone = usePhone();
  const main = useRef<HTMLElement>(null);
  const ora = useOraOpen();
  const discuss = useDiscussOpen() && !chat;
  // on a phone these fill the screen, and back closes them
  useOpenSheet(phone && ora, () => setOra({ open: false }));
  useOpenSheet(phone && discuss, () => closeChat());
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
        {app && hasSidebar && !phone ? <Sidebar app={app} active={active} onPick={() => setDrawer(false)} /> : null}
        {drawer ? <div className="md-shell-scrim" aria-hidden="true" onClick={() => setDrawer(false)} /> : null}
        <main ref={main} className={cx("md-main", home && "md-home-main", chat && "md-fill-main")}>
          {children}
        </main>
        {phone && !home ? (
          <PhoneBar app={app} active={active} actionsRef={setActions} />
        ) : app && hasSidebar ? (
          <BottomBar app={app} active={active} onMenu={() => setDrawer(true)} />
        ) : null}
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
      const label = earlier.id === "new" ? t("New") : (names[i]?.data ?? "…");
      crumbs.push({ label, onClick: () => go(steps.slice(0, i + 1)) });
    }
    return crumbs;
  });

  const openAction = async (next: Action | string, options: ActionOptions = {}): Promise<unknown> => {
    // the record it is asked from: the open one, a row of the list, the one in a dialog
    const { from } = options;
    const here = typeof step.id === "number" ? step.id : null;
    const activeId = from?.id ?? here;
    const resolved = typeof next === "string" ? await loadAction(next, activeId) : next;
    if (resolved.type === "url" && resolved.url) {
      // a page of the client opens in place, so a call goes on; the one that is open loads again
      if (resolved.target === "self" && isPage(resolved.url) && resolved.url !== window.location.pathname) void navigate(routeOf(resolved.url));
      else if (resolved.target === "self") window.location.assign(resolved.url);
      else window.open(resolved.url, "_blank", "noopener");
      return;
    }
    if (resolved.type === "server") {
      // a button naming an action on records: it runs on the record that is open
      if (activeId === null) return false;
      const run = await runRecordAction(resolved.id, [activeId]);
      if (run.state === "failed") throw new Error(runMessage(resolved.name, run));
      if (run.action) await openAction(run.action, { from });
      return true; // it ran in place: the form reads its record again
    }
    if (resolved.type === "report" && resolved.report) {
      const ids = resolved.res_ids ?? (resolved.res_id ? [resolved.res_id] : activeId !== null ? [activeId] : []);
      if (ids.length) window.open(reportUrl(resolved.report, ids), "_blank", "noopener");
      return;
    }
    if (resolved.type === "close") return;
    const opened = { ref: actionRef(resolved), id: options.id ?? resolved.res_id ?? null };
    // the trail goes through the record it is opened from
    const model = actions[last]?.data?.res_model;
    const through: Step[] =
      !from || (from.model === model && from.id === here) ? steps
      : from.model === model && here === null ? [...steps.slice(0, -1), { ref: step.ref, id: from.id }]
      : [...steps, { ref: `model-${from.model}`, id: from.id }];
    if (resolved.target === "new" && resolved.type === "window" && opened.ref !== step.ref) {
      setDialog(resolved);
      return;
    }
    if (!options.conditions && !options.id && opened.ref === step.ref && opened.id === step.id && typeof opened.id === "number" && resolved.res_model) {
      recordsChanged([resolved.res_model]); // the record on the screen: read it again
      return true;
    }
    if (options.conditions) {
      // its list, on the records behind a number
      const id = newScreenId();
      screenMemory(id).set("drill", { conditions: options.conditions, label: options.label ?? "" });
      go([...steps, opened], "list", [...ids, id]);
      return;
    }
    if (resolved.target === "main") go([opened], undefined, []);
    else go([...through, opened]);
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
          {t("Screens are shown without the changes made in the studio.")} {<button type="button" className="md-link" onClick={() => window.location.assign(`${window.location.pathname}?studio=on`)}>
            {t("Show them")}
          </button>}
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
            query={new URLSearchParams({ ...(search.message ? { message: String(search.message) } : {}), ...(search.call ? { call: search.call } : {}) })}
            onOpen={(id) => go([...steps.slice(0, -1), { ref: step.ref, id }])}
          />
        </Suspense>
      ) : (
        <div className="md-empty">{t("This action type opens nothing here.")}</div>
      )}
      {dialog ? (
        <Suspense fallback={null}>
          <ActionDialog action={dialog} onClose={closeDialog} onAction={openAction} />
        </Suspense>
      ) : null}
    </Shell>
  );
}
