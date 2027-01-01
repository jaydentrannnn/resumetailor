// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import type { ApplicationRow } from "../../api";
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
}));
const confirm = vi.hoisted(() => vi.fn());
vi.mock("../../api", async (original) => ({
  ...(await original<typeof import("../../api")>()),
  ...api,
}));
vi.mock("../../state/confirmState", () => ({ useConfirm: () => ({ confirm }) }));
vi.mock("../../state/runState", () => ({
  useRunState: () => ({ config: { server: true }, settings: {} }),
}));
vi.mock("./AiSection", () => ({ AiSection: () => <span>Models</span> }));
vi.mock("../../lib/useMediaQuery", () => ({ WIDE: "", useMediaQuery: () => true }));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it("masks the code, syncs, and keeps the connection until disconnect is confirmed", async () => {
  let state = { linked: false };
  api.getHomeServer.mockImplementation(async () => state);
  api.connectHomeServer.mockImplementation(async () => {
    const linked = { linked: true, address: "https://home.example", server_profile: "My profile" };
    return (state = linked);
  });
  api.syncHomeServer.mockImplementation(async () => {
    const failed = { ...state, message: "Could not reach your server." };
    return (state = failed);
  });
  api.disconnectHomeServer.mockImplementation(async () => (state = { linked: false }));
  render(<HomeServerSection />);
  const input = await screen.findByLabelText("Connection code");
  expect(input).toHaveProperty("type", "password");
  fireEvent.change(input, { target: { value: "sample code" } });
  fireEvent.click(screen.getByRole("button", { name: "Connect" }));
  expect(api.connectHomeServer).toHaveBeenCalledWith("sample code");
  expect((await screen.findByRole("link")).getAttribute("href")).toBe("https://home.example");
  expect(screen.getByText("My profile")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Sync now" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Could not reach");
  confirm.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
  const button = screen.getByRole("button", { name: "Disconnect" });
  fireEvent.click(button);
  await waitFor(() =>
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({
        message: expect.stringContaining("Applications already here stay"),
      }),
    ),
  );
  expect(api.disconnectHomeServer).not.toHaveBeenCalled();
  fireEvent.click(button);
  expect(await screen.findByLabelText("Connection code")).toHaveProperty("value", "");
});

it("hides even a direct link on a server", () => {
  render(
    <ServerMode.Provider value>
      <MemoryRouter initialEntries={["/settings?tab=home-server"]}>
        <SettingsPage />
      </MemoryRouter>
    </ServerMode.Provider>,
  );
  expect(screen.queryByText("Home server")).toBeNull();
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
