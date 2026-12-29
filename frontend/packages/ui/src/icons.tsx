// SPDX-License-Identifier: Apache-2.0
/** Stroke icons of the client, 24 × 24, drawn in `currentColor`. They are decorative: the
 * control that shows one carries its own label. */

import type { ReactNode, SVGProps } from "react";

export interface IconProps extends Omit<SVGProps<SVGSVGElement>, "children"> {
  size?: number;
}

function make(name: string, paths: ReactNode, filled = false) {
  function Icon({ size = 20, className, ...rest }: IconProps) {
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill={filled ? "currentColor" : "none"}
        stroke={filled ? "none" : "currentColor"}
        strokeWidth="1.9"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
        focusable="false"
        className={className ? `md-glyph ${className}` : "md-glyph"}
        data-icon={name}
        {...rest}
      >
        {paths}
      </svg>
    );
  }
  Icon.displayName = `${name}Icon`; // not shown
  return Icon;
}

export const AppsIcon = make(
  "apps",
  <>
    <rect x="4" y="4" width="6.5" height="6.5" rx="2" />
    <rect x="13.5" y="4" width="6.5" height="6.5" rx="2" />
    <rect x="4" y="13.5" width="6.5" height="6.5" rx="2" />
    <rect x="13.5" y="13.5" width="6.5" height="6.5" rx="2" />
  </>,
);
export const SearchIcon = make(
  "search",
  <>
    <circle cx="11" cy="11" r="6.5" />
    <path d="m16 16 4 4" />
  </>,
);
/** A magnifier over a list: searching the menus, next to the search of the records. */
export const MenuSearchIcon = make(
  "menu-search",
  <>
    <path d="M4 6.5h14M4 11.5h5M4 16.5h4.5" />
    <circle cx="14.5" cy="14" r="3.6" />
    <path d="m17.2 16.7 2.8 2.8" />
  </>,
);
export const FilterIcon = make("filter", <path d="M4 7h16M7 12h10M10 17h4" />);
export const PlusIcon = make("plus", <path d="M12 5v14M5 12h14" />);
export const MinusIcon = make("minus", <path d="M5 12h14" />);
export const CloseIcon = make("close", <path d="M6 6l12 12M18 6 6 18" />);
export const CheckIcon = make("check", <path d="m5.5 12.5 4.2 4.2L18.5 8" />);
export const ChevronRightIcon = make("chevron-right", <path d="m9.5 6 6 6-6 6" />);
export const ChevronLeftIcon = make("chevron-left", <path d="m14.5 6-6 6 6 6" />);
export const ChevronDownIcon = make("chevron-down", <path d="m6 9.5 6 6 6-6" />);
export const ChevronUpIcon = make("chevron-up", <path d="m6 14.5 6-6 6 6" />);
export const ArrowDownIcon = make("arrow-down", <path d="M12 5v14M6 13l6 6 6-6" />);
export const ArrowUpIcon = make("arrow-up", <path d="M12 19V5M6 11l6-6 6 6" />);
export const ArrowRightIcon = make("arrow-right", <path d="M5 12h14M13 6l6 6-6 6" />);
export const ExternalIcon = make("external", <path d="M14 5h5v5M19 5l-8 8M10 6H6.5A1.5 1.5 0 0 0 5 7.5v10A1.5 1.5 0 0 0 6.5 19h10a1.5 1.5 0 0 0 1.5-1.5V14" />);
export const CalendarIcon = make(
  "calendar",
  <>
    <rect x="4" y="5.5" width="16" height="14.5" rx="3" />
    <path d="M4 10h16M8.5 3.5v4M15.5 3.5v4" />
  </>,
);
export const ClockIcon = make(
  "clock",
  <>
    <circle cx="12" cy="12" r="8" />
    <path d="M12 7.5V12l3 2" />
  </>,
);
export const UploadIcon = make("upload", <path d="M12 15V4.5M7.5 9 12 4.5 16.5 9M5 15.5V18a1.5 1.5 0 0 0 1.5 1.5h11A1.5 1.5 0 0 0 19 18v-2.5" />);
export const DownloadIcon = make("download", <path d="M12 4.5V15M7.5 10.5 12 15l4.5-4.5M5 15.5V18a1.5 1.5 0 0 0 1.5 1.5h11A1.5 1.5 0 0 0 19 18v-2.5" />);
export const FileIcon = make("file", <path d="M13.5 3.5H7A1.5 1.5 0 0 0 5.5 5v14A1.5 1.5 0 0 0 7 20.5h10a1.5 1.5 0 0 0 1.5-1.5V8.5zM13.5 3.5v5h5" />);
export const ImageIcon = make(
  "image",
  <>
    <rect x="3.5" y="5" width="17" height="14" rx="3" />
    <circle cx="9" cy="10" r="1.8" />
    <path d="m4 17 5-4.5 4 3.5 2.5-2 4.5 3.5" />
  </>,
);
export const CameraIcon = make(
  "camera",
  <>
    <path d="M8.5 6.500 10 4.500h4l1.5 2h3A1.500 1.500 0 0 1 20 8v9.500a1.500 1.500 0 0 1-1.500 1.500h-13A1.500 1.500 0 0 1 4 17.500V8a1.500 1.500 0 0 1 1.500-1.500z" />
    <circle cx="12" cy="12.500" r="3.500" />
  </>,
);
export const TrashIcon = make("trash", <path d="M5 7h14M10 7V5h4v2M7 7l.8 11.2a1.5 1.5 0 0 0 1.5 1.3h5.4a1.5 1.5 0 0 0 1.5-1.3L17 7M10.5 11v5M13.5 11v5" />);
export const CodeIcon = make("code", <path d="M8.5 7.5 4 12l4.5 4.5M15.5 7.5 20 12l-4.5 4.5M13.5 5l-3 14" />);

export const CopyIcon = make(
  "copy",
  <>
    <rect x="8.5" y="8.5" width="11.5" height="11.5" rx="2.5" />
    <path d="M5.8 15.5A1.8 1.8 0 0 1 4 13.7V5.8A1.8 1.8 0 0 1 5.8 4h7.9a1.8 1.8 0 0 1 1.8 1.8" />
  </>,
);

export const PencilIcon = make("pencil", <path d="M14.5 5.5 18.5 9.5M4.5 19.5l1-4.5L15.8 4.7a1.4 1.4 0 0 1 2 0l1.5 1.5a1.4 1.4 0 0 1 0 2L9 18.5z" />);
export const StarIcon = make("star", <path d="m12 4.2 2.4 4.9 5.4.8-3.9 3.8.9 5.4L12 16.6l-4.8 2.5.9-5.4-3.9-3.8 5.4-.8z" />);
export const GripIcon = make(
  "grip",
  <>
    <circle cx="9" cy="6.5" r="1.5" />
    <circle cx="15" cy="6.5" r="1.5" />
    <circle cx="9" cy="12" r="1.5" />
    <circle cx="15" cy="12" r="1.5" />
    <circle cx="9" cy="17.5" r="1.5" />
    <circle cx="15" cy="17.5" r="1.5" />
  </>,
  true,
);
export const MoreIcon = make(
  "more",
  <>
    <circle cx="6" cy="12" r="1.6" />
    <circle cx="12" cy="12" r="1.6" />
    <circle cx="18" cy="12" r="1.6" />
  </>,
  true,
);
export const BellIcon = make("bell", <path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 1.5h-15zM10 20.5h4" />);
export const ChatIcon = make("chat", <path d="M5 18.5 4 21l3.5-1.5A8.5 8.5 0 1 0 5 18.5z" />);
export const SmileIcon = make(
  "smile",
  <>
    <circle cx="12" cy="12" r="8.5" />
    <path d="M8.5 14a4 4 0 0 0 7 0M9 9.5v.5M15 9.5v.5" />
  </>,
);
export const PinIcon = make("pin", <path d="M12 15v6M8 4h8l-1 6 3 3v2H6v-2l3-3-1-6z" />);
export const ReplyIcon = make("reply", <path d="M9 7 4 12l5 5M4 12h9a7 7 0 0 1 7 7" />);
export const ClipIcon = make("clip", <path d="m19 11-7.5 7.5a4.6 4.6 0 0 1-6.5-6.5L13 4a3 3 0 0 1 4.3 4.3l-7.8 7.8a1.5 1.5 0 0 1-2.1-2.1L14 7.4" />);
export const HashIcon = make("hash", <path d="M9.5 4 7.5 20M16.5 4l-2 16M4.5 9h16M3.5 15h16" />);
export const BellOffIcon = make("bell-off", <path d="M4 4l16 16M8 6.5A6 6 0 0 1 18 11c0 1.6.3 3 .8 4.2M6.3 9.5C6 14 4.5 15.5 4 17h12.5M10 20a2.2 2.2 0 0 0 4 0" />);
export const LockIcon = make(
  "lock",
  <>
    <rect x="5" y="10.5" width="14" height="10" rx="2.5" />
    <path d="M8 10.5V8a4 4 0 0 1 8 0v2.5" />
  </>,
);
export const UserIcon = make(
  "user",
  <>
    <circle cx="12" cy="8.5" r="3.6" />
    <path d="M5 20c1.2-3.6 3.8-5.5 7-5.5s5.8 1.9 7 5.5" />
  </>,
);
export const UsersIcon = make(
  "users",
  <>
    <circle cx="9" cy="9" r="3.2" />
    <path d="M3.5 19c.9-3 2.9-4.6 5.5-4.6s4.6 1.6 5.5 4.6M15.5 6a3 3 0 0 1 0 6M17 14.6c1.8.5 3 1.9 3.6 4.4" />
  </>,
);
export const SunIcon = make(
  "sun",
  <>
    <circle cx="12" cy="12" r="4" />
    <path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4" />
  </>,
);
export const MoonIcon = make("moon", <path d="M19.5 14.5A7.5 7.5 0 0 1 9.5 4.5a7.5 7.5 0 1 0 10 10Z" />);
export const MonitorIcon = make(
  "monitor",
  <>
    <rect x="3.5" y="4.5" width="17" height="11.5" rx="2.5" />
    <path d="M9 20h6M12 16v4" />
  </>,
);
export const LogoutIcon = make("logout", <path d="M14 4.5h3.5A1.5 1.5 0 0 1 19 6v12a1.5 1.5 0 0 1-1.5 1.5H14M10 8l-4 4 4 4M6 12h9" />);
export const PrintIcon = make(
  "print",
  <>
    <path d="M7 9V4.5h10V9M7 17H5.5A1.5 1.5 0 0 1 4 15.5v-5A1.5 1.5 0 0 1 5.5 9h13a1.5 1.5 0 0 1 1.5 1.5v5a1.5 1.5 0 0 1-1.5 1.5H17" />
    <rect x="7" y="13.5" width="10" height="6" rx="1" />
  </>,
);
export const ListIcon = make("list", <path d="M9 6.5h11M9 12h11M9 17.5h11M4.5 6.5h.01M4.5 12h.01M4.5 17.5h.01" />);
export const KanbanIcon = make(
  "kanban",
  <>
    <rect x="4" y="4.5" width="4.5" height="15" rx="1.5" />
    <rect x="9.75" y="4.5" width="4.5" height="10" rx="1.5" />
    <rect x="15.5" y="4.5" width="4.5" height="12.5" rx="1.5" />
  </>,
);
export const SidebarIcon = make(
  "sidebar",
  <>
    <rect x="3.5" y="4.5" width="17" height="15" rx="3" />
    <path d="M9.5 4.5v15" />
  </>,
);
export const SparkIcon = make("spark", <path d="M12 3.5c.6 4 2.4 5.9 6.5 6.5-4.1.6-5.9 2.5-6.5 6.5-.6-4-2.4-5.9-6.5-6.5 4.1-.6 5.9-2.5 6.5-6.5zM18.5 15.5c.3 1.6 1 2.3 2.5 2.5-1.5.2-2.2.9-2.5 2.5-.3-1.6-1-2.3-2.5-2.5 1.5-.2 2.2-.9 2.5-2.5z" />);
export const EyeIcon = make(
  "eye",
  <>
    <path d="M2.5 12C5 7.5 8.2 5.5 12 5.5s7 2 9.5 6.5c-2.5 4.5-5.7 6.5-9.5 6.5S5 16.5 2.5 12z" />
    <circle cx="12" cy="12" r="2.8" />
  </>,
);
export const PhoneIcon = make("phone", <path d="M6.5 4h3l1.5 4-2 1.5a11 11 0 0 0 5.5 5.5l1.5-2 4 1.5v3a2 2 0 0 1-2 2A15 15 0 0 1 4.5 6a2 2 0 0 1 2-2z" />);
export const MailIcon = make(
  "mail",
  <>
    <rect x="3.5" y="5.5" width="17" height="13" rx="2.5" />
    <path d="m4.5 7 7.5 6 7.5-6" />
  </>,
);
export const CheckCircleIcon = make(
  "check-circle",
  <>
    <circle cx="12" cy="12" r="8.5" />
    <path d="m8.5 12.3 2.4 2.4 4.8-5" />
  </>,
);
export const AlertIcon = make("alert", <path d="M12 4 21 19.5H3zM12 10v4M12 17h.01" />);
export const InfoIcon = make(
  "info",
  <>
    <circle cx="12" cy="12" r="8.5" />
    <path d="M12 11v5M12 8h.01" />
  </>,
);
export const UndoIcon = make("undo", <path d="M9 7 4.5 11.5 9 16M5 11.5h9.5a5 5 0 0 1 0 10H12" />);
export const RefreshIcon = make("refresh", <path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3M19.5 4.5v4h-4" />);
export const BoldIcon = make("bold", <path d="M7 5h6a3.5 3.5 0 0 1 0 7H7zM7 12h7a3.5 3.5 0 0 1 0 7H7z" />);
export const ItalicIcon = make("italic", <path d="M14 5h-4M14 19h-4M13.5 5l-3 14" />);
export const BulletsIcon = make("bullets", <path d="M9.5 7h10M9.5 12h10M9.5 17h10M5 7h.01M5 12h.01M5 17h.01" />);
export const LinkIcon = make("link", <path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1" />);
export const HeadingIcon = make("heading", <path d="M6 5v14M18 5v14M6 12h12" />);
export const TagIcon = make(
  "tag",
  <>
    <path d="M4 12.2V5.5A1.5 1.5 0 0 1 5.5 4h6.7l7.8 7.8a1.5 1.5 0 0 1 0 2.1l-6.1 6.1a1.5 1.5 0 0 1-2.1 0z" />
    <circle cx="8.5" cy="8.5" r="1.5" />
  </>,
);
export const BoxIcon = make("box", <path d="M4 7.5 12 3.5l8 4v9L12 20.5l-8-4zM4 7.5l8 4 8-4M12 11.5v9" />);
export const CartIcon = make(
  "cart",
  <>
    <path d="M3.5 4.5h2l2 10.5h10l2-7.5H7" />
    <circle cx="9" cy="19" r="1.4" />
    <circle cx="16.5" cy="19" r="1.4" />
  </>,
);
export const DocIcon = make("doc", <path d="M7 3.5h7l4.5 4.5v11A1.5 1.5 0 0 1 17 20.5H7A1.5 1.5 0 0 1 5.5 19V5A1.5 1.5 0 0 1 7 3.5zM9 12h6M9 16h6M9 8h2.5" />);
export const SettingsIcon = make(
  "settings",
  <>
    <path d="M4 7h9M17 7h3M4 12h3M11 12h9M4 17h11M19 17h1" />
    <circle cx="15" cy="7" r="2" />
    <circle cx="9" cy="12" r="2" />
    <circle cx="17" cy="17" r="2" />
  </>,
);
export const BuildingIcon = make("building", <path d="M5 20.5V5.5A1.5 1.5 0 0 1 6.5 4h7A1.5 1.5 0 0 1 15 5.5v15M15 10h3.5a1.5 1.5 0 0 1 1.5 1.5v9M3.5 20.5h17M8.5 8h3M8.5 12h3M8.5 16h3" />);
export const HistoryIcon = make("history", <path d="M4.5 12a7.5 7.5 0 1 0 2.2-5.3L4.5 9M4.5 4.5V9H9M12 8v4l3 2" />);

/** Icons by name, for data that names an icon (`mail.activity.kind`, stat buttons, menus). */
export const PivotIcon = make(
  "pivot",
  <>
    <rect x="4" y="4" width="16" height="16" rx="3" />
    <path d="M4 9.5h16M9.5 4v16M13 13h3.5M13 16.500h3.5" />
  </>,
);
export const BarChartIcon = make("bar-chart", <path d="M5 20v-7M12 20V5M19 20v-10M3.5 20.500h17" />);
export const LineChartIcon = make("line-chart", <path d="m4 16.5 5-5.5 4 3.500L20 6.500M3.5 20.500h17" />);
export const PieChartIcon = make("pie-chart", <path d="M11 4.500a8 8 0 1 0 8.5 8.500H11zM14.5 3.8a8 8 0 0 1 5.7 5.7h-5.7z" />);
export const DashboardIcon = make(
  "dashboard",
  <>
    <rect x="4" y="4" width="7" height="9" rx="2" />
    <rect x="13.5" y="4" width="6.5" height="5" rx="2" />
    <rect x="4" y="15.5" width="7" height="4.5" rx="1.8" />
    <rect x="13.5" y="11.5" width="6.5" height="8.5" rx="2" />
  </>,
);
export const TableIcon = make(
  "table",
  <>
    <rect x="4" y="5" width="16" height="14" rx="2.5" />
    <path d="M4 10h16M4 14.500h16M10 10v9" />
  </>,
);
export const ColumnsIcon = make(
  "columns",
  <>
    <rect x="4" y="5" width="16" height="14" rx="2.5" />
    <path d="M9.4 5v14M14.7 5v14" />
  </>,
);
export const ArchiveIcon = make(
  "archive",
  <>
    <rect x="4" y="5" width="16" height="4.5" rx="1.5" />
    <path d="M5.5 9.5v8A1.5 1.5 0 0 0 7 19h10a1.5 1.5 0 0 0 1.5-1.5v-8M10 13h4" />
  </>,
);
export const FlipIcon = make("flip", <path d="M7.5 4.5 4 8l3.5 3.500M4 8h12M16.5 12.5 20 16l-3.5 3.500M20 16H8" />);
export const ExpandIcon = make("expand", <path d="m7.5 9 4.5-4.500L16.5 9M7.5 15l4.5 4.5 4.5-4.5" />);
export const PhoneOffIcon = make("phone-off", <path d="M3.5 14.5c-.6-1.700-.2-3.300 1.300-4.300a13 13 0 0 1 14.400 0c1.500 1 1.900 2.600 1.300 4.300l-.4 1a1.200 1.200 0 0 1-1.500.7l-2.700-1a1.200 1.200 0 0 1-.8-1.100v-1.800a9.500 9.500 0 0 0-6.200 0v1.800a1.200 1.200 0 0 1-.8 1.100l-2.700 1a1.200 1.200 0 0 1-1.500-.7z" />);
export const VideoIcon = make(
  "video",
  <>
    <rect x="3.5" y="6" width="12" height="12" rx="2.5" />
    <path d="m15.500 10.500 5-3v9l-5-3" />
  </>,
);
export const VideoOffIcon = make("video-off", <path d="M10 6h3a2.500 2.500 0 0 1 2.500 2.500V11l5-3.500v9l-3-2M15.500 15.500A2.500 2.500 0 0 1 13 18H6a2.500 2.500 0 0 1-2.500-2.500v-7A2.500 2.500 0 0 1 5.700 6M4 4l16 16" />);
export const MicIcon = make(
  "mic",
  <>
    <rect x="9" y="3.500" width="6" height="11" rx="3" />
    <path d="M5.500 11.500a6.500 6.500 0 0 0 13 0M12 18v2.500" />
  </>,
);
export const MicOffIcon = make("mic-off", <path d="M9 9v2.500a3 3 0 0 0 4.600 2.500M15 11V6.500a3 3 0 0 0-5.800-1M5.500 11.500a6.500 6.500 0 0 0 10 5.500M18.500 11.500a6.500 6.500 0 0 1-.6 2.700M12 18v2.500M4 4l16 16" />);
export const ScreenIcon = make(
  "screen",
  <>
    <rect x="3.500" y="4.500" width="17" height="11.500" rx="2.500" />
    <path d="M9 20h6M12 13V8M9.700 10 12 7.700l2.300 2.300" />
  </>,
);
export const ShrinkIcon = make("shrink", <path d="M20 4l-6 6M14 5v5h5M4 20l6-6M10 19v-5H5" />);
export const WeakIcon = make("weak", <path d="M5 19v-3M10 19v-6M15 19v-3.500M20 19v-1M4 4l16 16" />);
export const ICONS = {
  apps: AppsIcon,
  search: SearchIcon,
  "menu-search": MenuSearchIcon,
  filter: FilterIcon,
  plus: PlusIcon,
  close: CloseIcon,
  check: CheckIcon,
  calendar: CalendarIcon,
  clock: ClockIcon,
  upload: UploadIcon,
  download: DownloadIcon,
  file: FileIcon,
  image: ImageIcon,
  camera: CameraIcon,
  trash: TrashIcon,
  pencil: PencilIcon,
  code: CodeIcon,
  copy: CopyIcon,
  star: StarIcon,
  bell: BellIcon,
  chat: ChatIcon,
  lock: LockIcon,
  user: UserIcon,
  users: UsersIcon,
  phone: PhoneIcon,
  mail: MailIcon,
  email: MailIcon,
  "check-circle": CheckCircleIcon,
  todo: CheckCircleIcon,
  alert: AlertIcon,
  info: InfoIcon,
  print: PrintIcon,
  list: ListIcon,
  kanban: KanbanIcon,
  pivot: PivotIcon,
  graph: BarChartIcon,
  dashboard: DashboardIcon,
  table: TableIcon,
  columns: ColumnsIcon,
  archive: ArchiveIcon,
  spark: SparkIcon,
  tag: TagIcon,
  box: BoxIcon,
  cart: CartIcon,
  doc: DocIcon,
  invoice: DocIcon,
  settings: SettingsIcon,
  building: BuildingIcon,
  history: HistoryIcon,
  external: ExternalIcon,
  meeting: UsersIcon,
  call: PhoneIcon,
  video: VideoIcon,
  refresh: RefreshIcon,
  repeat: RefreshIcon,
} as const;

export type IconName = keyof typeof ICONS;

/** The icon of a name, or `fallback` for unknown names. */
export function iconFor(name: string | null | undefined, fallback: IconName = "doc") {
  return ICONS[(name ?? "") as IconName] ?? ICONS[fallback];
}

/** The Modora mark: a rounded square with an M. */
export function Logo({ size = 28 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true" focusable="false" className="md-logo">
      <rect width="32" height="32" rx="9" fill="var(--md-primary)" />
      <path d="M9 22V10.5l7 7.5 7-7.5V22" fill="none" stroke="var(--md-on-primary)" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
