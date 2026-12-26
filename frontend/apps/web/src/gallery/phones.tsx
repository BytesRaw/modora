// SPDX-License-Identifier: Apache-2.0
/**
 * The main screens as they look on a phone (PLAN P21.1, ARCHITECTURE §10.2), before they are
 * built: drawn with the client's tokens and icons and made-up data, nothing on them works. Served
 * by `pnpm dev` at `/web/static/web/dist/phones.html#<screen>` (`?theme=dark`), not built. The
 * pictures are taken by `e2e-gallery/phones.spec.ts`. The page goes once P21 is done.
 */
import "@modora/ui/src/styles/index.css";
import "@modora/ui/src/styles/phones.css";
import {
  AppsIcon, applyTheme, Avatar, BuildingIcon, CalendarIcon, ChatIcon, CheckIcon, ChevronDownIcon, ChevronLeftIcon, ChevronRightIcon, ClipIcon, CloseIcon,
  CountBadge, FilterIcon, HashIcon, KanbanIcon, ListIcon, LogoutIcon, MailIcon, MoreIcon, Orb, PhoneIcon, PivotIcon, PlusIcon, SearchIcon, SidebarIcon,
  SparkIcon, StatusPill, type Theme, type Tone, UserIcon, UsersIcon, BellIcon, Wallpaper,
} from "@modora/ui";
import { type CSSProperties, type ReactNode, StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

const Tool = ({ label, children, className = "" }: { label: string; children: ReactNode; className?: string }) => (
  <button type="button" className={`ph-tool ${className}`} aria-label={label}>
    {children}
  </button>
);

/** The top bar: back (or the apps), the title with all the room there is, search, and the user
 * with what waits for them. */
const Top = ({ title, back, children }: { title: string; back?: boolean; children?: ReactNode }) => (
  <header className="ph-top md-glass md-capsule">
    <Tool label={back ? "Back" : "Apps"}>{back ? <ChevronLeftIcon /> : <AppsIcon />}</Tool>
    <h1>{title}</h1>
    {children ?? (
      <>
        <Tool label="Search everything">
          <SearchIcon />
        </Tool>
        <Tool label="You: 8 new">
          <Avatar name="Dana Usher" size={34} />
          <CountBadge count={8} className="ph-badge" />
        </Tool>
      </>
    )}
  </header>
);

/** The bar at the bottom of an app's screens: its first menus, and all of them. */
const Menus = ({ items, active }: { items: string[]; active: string }) => (
  <nav className="ph-bottom md-glass md-capsule" aria-label="Sections">
    {items.map((item) => (
      <button key={item} type="button" aria-current={item === active ? "page" : undefined}>
        {item}
      </button>
    ))}
    <Tool label="All menus">
      <SidebarIcon />
    </Tool>
  </nav>
);
const crm = <Menus items={["Overview", "My deals", "All deals"]} active="All deals" />;

/** The bar at the bottom of a record: the menus, what else can be done, and the main action. */
const Actions = ({ children }: { children: ReactNode }) => (
  <div className="ph-bottom ph-actions md-glass md-capsule" role="toolbar" aria-label="Actions">
    {children}
  </div>
);

const Sheet = ({ title, children }: { title: string; children: ReactNode }) => (
  <>
    <div className="ph-scrim" />
    <div className="ph-sheet" role="dialog" aria-label={title}>
      <span className="ph-grip" aria-hidden="true" />
      <div className="ph-sheet-head">
        <h2>{title}</h2>
        <Tool label="Close">
          <CloseIcon />
        </Tool>
      </div>
      {children}
    </div>
  </>
);

const Row = ({ icon, label, end, checked, danger }: { icon?: ReactNode; label: string; end?: ReactNode; checked?: boolean; danger?: boolean }) => (
  <button type="button" className="ph-row" aria-pressed={checked} data-danger={danger || undefined}>
    {icon}
    <span>{label}</span>
    {end}
    {checked ? <CheckIcon /> : null}
  </button>
);

/** The search of the records and its filters. */
const Search = ({ facet }: { facet: string }) => (
  <div className="ph-search md-glass md-capsule">
    <SearchIcon />
    <span className="ph-facet">
      {facet}
      <CloseIcon size={14} />
    </span>
    <Tool label="Filters and grouping">
      <FilterIcon />
    </Tool>
  </div>
);

/** One line over the records: how they are shown, how many, what else, and a new one. */
const Control = ({ view, icon, count, plain }: { view: string; icon: ReactNode; count?: string; plain?: boolean }) => (
  <div className="ph-control">
    <button type="button" className="ph-chip">
      {icon} {view} <ChevronDownIcon size={16} />
    </button>
    <span className="ph-count">{count}</span>
    <Tool label="More">
      <MoreIcon />
    </Tool>
    {plain ? null : (
      <button type="button" className="ph-main ph-round" aria-label="New">
        <PlusIcon />
      </button>
    )}
  </div>
);

const DEALS: [string, string, string, Tone, string, string][] = [
  ["Cold storage", "Bluefin Logistics", "Qualified", "blue", "27,500.00", "Feb 22, 2027"],
  ["Forecast models", "Dune Analytics", "Proposal", "violet", "30,000.00", "Jan 28, 2027"],
  ["Fleet tablets", "Bluefin Logistics", "Qualified", "blue", "13,600.00", "Feb 7, 2027"],
  ["Quarry sensors", "Cedar & Stone", "Proposal", "violet", "22,800.00", "Jan 13, 2027"],
  ["Second warehouse", "Bluefin Logistics", "Negotiation", "amber", "42,000.00", "Jan 9, 2027"],
  ["Data audit", "Dune Analytics", "New", "grey", "8,800.00", "Feb 17, 2027"],
];
const Deals = ({ chosen }: { chosen?: number[] }) => (
  <ul className="ph-cards">
    {DEALS.map(([name, who, stage, tone, value, date], i) => (
      <li key={name} data-chosen={chosen?.includes(i) || undefined}>
        {chosen ? <span className="ph-mark">{chosen.includes(i) ? <CheckIcon size={16} /> : null}</span> : null}
        <div>
          <p>
            <strong>{name}</strong>
            <StatusPill label={stage} tone={tone} />
          </p>
          <p>{who}</p>
          <p>
            <span className="md-num">{value}</span>
            <span>{date}</span>
          </p>
        </div>
      </li>
    ))}
  </ul>
);

const Field = ({ label, value, type, end }: { label: string; value: string; type?: string; end?: ReactNode }) => (
  <div className="ph-field" data-focus={type}>
    <span>{label}</span>
    <div>
      {value}
      {type ? <i /> : null}
      {end}
    </div>
  </div>
);

const Record = ({ children }: { children?: ReactNode }) => (
  <>
    <Top title="Cold storage" back />
    <main className="ph-paper">
      <div className="ph-line">
        <button type="button" className="ph-chip">
          <StatusPill label="Qualified" tone="blue" /> <ChevronDownIcon size={16} />
        </button>
        <span className="ph-count">2 of 9</span>
        <Tool label="Previous">
          <ChevronLeftIcon />
        </Tool>
        <Tool label="Next">
          <ChevronRightIcon />
        </Tool>
      </div>
      <div className="ph-links">
        <button type="button">
          <CalendarIcon /> <b>2</b> Meetings
        </button>
        <button type="button">
          <ChatIcon /> <b>5</b> Messages
        </button>
      </div>
      <Field label="Deal" value="Cold storage" />
      <Field label="Organization" value="Bluefin Logistics" end={<ChevronRightIcon size={18} />} />
      <Field label="Contact" value="Alice Martin" end={<ChevronRightIcon size={18} />} />
      <Field label="Phone" value="+1 555 0147" end={<PhoneIcon size={18} />} />
      <Field label="Email" value="alice@bluefin.example" end={<MailIcon size={18} />} />
      <Field label="Value" value="27,500.00" />
      <Field label="Expected close" value="Feb 22, 2027" end={<CalendarIcon size={18} />} />
    </main>
    {children}
  </>
);

const Keys = () => (
  <div className="ph-keys" aria-hidden="true">
    {["1", "2", "3", "4", "5", "6", "7", "8", "9", ".", "0", "⌫"].map((key) => (
      <span key={key}>{key}</span>
    ))}
  </div>
);

const HOURS = ["8:00", "9:00", "10:00", "11:00", "12:00", "13:00", "14:00", "15:00", "16:00", "17:00"];
const Meeting = ({ at, long, title, hue }: { at: number; long: number; title: string; hue: number }) => (
  <button type="button" className="ph-meeting" style={{ "--at": at, "--long": long, "--hue": `var(--md-chart-${hue})` } as CSSProperties}>
    <b>{title}</b>
  </button>
);

const APPS: [string, number, ReactNode][] = [
  ["Discuss", 5, <ChatIcon key="i" size={30} />],
  ["CRM", 60, <FilterIcon key="i" size={30} />],
  ["Contacts", 300, <UsersIcon key="i" size={30} />],
  ["Calendar", 265, <CalendarIcon key="i" size={30} />],
  ["AI", 310, <SparkIcon key="i" size={30} />],
];

const SCREENS: Record<string, () => ReactNode> = {
  home: () => (
    <>
      <Top title="Modora" />
      <div className="ph-hello">
        <p>Saturday, December 26</p>
        <h2>Good morning, Dana</h2>
      </div>
      <nav className="ph-apps md-glass" aria-label="Apps">
        {APPS.map(([name, hue, icon]) => (
          <button key={name} type="button">
            <span className="md-app-icon" style={{ "--md-app-hue": hue } as CSSProperties}>
              {icon}
            </span>
            {name}
          </button>
        ))}
      </nav>
    </>
  ),
  you: () => (
    <>
      {SCREENS.list()}
      <Sheet title="Dana Usher">
        <Row icon={<BellIcon />} label="Inbox" end={<CountBadge count={6} />} />
        <Row icon={<ChatIcon />} label="Chat" end={<CountBadge count={2} />} />
        <Row icon={<Orb size={22} />} label="Ask Ora" />
        <Row icon={<BuildingIcon />} label="Company" end={<small>Bluefin Logistics</small>} />
        <Row icon={<UserIcon />} label="Profile and settings" />
        <div className="ph-choice" role="group" aria-label="Theme">
          <button type="button" aria-pressed="true">
            System
          </button>
          <button type="button">Light</button>
          <button type="button">Dark</button>
        </div>
        <Row icon={<LogoutIcon />} label="Sign out" />
      </Sheet>
    </>
  ),
  menus: () => (
    <>
      {SCREENS.list()}
      <Sheet title="CRM">
        <Row label="Overview" />
        <Row label="My deals" />
        <Row label="All deals" checked />
        <h3>Reports</h3>
        <Row label="Forecast" />
        <Row label="Forecast week by week" />
        <Row label="Funnel" />
        <Row label="Win rate" />
        <hr />
        <Row icon={<AppsIcon />} label="All apps" />
      </Sheet>
    </>
  ),
  list: () => (
    <>
      <Top title="All deals" />
      <Search facet="Open" />
      <main className="ph-paper">
        <Control view="List" icon={<ListIcon />} count="9 deals" />
        <Deals />
      </main>
      {crm}
    </>
  ),
  filters: () => (
    <>
      {SCREENS.list()}
      <Sheet title="Filters and grouping">
        <Row label="My deals" />
        <Row label="Unassigned" />
        <Row label="Open" checked />
        <Row label="Closing this month" />
        <Row label="Custom filter…" />
        <h3>Group by</h3>
        <Row label="Stage" />
        <Row label="Owner" />
        <div className="ph-sheet-end">
          <button type="button" className="ph-main">
            Show 9 deals
          </button>
        </div>
      </Sheet>
    </>
  ),
  choosing: () => (
    <>
      <Top title="2 chosen" back>
        <button type="button" className="ph-text">
          All 9
        </button>
      </Top>
      <Search facet="Open" />
      <main className="ph-paper">
        <Deals chosen={[0, 2]} />
      </main>
      <Actions>
        <Tool label="More">
          <MoreIcon />
        </Tool>
        <button type="button" className="ph-text">
          Edit
        </button>
        <button type="button" className="ph-main">
          Won
        </button>
      </Actions>
    </>
  ),
  board: () => (
    <>
      <Top title="All deals" />
      <Search facet="Open" />
      <main className="ph-paper">
        <Control view="Board" icon={<KanbanIcon />} count="4 stages" />
        <div className="ph-columns" role="tablist" aria-label="Stages">
          {[["New", 4], ["Qualified", 2], ["Proposal", 2], ["Negotiation", 1]].map(([name, count]) => (
            <button key={name} type="button" role="tab" aria-selected={name === "Qualified"}>
              {name} <b>{count}</b>
            </button>
          ))}
        </div>
        <p className="ph-totals">
          <span>41,100 in 2 deals</span>
          <span>Weighted 10,275</span>
        </p>
        {[DEALS[0], DEALS[2]].map(([name, who, , , value, date]) => (
          <article key={name} className="ph-card">
            <p>
              <strong>{name}</strong>
              <Tool label={`Move ${name}`}>
                <MoreIcon />
              </Tool>
            </p>
            <p>{who}</p>
            <p>
              <span className="md-num">{value}</span>
              <span>{date}</span>
            </p>
          </article>
        ))}
      </main>
      {crm}
    </>
  ),
  move: () => (
    <>
      {SCREENS.board()}
      <Sheet title="Cold storage">
        <Row label="Open" />
        <h3>Move to</h3>
        <Row label="New" />
        <Row label="Qualified" checked />
        <Row label="Proposal" />
        <Row label="Negotiation" />
        <Row label="Won" />
        <Row label="Lost" />
      </Sheet>
    </>
  ),
  record: () => (
    <Record>
      <Actions>
        <Tool label="All menus">
          <SidebarIcon />
        </Tool>
        <Tool label="More actions">
          <MoreIcon />
        </Tool>
        <button type="button" className="ph-main">
          Won
        </button>
      </Actions>
    </Record>
  ),
  more: () => (
    <>
      {SCREENS.record()}
      <Sheet title="More actions">
        <Row label="Lost" />
        <Row label="Log a contact" />
        <Row label="Discuss" />
        <Row label="Duplicate" />
        <Row label="Print" />
        <Row label="Delete" danger />
      </Sheet>
    </>
  ),
  editing: () => (
    <>
      <Top title="Cold storage" back />
      <main className="ph-paper">
        <Field label="Email" value="alice@bluefin.example" />
        <Field label="Value" value="29,000" type="decimal" />
        <Field label="Expected close" value="Feb 22, 2027" end={<CalendarIcon size={18} />} />
        <Field label="Owner" value="Dana Usher" end={<ChevronRightIcon size={18} />} />
      </main>
      <div className="ph-typing">
        <Actions>
          <button type="button" className="ph-text">
            Discard
          </button>
          <button type="button" className="ph-main">
            Save
          </button>
        </Actions>
        <Keys />
      </div>
    </>
  ),
  calendar: () => (
    <>
      <Top title="December 2026" />
      <Search facet="Not cancelled" />
      <main className="ph-paper">
        <Control view="Day" icon={<CalendarIcon />} count="Today" />
        <div className="ph-week" role="tablist" aria-label="Days">
          {["S 20", "M 21", "T 22", "W 23", "T 24", "F 25", "S 26"].map((day) => (
            <button key={day} type="button" role="tab" aria-selected={day === "T 22"}>
              {day.split(" ")[0]}
              <b>{day.split(" ")[1]}</b>
              <i data-none={["S 20", "F 25"].includes(day) || undefined} />
            </button>
          ))}
        </div>
        <div className="ph-day">
          {HOURS.map((hour) => (
            <span key={hour}>{hour}</span>
          ))}
          <Meeting at={1} long={1} title="Team meeting" hue={2} />
          <Meeting at={2.5} long={1.5} title="Demo at Bluefin Logistics" hue={1} />
          <Meeting at={6} long={1} title="Call with Alice Martin" hue={3} />
        </div>
      </main>
      <Menus items={["My events", "Everyone"]} active="My events" />
    </>
  ),
  agenda: () => (
    <>
      <Top title="December 2026" />
      <Search facet="Not cancelled" />
      <main className="ph-paper">
        <Control view="Agenda" icon={<ListIcon />} count="Today" />
        {[
          ["Tuesday, December 22", [["9:00", "Team meeting", 2], ["10:30", "Demo at Bluefin Logistics", 1], ["14:00", "Call with Alice Martin", 3]]],
          ["Wednesday, December 23", [["11:00", "Offer review", 2]]],
          ["Thursday, December 24", [["All day", "Trade fair", 4]]],
          ["Monday, December 28", [["9:00", "Team meeting", 2]]],
        ].map(([day, meetings]) => (
          <section key={day as string} className="ph-agenda">
            <h2>{day as string}</h2>
            {(meetings as [string, string, number][]).map(([at, title, hue]) => (
              <button key={title} type="button" className="ph-row">
                <small>{at}</small>
                <i style={{ "--hue": `var(--md-chart-${hue})` } as CSSProperties} />
                <span>{title}</span>
              </button>
            ))}
          </section>
        ))}
      </main>
      <Menus items={["My events", "Everyone"]} active="My events" />
    </>
  ),
  pivot: () => (
    <>
      <Top title="All deals" />
      <Search facet="Open" />
      <main className="ph-paper">
        <Control view="Pivot" icon={<PivotIcon />} count="Value" plain />
        <p className="ph-totals">
          <span>Owner by stage</span>
          <button type="button" className="ph-text">
            Change
          </button>
        </p>
        <div className="ph-table" role="region" aria-label="Value by owner and stage" tabIndex={0}>
          <table>
            <thead>
              <tr>
                <th>Owner</th>
                <th>New</th>
                <th>Qualified</th>
                <th>Proposal</th>
                <th>Total</th>
              </tr>
            </thead>
            <tbody>
              {[["Total", "25,200", "41,100", "52,800", "161,100"], ["Administrator", "16,400", "13,600", "22,800", "94,800"], ["Dana Usher", "8,800", "27,500", "30,000", "66,300"]].map(
                ([who, ...values]) => (
                  <tr key={who}>
                    <th>{who}</th>
                    {values.map((value) => (
                      <td key={value}>{value}</td>
                    ))}
                  </tr>
                ),
              )}
            </tbody>
          </table>
        </div>
        <p className="ph-hint">Columns 1–2 of 4 · swipe for more</p>
      </main>
      {crm}
    </>
  ),
  dashboard: () => (
    <>
      <Top title="Overview" />
      <div className="ph-tiles">
        {[["Won this month", "5,400", "−71.7%"], ["Win rate", "44.4%", "+3.7%"], ["Weighted pipeline", "70,695", ""], ["Stale deals", "3", ""]].map(([name, value, change]) => (
          <button key={name} type="button" className="ph-tile">
            <span>{name}</span>
            <b>{value}</b>
            {change ? <small data-down={change.startsWith("−") || undefined}>{change}</small> : null}
          </button>
        ))}
        <section className="ph-tile ph-wide">
          <span>Forecast</span>
          <div className="ph-bars">
            {[["Jan", 78], ["Feb", 52], ["Mar", 30], ["Apr", 18]].map(([month, size]) => (
              <div key={month}>
                <i style={{ height: `${size}%` }} />
                {month}
              </div>
            ))}
          </div>
        </section>
        <section className="ph-tile ph-wide">
          <span>Closing next</span>
          {DEALS.slice(3, 5).map(([name, , , , value]) => (
            <p key={name}>
              {name} <span className="md-num">{value}</span>
            </p>
          ))}
        </section>
      </div>
      <Menus items={["Overview", "My deals", "All deals"]} active="Overview" />
    </>
  ),
  chat: () => (
    <>
      <Top title="General" back />
      <main className="ph-paper ph-chat">
        {[
          ["Alice Martin", "9:02", "Who is taking the leaflets to the trade fair?"],
          ["Dana Usher", "9:05", "I will take care of the leaflets."],
          ["Alice Martin", "9:06", "Great. The stand is number 14, by the east entrance."],
        ].map(([who, at, text]) => (
          <div key={at} className="ph-message">
            <Avatar name={who} size={36} />
            <div>
              <p>
                <strong>{who}</strong> <small>{at}</small>
              </p>
              <p>{text}</p>
            </div>
          </div>
        ))}
      </main>
      <Actions>
        <Tool label="Attach a file or take a photo">
          <ClipIcon />
        </Tool>
        <span className="ph-write">
          <HashIcon size={16} /> Message General
        </span>
        <button type="button" className="ph-main ph-round" aria-label="Send">
          <ChevronRightIcon />
        </button>
      </Actions>
    </>
  ),
};

function Phone() {
  const [name, setName] = useState(window.location.hash.slice(1));
  useEffect(() => {
    const change = () => setName(window.location.hash.slice(1));
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);
  const screen = SCREENS[name];
  if (screen)
    return (
      <div className="ph" data-screen={name}>
        {screen()}
      </div>
    );
  return (
    <nav className="ph" aria-label="Screens">
      {Object.keys(SCREENS).map((key) => (
        <a key={key} className="ph-row" href={`#${key}`}>
          {key}
        </a>
      ))}
    </nav>
  );
}

applyTheme((new URLSearchParams(window.location.search).get("theme") as Theme) ?? "light");
const root = document.getElementById("root");
if (root)
  createRoot(root).render(
    <StrictMode>
      <Wallpaper />
      <Phone />
    </StrictMode>,
  );
