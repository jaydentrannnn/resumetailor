import { useEffect, useState } from "react";
import { useRunState } from "../../state/runState";
import { fetchLocalModels, fetchSecretState, type SecretState } from "../../api";
import {
  customCredentialName,
  selectionProvider,
  type ModelRole,
  type ModelSelection,
} from "../../lib/aiModels";
import { useVertexConnection } from "./useVertexConnection";

export function useModelConnection(
  role: ModelRole,
  selection: ModelSelection,
  secrets: SecretState[],
) {
  const { config } = useRunState();
  const [local, setLocal] = useState<{
    reachable: boolean;
    models: string[];
    detail?: string;
  } | null>(null);
  const [custom, setCustom] = useState<SecretState | null>(null);
  const provider = selectionProvider(selection, config);
  const { provider: id, api_format, base_url } = selection;
  const vertex = useVertexConnection(!!provider && id === "vertex_ai");
  const listModels = !!provider && (id === "ollama" || id === "lmstudio");
  useEffect(() => {
    let live = true;
    setLocal(null);
    if (listModels) {
      fetchLocalModels(id)
        .then((res) => {
          if (live) setLocal(res);
        })
        .catch(() => {
          if (live) setLocal({ reachable: false, models: [] });
        });
    }
    return () => {
      live = false;
    };
  }, [id, listModels, secrets]);
  useEffect(() => {
    let live = true;
    setCustom(null);
    if (id === "custom" && /^https?:\/\//.test(base_url)) {
      void customCredentialName(role, { provider: id, api_format, base_url, model_name: "" })
        .then(async (name) => ({ name, state: await fetchSecretState(name) }))
        .then(({ state }) => {
          if (live) setCustom(state);
        })
        .catch(() => undefined);
    }
    return () => {
      live = false;
    };
  }, [role, id, api_format, base_url, secrets]);
  const keys =
    id === "custom"
      ? custom
        ? [custom]
        : []
      : (provider?.keys ?? []).map(
          (name) => secrets.find((s) => s.name === name) ?? { name, set: false, source: null },
        );
  const needsKey = id !== "custom" && !!provider?.keys.length && !keys.some((key) => key.set);
  return {
    provider,
    local,
    keys,
    needsKey,
    vertex: provider && id === "vertex_ai" ? vertex : null,
  };
}
