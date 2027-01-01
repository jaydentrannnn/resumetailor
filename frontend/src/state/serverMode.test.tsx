// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it } from "vitest";
import type { ApplicationRow } from "../api";
import { applicationColumns } from "../pages/apply/applicationColumns";
import type { FieldContext } from "../pages/profile/fieldContext";
import { ProfileField } from "../pages/profile/ProfileField";
import { ServerMode } from "./serverMode";

afterEach(cleanup);

const actions = {
  busy: false,
  openTabs: null,
  browserUsable: true,
  held: new Map(),
  waiting: new Map(),
  detail: () => "/applications/one",
} as unknown as Parameters<typeof applicationColumns>[0]["actions"];

const row = {
  source_job_id: "one",
  company: "Example",
  role: "Intern",
  status: "ready",
  archived_at: null,
  job_id: "run-1",
  preparation_eligible: true,
  sources: [],
} as unknown as ApplicationRow;

function renderAction(server: boolean | null) {
  const column = applicationColumns({
    scope: "queue",
    actions,
    extraColumns: [],
    navigate: () => undefined,
    simple: false,
  }).find((c) => c.id === "actions")!;
  render(
    <MemoryRouter>
      <ServerMode.Provider value={server}>{column.cell(row)}</ServerMode.Provider>
    </MemoryRouter>,
  );
}

describe("a ready row's next step", () => {
  it("is Fill on a laptop", () => {
    renderAction(false);
    expect(screen.getByRole("button", { name: /^Fill/ })).toBeTruthy();
  });

  it("points at the laptop app on a server", () => {
    renderAction(true);
    expect(screen.getByText("Fill it in your laptop app")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Fill/ })).toBeNull();
  });
});

it.each([
  [false, 1],
  [true, 0],
])("asks for the Workday password only on a laptop (server: %s)", (server, inputs) => {
  const ctx = {
    draft: { workday_password: "" },
    errors: {},
    gapFields: new Set(),
    defaults: {},
    fallbacks: {},
    passwordSet: false,
  } as unknown as FieldContext;
  const { container } = render(
    <ServerMode.Provider value={server}>
      <ProfileField name="workday_password" ctx={ctx} />
    </ServerMode.Provider>,
  );
  expect(container.querySelectorAll("input")).toHaveLength(inputs);
});
