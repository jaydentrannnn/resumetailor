import { conditionalGet, request } from "./core";

/** What one side holds, for the question which copy to keep. */
export type HeldContent = {
  name: string;
  entries: number;
  template: boolean;
  changed_at: string;
};

export type Side = "here" | "server";

export type HomeServer = {
  linked: boolean;
  address: string;
  server_profile: string;
  /** Not connected yet: the notice has to be accepted first. */
  notice_needed: boolean;
  /** Not connected yet: both sides hold something, so one copy has to be chosen. */
  choice: Record<Side, HeldContent> | null;
  /** The profile the other copy was saved as, and where. */
  backup: string;
  backup_on: Side | "";
  /** The server's version, when it is not this app's. */
  other_version: string;
  copied_at: string;
  last_sync: string;
  problem: string;
  message: string;
  waiting: number;
  applications: number;
  pending_changes: number;
};

const path = "/api/home-server";

export const getHomeServer = () => conditionalGet<HomeServer>(path);
export const connectHomeServer = (
  code: string,
  answer: { keep?: Side; accept_notice?: boolean } = {},
) =>
  request<HomeServer>(path + "/connect", {
    method: "POST",
    body: JSON.stringify({ code, ...answer }),
  });
export const syncHomeServer = () => request<HomeServer>(path + "/sync", { method: "POST" });
export const disconnectHomeServer = () => request<HomeServer>(path, { method: "DELETE" });
