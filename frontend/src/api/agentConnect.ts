/** Settings › AI agents: how to connect an AI agent over MCP, and the agent kit. */

import { request } from "./core";

export type AgentClient = {
  id: "claude-desktop" | "claude-code" | "codex" | "cursor";
  label: string;
  /** Where the text goes; "" when it is a command to run. */
  file: string;
  format: "json" | "toml" | "shell";
  text: string;
  steps: string[];
};

export type AgentConnect = {
  clients: AgentClient[];
  /** Which server the agent's tools talk to, in a sentence. */
  tools_use: string;
  /** Paths inside the agent kit zip. */
  kit_files: string[];
};

export const AGENT_KIT_URL = "/api/agent/kit.zip";

export function getAgentConnect(): Promise<AgentConnect> {
  return request<AgentConnect>("/api/agent/connect");
}
