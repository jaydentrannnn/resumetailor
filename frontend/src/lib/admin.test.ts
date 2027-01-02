import { describe, expect, it } from "vitest";
import type { HostTask } from "../api";
import { day, hostBusy, monthlyUsage, plainLabel, resumeEstimate, when } from "./admin";

const model = { id: "flash", provider: "gemini", input_usd: 0.3, output_usd: 2.5 };
describe("home server limits", () => {
  it("counts both sides of a typical resume at per-million prices", () => {
    expect(resumeEstimate(5, model)).toBe("About 37 resumes a month");
    expect(resumeEstimate(0.14, model)).toBe("About 1 resume a month");
    expect(resumeEstimate(0.1, model)).toBe("Less than one resume a month");
    expect(resumeEstimate(0, model)).toBe("About 0 resumes a month");
  });
  it("keeps zero and overspent limits visible", () => {
    expect(monthlyUsage(0, 0)).toBe("$0.00 of $0.00");
    expect(monthlyUsage(6.5, 5)).toBe("$6.50 of $5.00");
  });
  it("waits only for requested and running server tasks", () => {
    const task: HostTask = {
      action: "backup",
      asked_at: "2026-10-10",
      finished_at: null,
      message: "",
      state: "asked",
    };
    expect(hostBusy(null)).toBe(false);
    expect(hostBusy(task)).toBe(true);
    expect(hostBusy({ ...task, state: "running" })).toBe(true);
    expect(hostBusy({ ...task, state: "failed" })).toBe(false);
    expect(hostBusy({ ...task, state: "done" })).toBe(false);
    expect(when(null)).toBe("Never");
  });
  it("writes dates and stored labels in plain English", () => {
    expect(day("2027-12-29")).toBe(
      new Date("2027-12-29T12:00:00").toLocaleDateString(undefined, { dateStyle: "medium" }),
    );
    expect(plainLabel("opened_work")).toBe("Opened work");
    expect(plainLabel("awaiting_review")).toBe("Awaiting review");
  });
});
