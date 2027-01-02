import type { AppConfig, ApplySettings } from "../api";
import { aiOnServer } from "../state/serverMode";

/** Plain-language descriptions of the model profiles a student chooses between. */
export interface ProviderInfo {
  id: string;
  name: string;
  summary: string;
  /** API key names that satisfy this provider (any one), empty for local servers. */
  keys: string[];
  local: boolean;
  /** Where to get a key or the app. */
  link?: { label: string; href: string };
  /** Where the resume text goes when this provider runs (shown under the picker). */
  privacy: string;
}

const LOCAL_PRIVACY = "Your resume stays on this computer.";
const sentTo = (company: string) =>
  `Your resume text and the job posting are sent to ${company} to write the result.`;

export const PROVIDERS: ProviderInfo[] = [
  {
    id: "vertex_ai",
    name: "Google Cloud / Vertex AI",
    summary: "Use managed models billed to your Google Cloud project. Connect your Google account.",
    keys: [],
    local: false,
    privacy: sentTo("Google Cloud"),
  },
  {
    id: "openai",
    name: "OpenAI",
    summary: "Runs on OpenAI's servers. Needs an API key.",
    keys: ["OPENAI_API_KEY"],
    local: false,
    privacy: sentTo("OpenAI"),
    link: { label: "Get an API key", href: "https://platform.openai.com/api-keys" },
  },
  {
    id: "custom",
    name: "Custom server",
    summary: "Connect an OpenAI-compatible or Anthropic-compatible API.",
    keys: [],
    local: false,
    privacy: "Your resume text is sent to the server you configure.",
  },
  {
    id: "ollama",
    name: "Ollama",
    summary:
      "Free. Uses the Ollama app on this computer (run `ollama signin` for cloud models). Needs Ollama installed.",
    keys: [],
    privacy: LOCAL_PRIVACY,
    local: true,
    link: { label: "Get Ollama", href: "https://ollama.com/download" },
  },
  {
    id: "ollama-cloud",
    name: "Ollama Cloud",
    summary:
      "Runs on Ollama's servers with your Ollama account, so there is nothing to install. Needs an Ollama API key.",
    keys: ["OLLAMA_API_KEY", "LLM_API_KEY"],
    privacy: sentTo("Ollama"),
    local: false,
    link: { label: "Get an API key", href: "https://ollama.com/settings/keys" },
  },
  {
    id: "claude",
    name: "Anthropic Claude",
    summary: "Best writing quality. You pay Anthropic per run (usually a few cents).",
    keys: ["ANTHROPIC_API_KEY"],
    privacy: sentTo("Anthropic"),
    local: false,
    link: { label: "Get an API key", href: "https://console.anthropic.com/settings/keys" },
  },
  {
    id: "gemini",
    name: "Google Gemini",
    summary: "Good quality with a free tier. Needs a Google AI Studio key.",
    keys: ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
    privacy: sentTo("Google"),
    local: false,
    link: { label: "Get an API key", href: "https://aistudio.google.com/apikey" },
  },
  {
    id: "lmstudio",
    name: "LM Studio",
    summary: "Free. Runs a model you load in LM Studio on this computer.",
    keys: [],
    privacy: LOCAL_PRIVACY,
    local: true,
    link: { label: "Get LM Studio", href: "https://lmstudio.ai" },
  },
];

/** Plain Ollama can point straight at the hosted API. Keep its saved provider id. */
export function providersFor(config?: AppConfig | null): ProviderInfo[] {
  if (!config) return PROVIDERS;
  const hosted = /^https:\/\/ollama\.com(?:\/|$)/i.test(config.ollama_base_url);
  const cloud = PROVIDERS.find((p) => p.id === "ollama-cloud")!;
  return PROVIDERS.map((p) =>
    hosted && p.id === "ollama" ? { ...cloud, id: "ollama", name: "Ollama (hosted)" } : p,
  ).filter((p) => !aiOnServer(config) || (!p.local && p.id !== "vertex_ai"));
}

export function providerInfo(id: string, config?: AppConfig | null): ProviderInfo | undefined {
  return providersFor(config).find((p) => p.id === id);
}

/** Where `model` on provider `id` sends the resume: an Ollama `:cloud` model leaves the machine. */
export function privacyFor(
  id: string,
  model: string,
  config?: AppConfig | null,
): string | undefined {
  if (id === "ollama" && /[:-]cloud$/.test(model)) return sentTo("Ollama");
  return providerInfo(id, config)?.privacy;
}

/** Keys for other services than an AI model: a person on the server owner's AI key adds their own. */
export const OTHER_KEYS = [
  "ADZUNA_APP_ID",
  "ADZUNA_APP_KEY",
  "USAJOBS_API_KEY",
  "USAJOBS_EMAIL",
  "BRAVE_SEARCH_API_KEY",
  "TAVILY_API_KEY",
  "GITHUB_TOKEN",
];

/** Readable names for the savable key slots. */
export const KEY_LABELS: Record<string, string> = {
  ADZUNA_APP_ID: "Adzuna App ID (job search)",
  ADZUNA_APP_KEY: "Adzuna App Key (job search)",
  ANTHROPIC_API_KEY: "Anthropic API key",
  OPENAI_API_KEY: "OpenAI API key",
  GEMINI_API_KEY: "Gemini API key",
  GOOGLE_API_KEY: "Google API key (alternative to the Gemini key)",
  LLM_API_KEY: "Compatibility API key (legacy)",
  OLLAMA_API_KEY: "Ollama cloud key (only for Ollama cloud models)",
  USAJOBS_API_KEY: "USAJobs API Key (job search)",
  USAJOBS_EMAIL: "USAJobs Email (User-Agent header)",
  BRAVE_SEARCH_API_KEY: "Brave Search API key (company research)",
  TAVILY_API_KEY: "Tavily API key (company research)",
  GITHUB_TOKEN: "GitHub token (evidence from your repositories; read-only, public repos)",
};

/** Help text and links for savable credentials. */
export const KEY_HELP: Record<string, { label: string; href: string }> = {
  ADZUNA_APP_ID: { label: "developer.adzuna.com", href: "https://developer.adzuna.com/" },
  ADZUNA_APP_KEY: { label: "developer.adzuna.com", href: "https://developer.adzuna.com/" },
  USAJOBS_API_KEY: {
    label: "developer.usajobs.gov",
    href: "https://developer.usajobs.gov/APIRequest/Index",
  },
  USAJOBS_EMAIL: {
    label: "developer.usajobs.gov",
    href: "https://developer.usajobs.gov/APIRequest/Index",
  },
  BRAVE_SEARCH_API_KEY: { label: "brave.com/search/api", href: "https://brave.com/search/api/" },
  TAVILY_API_KEY: { label: "tavily.com", href: "https://tavily.com/" },
  GITHUB_TOKEN: {
    label: "github.com/settings/personal-access-tokens",
    href: "https://github.com/settings/personal-access-tokens",
  },
};

/** Providers the Autofill model can use (`ApplySettings.model_provider`), labelled. */
export const AUTOFILL_PROVIDERS: { id: ApplySettings["model_provider"]; label: string }[] = [
  { id: "vertex_ai", label: "Google Cloud / Vertex AI" },
  { id: "openai", label: "OpenAI" },
  { id: "custom", label: "Custom server" },
  { id: "ollama", label: "Ollama" },
  { id: "ollama-cloud", label: "Ollama Cloud" },
  { id: "lmstudio", label: "LM Studio" },
  { id: "gemini", label: "Gemini" },
  { id: "anthropic", label: "Anthropic" },
];

export function autofillLabel(id: ApplySettings["model_provider"]): string {
  return AUTOFILL_PROVIDERS.find((p) => p.id === id)?.label ?? id;
}

/** Autofill providers use Anthropic's own name; the provider list files it under "claude". */
export const autofillProviderId = (provider: ApplySettings["model_provider"]) =>
  provider === "anthropic" ? "claude" : provider;
