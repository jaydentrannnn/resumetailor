import { Link } from "react-router-dom";
import { CommandBar, Page, TileLayout } from "../../components/ui";
import { useRunState } from "../../state/runState";
import { useSourcesStatus } from "./sourceHooks";
import { SourcesTab } from "./SourcesTab";
import { SEARCH_OFF, useAccount } from "../../state/accountState";

/**
 * Job sources: where the nightly run and Find jobs look for postings, per profile. Its own
 * page (opened from Apply settings or the Manage link beside Find jobs) because it is
 * setup, not part of working through the applications.
 */
export function SourcesPage() {
  if (useAccount()?.job_search_allowed === false)
    return (
      <Page>
        <CommandBar title="Job sources" back={<Link to="/applications">← Apply</Link>} />
        <p className="text-sm">{SEARCH_OFF}</p>
      </Page>
    );
  return <AllowedSources />;
}

function AllowedSources() {
  const { settings, setSettings, settingsSaveError, settingsSaveState, flushSettings } =
    useRunState();
  const status = useSourcesStatus();
  return (
    <Page>
      <CommandBar
        title="Job sources"
        back={
          <Link to="/applications" className="hover:text-ink">
            ← Apply
          </Link>
        }
      />
      {/* Setup, read as groups of rows like Settings. */}
      <TileLayout.Provider value="flat">
        <SourcesTab
          sources={settings.apply.sources}
          saveError={settingsSaveError}
          saveState={settingsSaveState}
          onFlush={flushSettings}
          status={status}
          fields={settings.apply.fields ?? []}
          onFieldsChange={(fields) =>
            setSettings({ ...settings, apply: { ...settings.apply, fields } })
          }
          onChange={(sources) =>
            setSettings({ ...settings, apply: { ...settings.apply, sources } })
          }
          apply={settings.apply}
          onApplyChange={(patch) =>
            setSettings({ ...settings, apply: { ...settings.apply, ...patch } })
          }
        />
      </TileLayout.Provider>
    </Page>
  );
}
