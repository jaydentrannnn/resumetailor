import { useNavigate } from "react-router-dom";
import type { Command } from "../../lib/commands";
import { currentPrintTarget, printDocument } from "../../lib/printTarget";
import { useUiMode } from "../../lib/uiMode";
import { useCommands } from "../../state/commandState";
import { useGuide } from "../../state/guideState";
import { type ThemePreference, useTheme } from "../../state/themeState";
import { useRunState } from "../../state/runState";
import { useAccount } from "../../state/accountState";
import { RAIL_ITEMS, visibleRailItems } from "./railItems";

const THEMES: ThemePreference[] = ["system", "light", "dark"];

/** The shell's own Ctrl+K commands: every page, the theme, printing, the guide and reloading. */
export function useAppCommands(): void {
  const navigate = useNavigate();
  const admin = useAccount()?.admin_page;
  const { preference, setPreference } = useTheme();
  const { settings } = useRunState();
  const guide = useGuide();
  const view = useUiMode();
  useCommands((): Command[] => {
    const printable = currentPrintTarget();
    const visible = visibleRailItems(settings.rail_layout);
    const visiblePaths = new Set(visible.map((i) => i.to));
    return [
      ...visible.map((item, i) => ({
        id: `go-${item.to}`,
        title: item.label,
        group: "Go to",
        shortcut: ["Ctrl", String(i + 1)],
        run: () => navigate(item.to),
      })),
      ...RAIL_ITEMS.filter((item) => !visiblePaths.has(item.to)).map((item) => ({
        id: `go-${item.to}`,
        title: item.label,
        group: "Go to",
        run: () => navigate(item.to),
      })),
      ...(admin
        ? [{ id: "go-/admin", title: "Admin", group: "Go to", run: () => navigate("/admin") }]
        : []),
      {
        id: "go-/settings",
        title: "Settings",
        group: "Go to",
        keywords: "models keys backups appearance",
        shortcut: ["Ctrl", ","],
        run: () => navigate("/settings"),
      },
      {
        id: "print",
        title: "Print the open document",
        group: "Document",
        shortcut: ["Ctrl", "P"],
        disabled: !printable,
        run: () => printable && printDocument(printable),
      },
      ...THEMES.map((theme) => ({
        id: `theme-${theme}`,
        title: `Theme: ${theme[0].toUpperCase()}${theme.slice(1)}`,
        group: "Appearance",
        keywords: "dark light mode colour color",
        disabled: theme === preference,
        run: () => setPreference(theme),
      })),
      {
        id: "guide",
        title: guide.dismissed
          ? "Show the Getting started guide"
          : "Hide the Getting started guide",
        group: "App",
        keywords: "help tutorial first steps onboarding checklist",
        run: () => void (guide.dismissed ? guide.show() : guide.hide()),
      },
      {
        id: "ui-mode",
        title: view.simple ? "Switch to Full view" : "Switch to Simple view",
        group: "Appearance",
        keywords: "simple full advanced basic all features mode view",
        run: () => view.setMode(view.simple ? "full" : "simple"),
      },
      {
        id: "reload",
        title: "Reload window",
        group: "App",
        keywords: "refresh restart",
        run: () => window.location.reload(),
      },
    ];
  });
}

/** Mounts the shell's commands; render inside `CommandProvider`. */
export function AppCommands() {
  useAppCommands();
  return null;
}
