import type { Page } from "@playwright/test";
import type { Account, AdminPerson, ServerHealth, Work } from "../src/api";
import { DEFAULT_SETTINGS } from "../src/state/runDefaults";

const ago = (minutes: number) => new Date(Date.now() - minutes * 60000).toISOString();
const models = [
  { id: "gemini-2.5-flash", provider: "gemini", input_usd: 0.3, output_usd: 2.5 },
  { id: "claude-haiku-4", provider: "anthropic", input_usd: 1, output_usd: 5 },
];

export async function homeServer(page: Page, mode: "admin" | "member" | "notice") {
  const admin = mode === "admin";
  const account: Account = {
    server: true,
    name: admin ? "Alex" : "Mina",
    role: admin ? "admin" : "member",
    admin_page: admin,
    notice_needed: mode === "notice",
    ai: { access: "granted", models: models.map((m) => m.id), monthly_usd: 5, used_usd: 1.25 },
    mail_allowed: admin,
    job_search_allowed: admin,
    nightly_allowed: admin,
    nightly_limit: 8,
    storage_mb: 2048,
    storage_used_mb: 135,
  };
  const member: AdminPerson = {
    id: "m1",
    name: "Mina",
    email: "mina@example.test",
    role: "member",
    status: "active",
    created_at: ago(6000),
    last_seen_at: ago(12),
    browsers: 2,
    laptop: true,
    notice_accepted_at: ago(5900),
    permissions: {
      ai: "own",
      models: [],
      monthly_usd: 5,
      nightly: true,
      nightly_limit: 8,
      jobs_at_once: 2,
      mail: true,
      job_search: true,
      storage_mb: 2048,
    },
    used_usd: 1.25,
    used_requests: 23,
    keys: [
      { name: "GEMINI_API_KEY", label: "Gemini", set: true },
      { name: "ANTHROPIC_API_KEY", label: "Anthropic", set: false },
    ],
    mailbox: true,
    storage_used_mb: 135,
    jobs_running: 1,
    jobs_waiting: 1,
    last_nightly: { at: ago(462), error: "" },
    last_mail_check: { at: ago(20), error: "" },
    last_error: { at: null, error: "" },
    me: false,
  };
  const people: AdminPerson[] = [
    {
      ...member,
      id: "owner",
      name: "Alex",
      role: "admin",
      me: true,
      last_seen_at: ago(0),
      jobs_running: 0,
      jobs_waiting: 0,
    },
    member,
    {
      ...member,
      id: "m2",
      name: "Sasha",
      permissions: { ...member.permissions, ai: "granted", models: [models[0].id] },
      last_seen_at: ago(125),
      jobs_running: 0,
      jobs_waiting: 0,
      last_mail_check: { at: ago(60), error: "Password expired" },
    },
    {
      ...member,
      id: "m3",
      name: "Jules",
      status: "paused",
      last_seen_at: ago(4000),
      jobs_running: 0,
      jobs_waiting: 0,
    },
  ];
  const server: ServerHealth = {
    version: "v1.17.0",
    started_at: ago(7000),
    memory_mb: 386,
    memory_limit_mb: 2048,
    data_mb: 637,
    pdf_ok: true,
    used_usd: 3.56,
    settings: { jobs_at_once: 3 },
    jobs: [
      {
        person: "Mina",
        company: "Northwind",
        role: "Data analyst",
        status: "running",
        nightly: false,
        since: ago(3),
      },
      {
        person: "Mina",
        company: "Acme",
        role: "Developer",
        status: "queued",
        nightly: true,
        since: ago(1),
      },
    ],
    host: {
      reported_at: ago(1),
      last_backup_at: ago(480),
      backup_error: "",
      disk_free_gb: 124,
      disk_total_gb: 256,
      backup_free_gb: 80,
      can_roll_back: true,
      task: null,
    },
  };
  const work: Work = {
    person: "Mina",
    profiles: [
      {
        id: "p1",
        label: "Data science",
        resumes: [
          {
            profile: "p1",
            run: "run 1",
            company: "Northwind",
            role: "Data analyst",
            status: "done",
            created_at: ago(180),
            files: ["resume.pdf", "cover.pdf"],
          },
        ],
        applications: [
          {
            profile: "p1",
            id: "a1",
            company: "Northwind",
            role: "Data analyst",
            location: "Remote",
            status: "submitted",
            posting_url: "https://example.test/jobs/1",
            found_at: ago(200),
            sent_at: ago(120),
          },
        ],
      },
    ],
  };
  const traffic: string[] = [];
  const keys = [
    { provider: "gemini", label: "Gemini", set: true },
    { provider: "anthropic", label: "Anthropic", set: false },
  ];
  const archive = {
    id: "removed",
    name: "Vera",
    removed_at: ago(5000),
    delete_on: ago(-520600),
    size_mb: 241,
  };
  let settings = structuredClone(DEFAULT_SETTINGS);
  let offline = false;
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith("/api/")) traffic.push(path);
  });
  await page.route("**/api/config", async (route) => {
    const response = await route.fetch();
    await route.fulfill({ json: { ...(await response.json()), server: true } });
  });
  await page.route("**/api/settings", async (route) => {
    if (route.request().method() === "PUT") settings = route.request().postDataJSON().settings;
    await route.fulfill({ json: { workspace_id: "default", seeded: false, settings } });
  });
  await page.route("**/api/account**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/accept-notice")) account.notice_needed = false;
    await route.fulfill({
      json: path.endsWith("/sign-out") ? { sign_out_url: "/signed-out" } : account,
    });
  });
  await page.route("**/signed-out", (route) => route.fulfill({ body: "Signed out" }));
  await page.route("**/api/admin/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname.slice("/api/admin/".length);
    const reply = (json: unknown) => route.fulfill({ json });
    switch (path) {
      case "people":
        return reply(people);
      case "people/m1":
        if (req.method() === "DELETE") {
          expectRemoval(req.postDataJSON().confirm);
          people.splice(1, 1);
          return reply(archive);
        }
        Object.assign(member, req.postDataJSON());
        return reply(member);
      case "people/m1/work":
        return reply(work);
      case "people/m1/sign-in-link":
        return reply({ url: "https://example.test/one-use", expires_at: ago(-60) });
      case "people/m1/laptop-code":
        return reply({ code: "sample-code" });
      case "people/m1/sign-out":
        member.browsers = 0;
        return reply(member);
      case "models":
        return reply(models);
      case "server/settings":
        server.settings = req.postDataJSON();
        return reply(server);
      case "server/tasks":
        server.host.task = {
          action: req.postDataJSON().action,
          state: "running",
          asked_at: ago(0),
          finished_at: null,
          message: "",
        };
        offline = true;
        return reply(server);
      case "server":
        if (offline) {
          offline = false;
          return route.abort();
        }
        if (server.host.task) server.host.task.state = "done";
        return reply(server);
      case "shared-keys":
        return reply(keys);
      case "shared-keys/anthropic":
        keys[1].set = req.method() === "PUT";
        return reply(keys);
      case "archives":
        return reply([archive]);
      case "archives/removed":
        return reply([]);
      case "log":
        return reply([
          {
            id: 11,
            at: ago(1),
            admin_name: "Alex",
            action: "opened_work",
            person_id: "m1",
            person_name: "Mina",
            detail: "Resumes and applications",
          },
        ]);
      default:
        return route.fulfill({ status: 404, json: { detail: path } });
    }
  });
  return { traffic, member, account, server, settings: () => settings };
}
function expectRemoval(name: string) {
  if (name !== "Mina") throw Error("Wrong confirmation");
}
