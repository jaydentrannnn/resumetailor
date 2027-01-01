import { useId } from "react";
import type { ModelQueueStatus } from "../../api";
import { Button, ROW_LABEL_COLUMN, StatusChip } from "../../components/ui";
import { modelsFor, selectionDefault, type ModelProvider } from "../../lib/aiModels";
import { limitLabel } from "../../lib/modelLimits";
import { providersFor, privacyFor, providerInfo } from "../../lib/providers";
import { useRunState } from "../../state/runState";
import { GLOSSARY } from "../../lib/glossary";
import { CheckResultLine } from "./CheckResultLine";
import { CustomServerFields, PlanField } from "./ModelRowFields";
import type { RoleModel } from "./useRoleModel";
import { VertexFields } from "./VertexFields";
import { VertexModelField } from "./VertexModelField";

const ROLES = {
  light: { name: GLOSSARY.lightModel.label, uses: GLOSSARY.lightModel.help },
  heavy: { name: GLOSSARY.heavyModel.label, uses: GLOSSARY.heavyModel.help },
} as const;

const LOCAL_PRIVACY = providerInfo("ollama")?.privacy;

/** One role's provider, model and plan (plus a custom server's URL), with its automatic
 * connection test and rate-limit state. */
export function ModelRow({
  model,
  queue = null,
}: {
  model: RoleModel;
  queue?: ModelQueueStatus | null;
}) {
  const { settings, config } = useRunState();
  const { role, selection, connection, patch, selectProvider } = model;
  const id = useId();
  const fallback = selectionDefault(selection, config);
  const privacy = privacyFor(
    selection.provider === "anthropic" ? "claude" : selection.provider,
    selection.model_name || fallback,
    config,
  );
  const models = connection.vertex?.models.map((m) => m.id) ?? connection.local?.models ?? [];
  return (
    <div
      role="group"
      aria-labelledby={`${id}-name`}
      className={`grid min-w-0 gap-3 py-4 first:pt-0 last:pb-0 sm:gap-8 ${ROW_LABEL_COLUMN}`}
    >
      <div className="min-w-0 space-y-2">
        <div>
          <h3 id={`${id}-name`} className="text-sm font-medium text-ink">
            {ROLES[role].name}
          </h3>
          <p className="mt-1 text-xs text-ink-muted">{ROLES[role].uses}</p>
        </div>
        <RowStatus model={model} limit={limitLabel(queue, role)} />
      </div>
      <div className="min-w-0">
        <div className="grid min-w-0 max-w-[56rem] gap-3 sm:grid-cols-2">
          <label className="block min-w-0 text-sm font-medium">
            Provider
            <select
              className="field mt-1"
              value={selection.provider}
              onChange={(e) => selectProvider(e.target.value as ModelProvider)}
            >
              {!connection.provider && (
                <option value={selection.provider}>Choose a hosted provider</option>
              )}
              {providersFor(config).map((p) => (
                <option key={p.id} value={p.id === "claude" ? "anthropic" : p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          {!connection.provider ? null : selection.provider === "vertex_ai" ? (
            // Three pairs: who and how it is paid, which model, where it runs.
            <>
              <PlanField selection={selection} patch={patch} />
              <VertexModelField model={model} />
              <VertexFields model={model} id={id} />
            </>
          ) : (
            <>
              <label className="block min-w-0 text-sm font-medium">
                Model
                <input
                  className="field mt-1 font-mono"
                  value={selection.model_name}
                  placeholder={fallback}
                  list={models.length ? `${id}-models` : undefined}
                  onChange={(e) => patch({ model_name: e.target.value })}
                />
                {models.length > 0 && (
                  <datalist id={`${id}-models`}>
                    {models.map((name) => (
                      <option key={name} value={name} />
                    ))}
                  </datalist>
                )}
              </label>
              {selection.provider === "custom" && (
                <CustomServerFields selection={selection} patch={patch} />
              )}
              <PlanField selection={selection} patch={patch} />
            </>
          )}
        </div>
        <RowNotes model={model} />
        {privacy && privacy !== LOCAL_PRIVACY && (
          <p className="mt-2 text-xs text-ink-muted">{privacy}</p>
        )}
        {role === "light" && Object.keys(modelsFor(settings).legacy_light_overrides).length > 0 && (
          <p className="mt-2 text-xs text-ink-muted">
            Existing stage overrides are preserved until you edit this model.
          </p>
        )}
      </div>
    </div>
  );
}

/** The test result (or the provider's rate limit) as a chip, with Test again once the
 * model can be tested. */
function RowStatus({ model, limit }: { model: RoleModel; limit: string | null }) {
  const { check, ready, connection, retest } = model;
  let chip;
  const needsGoogle =
    !!connection.provider &&
    model.selection.provider === "vertex_ai" &&
    !connection.vertex?.connection?.connected;
  if (needsGoogle) chip = <StatusChip tone="attention">Connect Google Cloud</StatusChip>;
  else if (connection.needsKey) chip = <StatusChip tone="attention">Needs a key</StatusChip>;
  else if (limit) chip = <StatusChip tone="attention">{limit}</StatusChip>;
  else if (!ready) chip = <StatusChip tone="muted">Incomplete</StatusChip>;
  else if (check === "testing") chip = <StatusChip tone="live">Testing…</StatusChip>;
  else if (check?.ok) chip = <StatusChip tone="done">Working</StatusChip>;
  else if (check) chip = <StatusChip tone="failed">Not working</StatusChip>;
  return (
    <div className="flex flex-wrap items-center gap-2">
      {chip}
      {ready && !connection.needsKey && !needsGoogle && (
        <Button size="sm" variant="plain" loading={check === "testing"} onClick={retest}>
          Test again
        </Button>
      )}
    </div>
  );
}

/** What to do next: the failure, a missing key or URL, or a local app that is not running. */
function RowNotes({ model }: { model: RoleModel }) {
  const { selection, connection, check } = model;
  const provider = connection.provider;
  const link = provider?.link && (
    <a className="rt-link" href={provider.link.href} target="_blank" rel="noreferrer">
      {provider.link.label}
    </a>
  );
  if (connection.needsKey)
    return (
      <p className="mt-2 text-xs text-ink-muted">
        Add your {provider?.name ?? "provider"} key under API keys below. {link}
      </p>
    );
  if (selection.provider === "custom" && !selection.base_url.trim())
    return <p className="mt-2 text-xs text-ink-muted">Enter the server URL above.</p>;
  if (connection.local && !connection.local.reachable)
    return (
      <p className="mt-2 text-xs text-ink-muted">
        {provider?.local
          ? `${provider.name} is not running, so installed models cannot be listed.`
          : connection.local.detail || "Could not list models. Check your connection."}{" "}
        {link}
      </p>
    );
  if (check && check !== "testing" && !check.ok) return <CheckResultLine result={check} />;
  return null;
}
