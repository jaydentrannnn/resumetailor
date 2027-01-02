import { useState } from "react";
import {
  changePerson,
  getGrantModels,
  type AdminPerson,
  type AiAccess,
  type Permissions,
} from "../../api";
import { Button, Segmented, SettingRow, Switch, Tile } from "../../components/ui";
import { dollars, resumeEstimate } from "../../lib/admin";
import { Pending } from "./ReadList";
import { useAction, useAdminData } from "./useAdmin";

const choices = [
  { id: "own", label: "Their own key" },
  { id: "granted", label: "My key" },
  { id: "none", label: "None" },
];
const toggles = [
  ["nightly", "Nightly run"],
  ["mail", "Email checks"],
  ["job_search", "Job search"],
] as const;

export function PermissionsForm({
  person,
  changed,
}: {
  person: AdminPerson;
  changed: (p: AdminPerson) => void;
}) {
  const { run, busy } = useAction();
  const [draft, setDraft] = useState(person.permissions);
  const patch = (change: Partial<Permissions>) => setDraft({ ...draft, ...change });
  const dirty = JSON.stringify(draft) !== JSON.stringify(person.permissions);
  async function save() {
    const next = await changePerson(person.id, { permissions: draft });
    setDraft(next.permissions);
    changed(next);
  }
  return (
    <Tile title="Permissions">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void run(save, "Permissions saved");
        }}
      >
        <fieldset disabled={busy}>
          <SettingRow label="AI">
            <Segmented
              label="AI access"
              items={choices}
              value={draft.ai}
              onChange={(id) => patch({ ai: id as AiAccess })}
            />
          </SettingRow>
          {draft.ai === "granted" && <GrantFields draft={draft} patch={patch} />}
          {toggles.map(([key, label]) => (
            <SettingRow key={key} label={label}>
              <Switch label={label} checked={draft[key]} onChange={(on) => patch({ [key]: on })} />
              {key === "nightly" && draft.nightly && (
                <label className="flex items-center gap-2 text-sm">
                  <input
                    className="field w-20"
                    type="number"
                    min={0}
                    max={50}
                    required
                    aria-label="Resumes per night"
                    value={draft.nightly_limit}
                    onChange={(e) => patch({ nightly_limit: Number(e.target.value) })}
                  />{" "}
                  resumes per night
                </label>
              )}
            </SettingRow>
          ))}
          <SettingRow label="Jobs at once">
            <input
              aria-label="Jobs at once"
              className="field w-20"
              type="number"
              required
              min={1}
              max={8}
              value={draft.jobs_at_once}
              onChange={(e) => patch({ jobs_at_once: Number(e.target.value) })}
            />
          </SettingRow>
          <SettingRow
            label="Storage"
            description={`${person.storage_used_mb.toLocaleString()} MB used`}
          >
            <input
              aria-label="Storage limit in MB"
              className="field w-28"
              type="number"
              required
              min={100}
              max={100000}
              value={draft.storage_mb}
              onChange={(e) => patch({ storage_mb: Number(e.target.value) })}
            />{" "}
            MB
          </SettingRow>
        </fieldset>
        <div className="mt-4 flex flex-wrap justify-end gap-2">
          {dirty && (
            <Button variant="plain" disabled={busy} onClick={() => setDraft(person.permissions)}>
              Discard changes
            </Button>
          )}
          <Button
            type="submit"
            loading={busy}
            disabled={!dirty || (draft.ai === "granted" && !draft.models.length)}
          >
            Save permissions
          </Button>
        </div>
      </form>
    </Tile>
  );
}

function GrantFields({
  draft,
  patch,
}: {
  draft: Permissions;
  patch: (change: Partial<Permissions>) => void;
}) {
  const models = useAdminData(getGrantModels);
  return (
    <>
      <SettingRow label="Monthly limit">
        <span>$</span>
        <input
          className="field w-28"
          type="number"
          required
          aria-label="Monthly limit in dollars"
          min={0}
          max={1000}
          step={0.01}
          value={draft.monthly_usd}
          onChange={(e) => patch({ monthly_usd: Number(e.target.value) })}
        />
      </SettingRow>
      <SettingRow
        label="Models"
        description="Choose at least one. Prices are per million tokens. Estimates use the full monthly limit for each model."
      >
        {!models.data ? (
          <Pending {...models} />
        ) : !models.data.length ? (
          <p>Set a key under My keys to make models available.</p>
        ) : (
          <div className="min-w-0 space-y-4">
            {models.data.map((model) => {
              const selected = draft.models.includes(model.id);
              return (
                <label key={model.id} className="flex cursor-pointer items-start gap-2">
                  <input
                    type="checkbox"
                    className="mt-1"
                    checked={selected}
                    aria-label={model.id}
                    onChange={() =>
                      patch({
                        models: selected
                          ? draft.models.filter((id) => id !== model.id)
                          : [...draft.models, model.id],
                      })
                    }
                  />
                  <span className="min-w-0 space-y-1">
                    <span className="block font-mono text-[13px]">{model.id}</span>
                    <span className="block text-xs text-ink-muted">
                      {dollars(model.input_usd)} input · {dollars(model.output_usd)} output
                    </span>
                    <span className="block text-xs">
                      {resumeEstimate(draft.monthly_usd, model)}
                    </span>
                  </span>
                </label>
              );
            })}
          </div>
        )}
      </SettingRow>
    </>
  );
}
