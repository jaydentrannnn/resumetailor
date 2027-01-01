import { describe, expect, it } from "vitest";
import type { AppConfig } from "../api";
import { PROVIDERS, privacyFor, providerInfo, providersFor } from "./providers";

const config = (patch: Partial<AppConfig>) =>
  ({ ollama_base_url: "http://localhost:11434/v1", ...patch }) as AppConfig;
const ids = (patch: Partial<AppConfig>) => providersFor(config(patch)).map((p) => p.id);

describe("providersFor", () => {
  it("offers every provider on a laptop, unchanged", () => {
    expect(providersFor(config({}))).toEqual(PROVIDERS);
  });

  it("leaves out what needs the person's own computer on a server", () => {
    const hosted = ids({ server: true, ollama_base_url: "https://ollama.com/v1" });
    expect(hosted).toContain("gemini");
    expect(hosted).toContain("ollama");
    expect(hosted).not.toContain("lmstudio");
    expect(hosted).not.toContain("vertex_ai");
    expect(ids({ server: true })).not.toContain("ollama");
  });

  it("describes plain Ollama as hosted when it points at ollama.com", () => {
    const cloud = config({ ollama_base_url: "https://ollama.com/v1" });
    const info = providerInfo("ollama", cloud)!;
    expect(info.keys).toContain("OLLAMA_API_KEY");
    expect(info.summary).not.toMatch(/signin|this computer/);
    expect(privacyFor("ollama", "example", cloud)).toBe(providerInfo("ollama-cloud")!.privacy);
  });
});
