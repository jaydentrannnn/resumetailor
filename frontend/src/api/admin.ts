import type { AiAccess, Role } from "./account";
import { request } from "./core";

export type Status = "active" | "paused";
export interface Permissions {
  ai: AiAccess;
  models: string[];
  monthly_usd: number;
  nightly: boolean;
  nightly_limit: number;
  jobs_at_once: number;
  mail: boolean;
  job_search: boolean;
  storage_mb: number;
}
export interface KeyState {
  name: string;
  label: string;
  set: boolean;
}
export interface LastRun {
  at: string | null;
  error: string;
}
export interface AdminPerson {
  id: string;
  name: string;
  email: string | null;
  role: Role;
  status: Status;
  created_at: string;
  last_seen_at: string | null;
  browsers: number;
  laptop: boolean;
  notice_accepted_at: string | null;
  permissions: Permissions;
  used_usd: number;
  used_requests: number;
  keys: KeyState[];
  mailbox: boolean;
  storage_used_mb: number;
  jobs_running: number;
  jobs_waiting: number;
  last_nightly: LastRun;
  last_mail_check: LastRun;
  last_error: LastRun;
  me: boolean;
}
export interface NewPerson {
  name: string;
  email?: string | null;
  role?: Role;
}
export interface PersonChange {
  name?: string | null;
  email?: string | null;
  role?: Role | null;
  status?: Status | null;
  permissions?: Permissions | null;
}
export interface SignOut {
  kind?: "browser" | "laptop" | null;
}
export interface SignInLink {
  url: string;
  expires_at: string;
}
export interface LaptopCode {
  code: string;
}
export interface KeyValue {
  value: string;
}
export interface RemovePerson {
  confirm: string;
}
export interface Archive {
  id: string;
  name: string;
  removed_at: string;
  delete_on: string;
  size_mb: number;
}

export interface WorkResume {
  profile: string;
  run: string;
  company: string;
  role: string;
  status: string;
  created_at: string;
  files: string[];
}
export interface WorkApplication {
  profile: string;
  id: string;
  company: string;
  role: string;
  location: string;
  status: string;
  posting_url: string;
  found_at: string | null;
  sent_at: string | null;
}
export interface WorkProfile {
  id: string;
  label: string;
  resumes: WorkResume[];
  applications: WorkApplication[];
}
export interface Work {
  person: string;
  profiles: WorkProfile[];
}
export interface SharedKey {
  provider: string;
  label: string;
  set: boolean;
}
export interface GrantModel {
  id: string;
  provider: string;
  input_usd: number;
  output_usd: number;
}
export interface RunningJob {
  person: string;
  company: string;
  role: string;
  status: "running" | "queued";
  nightly: boolean;
  since: string | null;
}
export type HostAction = "backup" | "update" | "rollback";
export interface HostTask {
  action: HostAction;
  state: "asked" | "running" | "done" | "failed";
  asked_at: string;
  finished_at: string | null;
  message: string;
}
export interface HostStatus {
  reported_at: string | null;
  last_backup_at: string | null;
  backup_error: string;
  disk_free_gb: number | null;
  disk_total_gb: number | null;
  backup_free_gb: number | null;
  can_roll_back: boolean;
  task: HostTask | null;
}
export interface ServerSettings {
  jobs_at_once: number;
}
export interface ServerHealth {
  version: string;
  started_at: string;
  memory_mb: number | null;
  memory_limit_mb: number | null;
  data_mb: number;
  pdf_ok: boolean;
  used_usd: number;
  settings: ServerSettings;
  jobs: RunningJob[];
  host: HostStatus;
}
export interface AskHost {
  action: HostAction;
}
export interface LogEntry {
  id: number;
  at: string;
  admin_name: string;
  action: string;
  person_id: string;
  person_name: string;
  detail: string;
}

const root = "/api/admin";
const people = root + "/people";
const person = (id: string) => people + "/" + encodeURIComponent(id);
const archives = root + "/archives";
const shared = root + "/shared-keys";
const server = root + "/server";
function send<T>(path: string, method: string, data?: object) {
  return request<T>(path, { method, body: JSON.stringify(data) });
}

export const getPeople = () => request<AdminPerson[]>(people);
export const addPerson = (data: NewPerson) => send<AdminPerson>(people, "POST", data);
export const changePerson = (id: string, data: PersonChange) =>
  send<AdminPerson>(person(id), "PATCH", data);
export const removePerson = (id: string, data: RemovePerson) =>
  send<Archive>(person(id), "DELETE", data);
export const signOutPerson = (id: string, data: SignOut) =>
  send<AdminPerson>(person(id) + "/sign-out", "POST", data);
export const makeSignInLink = (id: string) =>
  send<SignInLink>(person(id) + "/sign-in-link", "POST");
export const makeLaptopCode = (id: string) => send<LaptopCode>(person(id) + "/laptop-code", "POST");
export const changePersonKey = (id: string, name: string, key: KeyValue | null) =>
  send<AdminPerson>(
    person(id) + "/keys/" + encodeURIComponent(name),
    key ? "PUT" : "DELETE",
    key ?? undefined,
  );
export const removeMailbox = (id: string) => send<AdminPerson>(person(id) + "/mailbox", "DELETE");

export const getWork = (id: string) => request<Work>(person(id) + "/work");
export const workPdf = (id: string, resume: WorkResume, file: string) =>
  person(id) +
  "/work/resumes/" +
  [resume.profile, resume.run, file].map(encodeURIComponent).join("/");
export const getArchives = () => request<Archive[]>(archives);
export const deleteArchive = (id: string) =>
  send<Archive[]>(archives + "/" + encodeURIComponent(id), "DELETE");
export const getSharedKeys = () => request<SharedKey[]>(shared);
export const changeSharedKey = (provider: string, key: KeyValue | null) =>
  send<SharedKey[]>(
    shared + "/" + encodeURIComponent(provider),
    key ? "PUT" : "DELETE",
    key ?? undefined,
  );
export const getGrantModels = () => request<GrantModel[]>(root + "/models");
export const getServerHealth = () => request<ServerHealth>(server);
export const saveServerSettings = (data: ServerSettings) =>
  send<ServerHealth>(server + "/settings", "PUT", data);
export const askHost = (data: AskHost) => send<ServerHealth>(server + "/tasks", "POST", data);
export const getAdminLog = (before?: number) =>
  request<LogEntry[]>(root + "/log" + (before === undefined ? "" : "?before=" + before));
