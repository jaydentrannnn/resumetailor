import { FullOnly } from "../../components/FullOnly";
import { OTHER_KEYS } from "../../lib/providers";
import { useUiMode } from "../../lib/uiMode";
import { useRunState } from "../../state/runState";
import { ApiKeysCard } from "./ApiKeysCard";
import { ModelKeysCard } from "./ModelKeysCard";
import { ModelsCard } from "./ModelsCard";
import { UsageCard } from "./UsageCard";
import { useRoleModel } from "./useRoleModel";
import { useSecrets } from "./useSecrets";
import { useAccount } from "../../state/accountState";
import { AccountCard, GrantedModels } from "./AccountCard";

/** Settings → AI: one tile for both models (Advanced inside it), every API key, usage. */
export function AiSection() {
  const account = useAccount();
  if (!account) return <OwnModels />;
  return (
    <div className="space-y-10">
      <AccountCard account={account} />
      {account.ai && account.ai.access !== "own" ? (
        <>
          <GrantedModels ai={account.ai} />
          <FullOnly>
            <OtherKeys />
          </FullOnly>
        </>
      ) : (
        <OwnModels />
      )}
    </div>
  );
}

function OtherKeys() {
  const { secrets, storeBackend, reload } = useSecrets();
  return (
    <ApiKeysCard
      secrets={secrets}
      storeBackend={storeBackend}
      reload={reload}
      highlighted={[]}
      only={OTHER_KEYS}
    />
  );
}

function OwnModels() {
  const { settings, settingsLoaded } = useRunState();
  // Simple view: no Advanced switch (unless it is on) and no usage card.
  const { simple } = useUiMode();
  const { secrets, storeBackend, reload } = useSecrets();
  const light = useRoleModel("light", secrets);
  const heavy = useRoleModel("heavy", secrets);
  return (
    <div className="space-y-10">
      <ModelsCard
        light={light}
        heavy={heavy}
        advanced={!simple || settings.ai_advanced_enabled === true}
      />
      {settingsLoaded && (
        <ModelKeysCard
          models={[light, heavy]}
          secrets={secrets}
          storeBackend={storeBackend}
          reload={reload}
          onlyNeeded={simple}
          keepSet
        />
      )}
      <FullOnly>
        <UsageCard />
      </FullOnly>
    </div>
  );
}
