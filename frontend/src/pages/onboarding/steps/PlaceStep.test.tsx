// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PlaceStep } from "./PlaceStep";

const api = vi.hoisted(() => ({ getComponents: vi.fn(), addComponent: vi.fn() }));
vi.mock("../../../api", async (original) => ({
  ...(await original<typeof import("../../../api")>()),
  ...api,
}));
vi.mock("../../../state/confirmState", () => ({ useConfirm: () => ({ confirm: vi.fn() }) }));
vi.mock("../../../components/ConnectServer", () => ({ ConnectServer: () => <p>Code form</p> }));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

const part = { id: "libreoffice", installed: false, state: "idle", download_bytes: 373121024 };

function show(pdfReady: boolean) {
  api.getComponents.mockResolvedValue({ pdf: { ready: pdfReady }, parts: [part] });
  const onNext = vi.fn(async () => true);
  const move = async (save: () => Promise<boolean>, go: () => Promise<unknown>) => {
    if (await save()) await go();
  };
  const nav = { onNext, onSkip: onNext, move, saving: false, saveRef: { current: vi.fn() } };
  render(<PlaceStep nav={nav} />);
  return onNext;
}

it("starts the LibreOffice download and goes on, where nothing makes PDFs", async () => {
  const onNext = show(false);
  const next = screen.getByRole("button", { name: "Next" });
  expect(next).toHaveProperty("disabled", true);
  fireEvent.click(screen.getByRole("radio", { name: /On this computer/ }));
  expect(await screen.findByText(/373 MB/)).toBeTruthy();
  fireEvent.click(next);
  await waitFor(() => expect(onNext).toHaveBeenCalledOnce());
  expect(api.addComponent).toHaveBeenCalledWith("libreoffice");
});

it("downloads nothing where Word is", async () => {
  const onNext = show(true);
  fireEvent.click(screen.getByRole("radio", { name: /On this computer/ }));
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  await waitFor(() => expect(onNext).toHaveBeenCalledOnce());
  expect(screen.queryByText(/LibreOffice/)).toBeNull();
  expect(api.addComponent).not.toHaveBeenCalled();
});

it("stays on the question until it is connected to a server", () => {
  show(true);
  fireEvent.click(screen.getByRole("radio", { name: /On a server/ }));
  expect(screen.getByText("Code form")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Next" })).toHaveProperty("disabled", true);
});
