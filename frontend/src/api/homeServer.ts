import { conditionalGet, request } from "./core";

export type HomeServer = {
  linked: boolean;
  address: string;
  server_profile: string;
  last_sync: string;
  problem: string;
  message: string;
  waiting: number;
  applications: number;
  pending_changes: number;
};

const path = "/api/home-server";

export const getHomeServer = () => conditionalGet<HomeServer>(path);
export const connectHomeServer = (code: string) =>
  request<HomeServer>(path + "/connect", { method: "POST", body: JSON.stringify({ code }) });
export const syncHomeServer = () => request<HomeServer>(path + "/sync", { method: "POST" });
export const disconnectHomeServer = () => request<HomeServer>(path, { method: "DELETE" });
