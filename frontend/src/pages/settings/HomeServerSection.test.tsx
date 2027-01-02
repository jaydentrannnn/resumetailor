// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, onTestFinished, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import type { ApplicationRow } from "../../api";
import { onAppEvent } from "../../lib/appEvents";
import { operationHeadline } from "../../lib/applyPage";
import { applicationColumns } from "../apply/applicationColumns";
import { HomeServerSection } from "./HomeServerSection";
import { ServerMode } from "../../state/serverMode";
import { SettingsPage } from "./SettingsPage";

const api = vi.hoisted(() => ({
  getHomeServer: vi.fn(),
  connectHomeServer: vi.fn(),
  disconnectHomeServer: vi.fn(),
  syncHomeServer: vi.fn(),
  getComponents: vi.fn(),
  addComponent: vi.fn(),
}));
const unsaved = vi.hoisted(() => vi.fn(() => false));
const confirm = vi.hoisted(() => vi.fn());
vi.mock("../../api", async (original) => ({
  ...(await original<typeof import("../../api")>()),
  ...api,
}));
vi.mock("../../lib/useUnsavedEdits", async (original) => ({
  ...(await original<typeof import("../../lib/useUnsavedEdits")>()),
  useUnsavedEdits: unsaved,
}));
vi.mock("../../state/confirmState", () => ({ useConfirm: () => ({ confirm }) }));
vi.mock("../../state/runState", () => ({
  useRunState: () => ({ config: { server: true }, settings: {} }),
}));
vi.mock("./AiSection", () => ({ AiSection: () => <span>Models</span> }));
vi.mock("../../lib/useMediaQuery", () => ({ WIDE: "", useMediaQuery: () => true }));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  unsaved.mockReturnValue(false);
});

const connected = {
  linked: true,
  address: "https://home.example",
  server_profile: "My profile",
  backup: "",
  backup_on: "",
  other_version: "",
  last_sync: "",
  message: "",
  waiting: 0,
  applications: 0,
  pending_changes: 0,
};

/** Called for every "the app moved" event in this test. */
function moves() {
  const seen = vi.fn();
  onTestFinished(onAppEvent("rt:home-server-changed", seen));
  return seen;
}

it("asks for the notice, then which copy to keep, and connects with that answer", async () => {
  const moved = moves();
  const held = { name: "Sam", entries: 1, template: true, changed_at: "2027-01-01T10:00:00Z" };
  const choice = { here: held, server: { ...held, name: "Lee", entries: 4, template: false } };
  api.getHomeServer.mockResolvedValue({ linked: false });
  api.connectHomeServer
    .mockResolvedValueOnce({ linked: false, notice_needed: true, choice: null })
    .mockResolvedValueOnce({ linked: false, notice_needed: false, choice })
    .mockResolvedValueOnce(connected);
  render(<HomeServerSection />);
  const input = await screen.findByLabelText("Connection code");
  expect(input).toHaveProperty("type", "password");
  fireEvent.change(input, { target: { value: " sample code " } });
  fireEvent.click(screen.getByRole("button", { name: "Connect" }));
  fireEvent.click(await screen.findByRole("button", { name: "Accept and connect" }));
  expect(await screen.findByText("Sam · 1 entry · with a template")).toBeTruthy();
  expect(screen.getByText("Lee · 4 entries · no template")).toBeTruthy();
  expect(moved).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Keep the server’s" }));
  await waitFor(() => expect(moved).toHaveBeenCalledOnce());
  expect(api.connectHomeServer.mock.calls).toEqual([
    ["sample code", undefined],
    ["sample code", { accept_notice: true }],
    ["sample code", { keep: "server" }],
  ]);
});

it("says why a code was refused and keeps it", async () => {
  const moved = moves();
  api.getHomeServer.mockResolvedValue({ linked: false });
  api.connectHomeServer.mockRejectedValue(new Error("Check the code"));
  render(<HomeServerSection />);
  const input = await screen.findByLabelText("Connection code");
  fireEvent.change(input, { target: { value: "wrong" } });
  fireEvent.click(screen.getByRole("button", { name: "Connect" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Check the code");
  expect(input).toHaveProperty("value", "wrong");
  expect(moved).not.toHaveBeenCalled();
});

it("syncs, and goes back to this computer only when confirmed", async () => {
  const moved = moves();
  api.getHomeServer.mockResolvedValue({ ...connected, backup: "Mine", backup_on: "here" });
  api.syncHomeServer.mockResolvedValue({ ...connected, message: "Could not reach your server." });
  const part = { id: "libreoffice", installed: false, state: "idle" };
  api.getComponents.mockResolvedValue({ pdf: { ready: false }, parts: [part] });
  render(<HomeServerSection />);
  expect((await screen.findByRole("link")).getAttribute("href")).toBe("https://home.example");
  expect(screen.getByText("My profile")).toBeTruthy();
  expect(screen.getByRole("status").textContent).toContain("saved here as the profile “Mine”");
  fireEvent.click(screen.getByRole("button", { name: "Sync now" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Could not reach");
  confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
  const button = screen.getByRole("button", { name: "Run on this computer" });
  fireEvent.click(button);
  await waitFor(() => expect(confirm).toHaveBeenCalledOnce());
  expect(api.disconnectHomeServer).not.toHaveBeenCalled();
  fireEvent.click(button);
  await waitFor(() => expect(moved).toHaveBeenCalledOnce());
  expect(api.disconnectHomeServer).toHaveBeenCalledOnce();
  expect(api.addComponent).toHaveBeenCalledWith("libreoffice");
});

it("waits for unsaved edits before it moves", async () => {
  unsaved.mockReturnValue(true);
  api.getHomeServer.mockResolvedValue(connected);
  render(<HomeServerSection />);
  const button = await screen.findByRole("button", { name: "Run on this computer" });
  expect(button).toHaveProperty("disabled", true);
  expect(screen.getByText(/Save or discard your edits/)).toBeTruthy();
});

it("hides even a direct link on a server", () => {
  render(
    <ServerMode.Provider value>
      <MemoryRouter initialEntries={["/settings?tab=home-server"]}>
        <SettingsPage />
      </MemoryRouter>
    </ServerMode.Provider>,
  );
  expect(screen.queryByText("Where it runs")).toBeNull();
  expect(screen.getByText("Models")).toBeTruthy();
  expect(api.getHomeServer).not.toHaveBeenCalled();
});

it("shows the remote status or problem until ready", () => {
  const message = "Sent 1 to your home server.";
  expect(operationHeadline({ stage: "home_server", message } as never)).toBe(message);
  const column = applicationColumns({
    scope: "queue",
    actions: {} as never,
    extraColumns: [],
    navigate: vi.fn(),
  }).find((c) => c.id === "status")!;
  const cell = (problem: string, status = "discovered") =>
    column.cell({
      status,
      preparation_eligible: true,
      link: { requested_at: "today", other_status: "tailoring", problem },
    } as ApplicationRow);
  const view = render(<>{cell("")}</>);
  expect(screen.getByText("On your home server")).toBeTruthy();
  expect(screen.getByText("Preparing")).toBeTruthy();
  view.rerender(<>{cell("Check your resume")}</>);
  expect(screen.getByText("Check your resume")).toBeTruthy();
  view.rerender(<>{cell("", "ready")}</>);
  expect(screen.queryByText("On your home server")).toBeNull();
});
