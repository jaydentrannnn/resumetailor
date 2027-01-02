import { useRunState } from "../../state/runState";
import { useServer } from "../../state/serverMode";
import { MAIL_OFF, useAccount } from "../../state/accountState";
import { useSearchParams } from "react-router-dom";
import { CommandBar, Page, Tabs, TileLayout } from "../../components/ui";
import { WIDE, useMediaQuery } from "../../lib/useMediaQuery";
import { useUiMode } from "../../lib/uiMode";
import { HomeServerSection } from "./HomeServerSection";
import { PdfMakerCard } from "./PdfMakerCard";
import { AboutSection } from "./AboutSection";
import { AgentsSection } from "./AgentsSection";
import { AiSection } from "./AiSection";
import { AppearanceSection } from "./AppearanceSection";
import { BrowserSection } from "./BrowserSection";
import { DataSection } from "./DataSection";
import { EmailSection } from "./EmailSection";

const TABS = [
  { id: "ai", label: "AI model" },
  { id: "appearance", label: "Appearance" },
  { id: "data", label: "Data & backups" },
  { id: "home-server", label: "Where it runs" },
  { id: "browser", label: "Browser extension" },
  { id: "email", label: "Email" },
  { id: "agents", label: "AI agents" },
  { id: "about", label: "About" },
] as const;

type TabId = (typeof TABS)[number]["id"];

/** Tabs that were folded into others, so old links still land somewhere sensible. */
const MOVED: Record<string, TabId> = {
  models: "ai",
  advanced: "ai",
  documents: "about",
};

function tabFor(requested: string | null): TabId {
  if (requested && requested in MOVED) return MOVED[requested];
  return TABS.some((t) => t.id === requested) ? (requested as TabId) : "ai";
}

/**
 * App-wide settings: the sections in a column down the left, the open section's rows to
 * the right, filling the window (on wide screens the rows' label column grows too). The tab lives in the URL
 * (`?tab=`) so links can open one directly.
 */
export function SettingsPage() {
  const wide = useMediaQuery(WIDE);
  const [params, setParams] = useSearchParams();
  const server = useServer();
  const account = useAccount();
  const { config } = useRunState();
  const requested = tabFor(params.get("tab"));
  const hidden = (id: TabId) => server && (id === "home-server" || id === "browser");
  const tab = hidden(requested) ? "ai" : requested;
  // Simple view: the browser extension and AI agents tabs only when opened by link
  // (`?tab=browser`, `?tab=agents`).
  const { simple } = useUiMode();
  const linkOnly = new Set<string>(["browser", "agents"]);
  const tabs = TABS.filter(
    (t) => !hidden(t.id) && (!simple || !linkOnly.has(t.id) || tab === t.id),
  );
  return (
    <Page width="wide" className="lg:-mb-12 lg:-mt-5">
      <CommandBar title="Settings" />
      <div className="grid min-w-0 grid-cols-1 gap-6 lg:grid-cols-[13rem_minmax(0,1fr)] lg:gap-0">
        <div className="lg:-ml-2 lg:min-h-[calc(100vh-var(--rt-bar-top)-var(--rt-bar-bottom))] lg:border-r lg:border-line lg:py-5 lg:pr-3">
          <Tabs
            label="Settings sections"
            items={tabs.map((t) => ({ id: t.id, label: t.label }))}
            value={tab}
            orientation={wide ? "vertical" : "horizontal"}
            onChange={(id) => setParams({ tab: id }, { replace: true })}
          />
        </div>
        <div role="tabpanel" className="min-w-0 space-y-10 lg:py-5 lg:pb-12 lg:pl-10">
          <TileLayout.Provider value="flat">
            {tab === "ai" && <AiSection />}
            {tab === "appearance" && <AppearanceSection />}
            {tab === "data" && <DataSection />}
            {tab === "home-server" && (
              <>
                <HomeServerSection />
                {!config?.home_server && <PdfMakerCard />}
              </>
            )}
            {tab === "browser" && <BrowserSection />}
            {tab === "email" &&
              (account?.mail_allowed === false ? (
                <p className="text-sm">{MAIL_OFF}</p>
              ) : (
                <EmailSection />
              ))}
            {tab === "agents" && <AgentsSection />}
            {tab === "about" && <AboutSection />}
          </TileLayout.Provider>
        </div>
      </div>
    </Page>
  );
}
