import { request } from "./core";

export type Role = "member" | "admin";
export type AiAccess = "own" | "granted" | "none";

export interface AiStatus {
  access: AiAccess;
  models: string[];
  monthly_usd: number | null;
  used_usd: number | null;
}

export interface Account {
  server: boolean;
  /** This computer's account on the home server it is connected to. */
  linked: boolean;
  name: string;
  role: Role;
  admin_page: boolean;
  notice_needed: boolean;
  ai: AiStatus | null;
  mail_allowed: boolean;
  job_search_allowed: boolean;
  nightly_allowed: boolean;
  nightly_limit: number | null;
  storage_mb: number | null;
  storage_used_mb: number | null;
}

export const getAccount = () => request<Account>("/api/account");
export const acceptNotice = () =>
  request<Account>("/api/account/accept-notice", { method: "POST" });
export const signOut = () =>
  request<{ sign_out_url: string | null }>("/api/account/sign-out", { method: "POST" });
