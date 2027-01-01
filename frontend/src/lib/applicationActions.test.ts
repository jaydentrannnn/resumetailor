import { describe, expect, it } from "vitest";
import type { ApplicationRow } from "../api";
import { bulkMarkable, canMark, laptopStep, nextAction } from "./applicationActions";

const row = (status: string, patch: Partial<ApplicationRow> = {}): ApplicationRow =>
  ({
    source_job_id: status,
    company: "Acme",
    role: "Engineer",
    status,
    archived_at: null,
    job_id: "run-1",
    preparation_eligible: true,
    ...patch,
  }) as ApplicationRow;

const tab = { browser_target_id: "t1" } as ApplicationRow["fill"];

describe("on a home server", () => {
  const link = (patch: object) =>
    ({ run_id: "run-1", taken_at: "2027-01-01T00:00:00Z", other_status: "", ...patch }) as never;

  it("sends a ready row to the laptop app instead of offering Fill", () => {
    expect(laptopStep(row("ready"))).toBe("Fill it in your laptop app");
    const blocked = row("ready", {
      preparation_eligible: false,
      preparation_reasons: ["resume_missing"],
    });
    expect(laptopStep(blocked)).toBeNull();
    expect(nextAction(blocked, null, false, true)).toBe("review");
    expect(nextAction(row("ready"), null, false, true)).toBe("view");
    expect(nextAction(row("awaiting_review", { fill: tab }), new Set(["t1"]), false, true)).toBe(
      "view",
    );
    expect(nextAction(row("screened_in", { job_id: null }), null, false, true)).toBe("prepare");
  });

  it("says a taken row is on the laptop, and where it stands there", () => {
    expect(laptopStep(row("ready", { link: link({}) }))).toBe("On your laptop");
    expect(laptopStep(row("ready", { link: link({ other_status: "awaiting_review" }) }))).toMatch(
      /^On your laptop · (?!awaiting_review)/,
    );
    // A newer run here is offered to the laptop again.
    expect(laptopStep(row("ready", { link: link({ run_id: "old" }) }))).toBe(
      "Fill it in your laptop app",
    );
  });
});

describe("nextAction", () => {
  it.each([
    ["ready", {}, null, "fill"],
    ["awaiting_review", { fill: tab }, new Set(["t1"]), "continue"],
    ["awaiting_review", {}, null, "review"],
    ["tailor_failed", { retry_kind: "tailor" }, null, "retry"],
    ["submitted", {}, null, "view"],
    ["ready", { archived_at: "2026-10-01T00:00:00Z" }, null, "view"],
    // A found posting with no tailored files: the row itself offers the tailoring step.
    ["screened_in", { job_id: null }, null, "prepare"],
    ["tailoring", { job_id: null }, null, "view"],
    ["screened_in", { job_id: null, archived_at: "2026-10-01T00:00:00Z" }, null, "view"],
  ] as const)("%s %j → %s", (status, patch, openTabs, expected) => {
    expect(nextAction(row(status, patch as Partial<ApplicationRow>), openTabs)).toBe(expected);
  });

  it("reviews a ready row the server won't fill", () => {
    const blocked = row("ready", {
      preparation_eligible: false,
      preparation_reasons: ["resume_missing"],
    });
    expect(nextAction(blocked, null)).toBe("review");
  });
});

describe("marking", () => {
  it("offers Mark submitted on every unfinished row, a filling one included", () => {
    expect(canMark(row("filling"))).toBe(true);
    expect(canMark(row("tailoring"))).toBe(true);
    expect(canMark(row("skipped"))).toBe(false);
    expect(canMark(row("ready", { archived_at: "2026-10-01T00:00:00Z" }))).toBe(false);
  });

  it("leaves held and finished rows out of a bulk mark", () => {
    const rows = [row("ready"), row("filling"), row("submitted")];
    expect(bulkMarkable(rows, new Set(["filling"])).map((item) => item.status)).toEqual(["ready"]);
  });
});
