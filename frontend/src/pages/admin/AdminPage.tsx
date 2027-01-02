import { useSearchParams } from "react-router-dom";
import { CommandBar, Page, Tabs, TileLayout } from "../../components/ui";
import { People } from "./People";
import { Server } from "./Server";
import { SharedKeys } from "./Keys";
import { Archives, Log } from "./Records";

const tabs = [
  { id: "people", label: "People" },
  { id: "server", label: "Server" },
  { id: "keys", label: "My keys" },
  { id: "archives", label: "Removed" },
  { id: "log", label: "Log" },
];

export function AdminPage() {
  const [params, setParams] = useSearchParams();
  const tab = tabs.find((t) => t.id === params.get("tab"))?.id ?? "people";
  return (
    <Page width="wide">
      <CommandBar title="Admin" />
      <div className="max-sm:[&_[role=tablist]]:justify-between max-sm:[&_[role=tablist]]:gap-0 max-sm:[&_[role=tab]]:px-1.5 max-sm:[&_[role=tab]]:text-[13px]">
        <Tabs
          items={tabs}
          label="Admin sections"
          value={tab}
          onChange={(id) => setParams({ tab: id })}
        />
      </div>
      <TileLayout.Provider value="flat">
        <div role="tabpanel" className="min-w-0 space-y-9 pt-2 text-sm [overflow-wrap:anywhere]">
          {tab === "people" && <People />}
          {tab === "server" && <Server />}
          {tab === "keys" && <SharedKeys />}
          {tab === "archives" && <Archives />}
          {tab === "log" && <Log />}
        </div>
      </TileLayout.Provider>
    </Page>
  );
}
