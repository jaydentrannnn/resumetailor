// @vitest-environment jsdom
import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ApplicationRow } from "../../api";
import { applicationColumns } from "./applicationColumns";

const actions = {} as Parameters<typeof applicationColumns>[0]["actions"];
const ids = (simple: boolean, scope: "queue" | "review" | "archive", extra: string[] = []) =>
  applicationColumns({ scope, actions, extraColumns: extra, navigate: vi.fn(), simple }).map(
    (column) => column.id,
  );

describe("applicationColumns in Simple view", () => {
  it("leads In progress with fit and match and drops Platform and optional columns", () => {
    expect(ids(true, "queue", ["salary"])).toEqual([
      "fit",
      "coverage",
      "company",
      "role",
      "posted_at",
      "status",
      "actions",
    ]);
  });

  it("keeps every column in Full view", () => {
    expect(ids(false, "queue", ["salary"])).toEqual([
      "company",
      "role",
      "ats",
      "posted_at",
      "fit",
      "coverage",
      "status",
      "salary",
      "actions",
    ]);
  });

  it("keeps the reason and waiting time on Needs you", () => {
    expect(ids(true, "review")).toEqual(["company", "role", "status", "status_at", "actions"]);
  });
});

describe("a posting sent to the home server", () => {
  function statusCell(status: string, link: object) {
    const column = applicationColumns({
      scope: "queue",
      actions,
      extraColumns: [],
      navigate: vi.fn(),
    }).find(({ id }) => id === "status")!;
    const row = { status, link: { requested_at: "2027-01-01", other_status: "", ...link } };
    return render(<>{column.cell(row as unknown as ApplicationRow)}</>).container.textContent;
  }

  it("shows the server's status, or its problem", () => {
    expect(statusCell("jd_fetched", { other_status: "tailoring" })).toMatch(
      /On your home server.*Preparing/,
    );
    expect(statusCell("jd_fetched", { problem: "No model is set up." })).toContain(
      "No model is set up.",
    );
  });

  it.each(["ready", "awaiting_review", "submitted"])("shows this computer's status for %s", (s) => {
    expect(statusCell(s, {})).not.toContain("home server");
  });
});
