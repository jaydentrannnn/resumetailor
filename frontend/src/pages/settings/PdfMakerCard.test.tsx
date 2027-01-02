// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { ComponentPart, ComponentsInfo } from "../../api";
import { PdfMakerCard } from "./PdfMakerCard";

const api = vi.hoisted(() => ({
  getComponents: vi.fn(),
  addComponent: vi.fn(),
  cancelComponent: vi.fn(),
  removeComponent: vi.fn(),
  choosePdfEngine: vi.fn(),
}));
const confirm = vi.hoisted(() => vi.fn());
vi.mock("../../api", async (original) => ({
  ...(await original<typeof import("../../api")>()),
  ...api,
}));
vi.mock("../../state/confirmState", () => ({ useConfirm: () => ({ confirm }) }));

const part: ComponentPart = {
  id: "libreoffice",
  installed: false,
  state: "idle",
  done_bytes: 0,
  total_bytes: 0,
  error: "",
  download_bytes: 373_121_024,
};
let info: ComponentsInfo;

beforeEach(() => {
  info = {
    pdf: { engine: "soffice", ready: false, word: false, libreoffice: false },
    parts: [part],
  };
  api.getComponents.mockImplementation(async () => info);
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it("adds LibreOffice where there is nothing that makes PDFs", async () => {
  api.addComponent.mockImplementation(async () => {
    info = {
      ...info,
      parts: [{ ...part, state: "downloading", done_bytes: 120e6, total_bytes: 373e6 }],
    };
  });
  render(<PdfMakerCard />);
  expect(await screen.findByText("Missing")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Add LibreOffice (373 MB)" }));
  expect((await screen.findByRole("status")).textContent).toBe("Downloading: 120 of 373 MB");
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(api.cancelComponent).toHaveBeenCalledWith("libreoffice"));
});

it("says what went wrong and offers another try", async () => {
  info.parts = [
    { ...part, state: "error", error: "Free up 2.6 GB of disk space, then try again." },
  ];
  render(<PdfMakerCard />);
  expect((await screen.findByRole("alert")).textContent).toContain("Free up 2.6 GB");
  expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
});

it("lets somebody with both choose, and remove the app's own copy", async () => {
  info = {
    pdf: { engine: "soffice", ready: true, word: true, libreoffice: true },
    parts: [{ ...part, installed: true }],
  };
  api.choosePdfEngine.mockResolvedValue(info);
  confirm.mockResolvedValue(true);
  render(<PdfMakerCard />);
  fireEvent.click(await screen.findByRole("radio", { name: "Word" }));
  await waitFor(() => expect(api.choosePdfEngine).toHaveBeenCalledWith("word"));
  fireEvent.click(screen.getByRole("button", { name: "Remove" }));
  await waitFor(() => expect(api.removeComponent).toHaveBeenCalledWith("libreoffice"));
});

it("shows nothing where the computer cannot add anything and has what it needs", async () => {
  info = { pdf: { engine: "soffice", ready: true, word: false, libreoffice: true }, parts: [] };
  const { container } = render(<PdfMakerCard />);
  await waitFor(() => expect(api.getComponents).toHaveBeenCalled());
  expect(container.textContent).toBe("");
});
