import type { Account, AiStatus } from "../../api";
import { SettingRow, Tile } from "../../components/ui";
import { monthlyUsage } from "../../lib/admin";
import { modelsFor, withSelection } from "../../lib/aiModels";
import { GLOSSARY } from "../../lib/glossary";
import { SignOutButton } from "../../state/AccountGate";
import { useRunState } from "../../state/runState";

export function AccountCard({ account }: { account: Account }) {
  const ai = account.ai;
  return (
    <Tile
      title={account.linked ? "Your account on the home server" : "Your account"}
      actions={account.server && <SignOutButton />}
    >
      <div className="text-sm">
        <SettingRow label="Name">
          <span className="break-all">{account.name}</span>
        </SettingRow>
        <SettingRow label="AI access">
          {ai?.access === "granted"
            ? "The server owner shares their key with you."
            : ai?.access === "own"
              ? "You use your own key."
              : "AI is off for your account."}
        </SettingRow>
        {ai?.access === "granted" && ai.used_usd != null && ai.monthly_usd != null && (
          <SettingRow label="AI this month">
            <span className="font-mono">{monthlyUsage(ai.used_usd, ai.monthly_usd)}</span>
          </SettingRow>
        )}
        {account.storage_used_mb != null && account.storage_mb != null && (
          <SettingRow label="Storage">
            <span className="font-mono">
              {account.storage_used_mb.toLocaleString()} of {account.storage_mb.toLocaleString()} MB
            </span>
          </SettingRow>
        )}
      </div>
    </Tile>
  );
}

export function GrantedModels({ ai, embedded = false }: { ai: AiStatus; embedded?: boolean }) {
  const { settings, setSettings, settingsLoaded } = useRunState();
  if (ai.access === "none") return null;
  const models = modelsFor(settings);
  return (
    <Tile embedded={embedded} title="AI models">
      <div>
        {(["light", "heavy"] as const).map((role) => {
          const label = GLOSSARY[`${role}Model`].label;
          const selected = models[role].model_name;
          return (
            <SettingRow key={role} label={label}>
              <select
                aria-label={label}
                className="field w-full max-w-sm"
                disabled={!settingsLoaded}
                value={ai.models.includes(selected) ? selected : ai.models[0]}
                onChange={(event) => {
                  const model_name = event.target.value;
                  setSettings(
                    withSelection(settings, role, {
                      model_name,
                      provider: model_name.startsWith("claude-")
                        ? "anthropic"
                        : model_name.startsWith("gemini-")
                          ? "gemini"
                          : "openai",
                      base_url: "",
                      api_format: "openai",
                    }),
                  );
                }}
              >
                {ai.models.map((id) => (
                  <option key={id}>{id}</option>
                ))}
              </select>
            </SettingRow>
          );
        })}
      </div>
    </Tile>
  );
}
