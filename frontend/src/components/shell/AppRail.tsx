import { useEffect, useRef, useState } from "react";
import { NavLink } from "react-router-dom";
import { useDesktop } from "../../lib/useDesktop";
import { useUiMode } from "../../lib/uiMode";
import { useRunState } from "../../state/runState";
import { LogoMark } from "../LogoMark";
import { ProfileMenu } from "../ProfileMenu";
import { SetupHealth } from "../SetupHealth";
import { UpdateChip } from "../UpdateChip";
import { type ThemePreference, useTheme } from "../../state/themeState";
import { RailIcon, SETTINGS_ICON, THEME_ICONS, visibleRailItems } from "./railItems";
import { useNeedsYouCount } from "./useNeedsYouCount";
import { usePendingEmailCount } from "./usePendingEmailCount";
import { useAccount } from "../../state/accountState";

const BADGE =
  "absolute left-6 top-0.5 shrink-0 rounded-full bg-attn px-1 text-[10px] font-medium text-on-accent min-[900px]:static min-[900px]:px-1.5 min-[900px]:text-[11px]";

// The rail is 184px wide with labels; below 900px it keeps only the icons. Class names
// stay literal (`min-[900px]:…`) so Tailwind finds them.

const rowClass = ({ isActive }: { isActive: boolean }) =>
  `relative flex items-center gap-2.5 rounded-sm px-2.5 py-[7px] text-[13px] transition-colors duration-[var(--dur-short)] ${
    isActive
      ? "bg-selected-row font-medium text-accent"
      : "text-ink-2 hover:bg-sunken hover:text-ink"
  }`;

/**
 * The app's left rail: the work areas, then the theme, what needs attention (setup
 * steps left, an update), the profile switcher and Settings at the bottom. Shortcut hints
 * show only in the desktop app, where the browser does not keep Ctrl+1…6 for its tabs,
 * and can be hidden in Settings › Appearance.
 */
export function AppRail() {
  const account = useAccount();
  const { settings } = useRunState();
  const hints = useDesktop() && settings.show_shortcut_hints !== false;
  const needsYou = useNeedsYouCount();
  const emails = usePendingEmailCount();
  const items = visibleRailItems(settings.rail_layout);
  return (
    <nav
      aria-label="Main"
      className="sticky top-0 z-40 flex h-screen w-[52px] shrink-0 flex-col gap-0.5 border-r border-line bg-panel px-1.5 py-3 min-[900px]:w-[184px] min-[900px]:px-2"
    >
      <p className="mb-3 flex items-center gap-2.5 px-2.5 font-display text-[15px] font-semibold tracking-tight text-ink">
        <LogoMark className="h-4 w-3.5" />
        <span className="hidden min-[900px]:inline">ResumeTailor</span>
      </p>
      {items.map((item, i) => (
        <NavLink key={item.to} to={item.to} end={item.end} className={rowClass} title={item.label}>
          <RailIcon path={item.icon} />
          <span className="hidden min-w-0 flex-1 truncate min-[900px]:inline">{item.label}</span>
          {item.badge === "apply" && needsYou ? (
            <span className={BADGE} aria-label={`${needsYou} need you`}>
              {needsYou}
            </span>
          ) : null}
          {item.badge === "email" && emails ? (
            <span
              className={BADGE}
              aria-label={`${emails} email ${emails === 1 ? "update" : "updates"}`}
            >
              {emails}
            </span>
          ) : null}
          {hints && (
            <span className="hidden shrink-0 whitespace-nowrap font-mono text-[11px] font-normal text-ink-muted min-[900px]:inline">
              Ctrl {i + 1}
            </span>
          )}
        </NavLink>
      ))}
      <div className="min-h-6 flex-1" />
      <ShowAllRow />
      <ThemeRow />
      <RailStatus />
      {account?.admin_page && (
        <NavLink to="/admin" className={rowClass} title="Admin">
          <RailIcon path="M8 1.5 14 4v4c0 3-3 5.5-6 6.5C5 13.5 2 11 2 8V4zM5.5 8l1.7 1.7 3.3-3.4" />
          <span className="hidden min-[900px]:inline">Admin</span>
        </NavLink>
      )}
      <NavLink to="/settings" className={rowClass} title="Settings">
        <RailIcon path={SETTINGS_ICON} />
        <span className="hidden min-w-0 flex-1 truncate min-[900px]:inline">Settings</span>
        {hints && (
          <span className="hidden shrink-0 whitespace-nowrap font-mono text-[11px] font-normal text-ink-muted min-[900px]:inline">
            Ctrl ,
          </span>
        )}
      </NavLink>
    </nav>
  );
}

/** In Simple view only: one click to Full, which shows every control on every page. */
function ShowAllRow() {
  const { simple, setMode } = useUiMode();
  if (!simple) return null;
  const label = "Show all features (switch to Full view)";
  return (
    <button
      type="button"
      onClick={() => setMode("full")}
      aria-label={label}
      title={label}
      className={`${rowClass({ isActive: false })} w-full text-left`}
    >
      <RailIcon path="M3 3h4v4H3zM9 3h4v4H9zM3 9h4v4H3zM11 9v4M9 11h4" />
      <span className="hidden flex-1 min-[900px]:inline">Show all features</span>
    </button>
  );
}

const THEME_ORDER: ThemePreference[] = ["system", "light", "dark"];
const THEME_NAMES: Record<ThemePreference, string> = {
  system: "System",
  light: "Light",
  dark: "Dark",
};

/** One click moves the theme System → Light → Dark → System. */
function ThemeRow() {
  const { preference, setPreference } = useTheme();
  const next = THEME_ORDER[(THEME_ORDER.indexOf(preference) + 1) % THEME_ORDER.length];
  const label = `Theme: ${THEME_NAMES[preference]}. Switch to ${THEME_NAMES[next]}`;
  return (
    <button
      type="button"
      onClick={() => setPreference(next)}
      aria-label={label}
      title={label}
      className={`${rowClass({ isActive: false })} w-full text-left`}
    >
      <RailIcon path={THEME_ICONS[preference]} />
      <span className="hidden flex-1 min-[900px]:inline">Theme: {THEME_NAMES[preference]}</span>
    </button>
  );
}

/** Setup, update and the profile switcher; behind one button while the rail is narrow. */
function RailStatus() {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);
  const group = (
    <div className="flex flex-col items-stretch gap-1.5 [&>*]:w-full [&_.rt-header-pill]:w-full [&_.rt-header-pill]:justify-start">
      <SetupHealth />
      <UpdateChip />
      <ProfileMenu />
    </div>
  );
  return (
    <div ref={ref} className="relative mb-1 border-t border-line pt-2">
      <div className="hidden min-[900px]:block">{group}</div>
      <button
        type="button"
        aria-label="Status and profile"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        className="flex w-full justify-center rounded-sm py-[7px] text-ink-2 hover:bg-sunken hover:text-ink min-[900px]:hidden"
      >
        <RailIcon path="M3 8h.01M8 8h.01M13 8h.01" />
      </button>
      {open && (
        <div className="absolute bottom-0 left-full z-40 ml-2 w-56 rounded-sm border border-line bg-chrome p-2 shadow-lg min-[900px]:hidden">
          {group}
        </div>
      )}
    </div>
  );
}
