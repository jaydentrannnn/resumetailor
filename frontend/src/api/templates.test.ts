// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import {
  activateTemplateLibrary,
  calibrateTemplate,
  calibrationJob,
  followCalibration,
  installDefaultTemplate,
  uploadTemplate,
} from "./templates";

const running = { id: "abc", state: "running" };
const result = {
  ok: true,
  log: "measured",
  warnings: ["check fonts"],
  calibration: { chars_per_line: 95 },
};
const done = { id: "abc", state: "done", result };

function replies(...bodies: unknown[]) {
  const fetch = vi.fn(async () => Response.json(bodies.shift()));
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("starts once, polls until done and stops polling", async () => {
  vi.useFakeTimers();
  const fetch = replies(running, running, done);
  const measurement = calibrateTemplate();
  await vi.advanceTimersByTimeAsync(1);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(fetch).toHaveBeenNthCalledWith(
    1,
    "/api/template/calibrate",
    expect.objectContaining({ method: "POST" }),
  );
  await vi.advanceTimersByTimeAsync(2000);
  expect(await measurement).toEqual(result);
  await vi.advanceTimersByTimeAsync(6000);
  expect(fetch).toHaveBeenCalledTimes(3);
});

it.each([
  { state: "idle", id: null },
  { ...done, id: "another" },
])("does not accept a later run or a restarted app", async (replacement) => {
  replies(running, replacement);
  await expect(calibrateTemplate()).rejects.toThrow("interrupted");
});

it("surfaces a measurement error without undoing an install", async () => {
  const failure = { id: "abc", state: "error", error: "No PDF engine" };
  const build = { ok: true, log: "saved", calibration_job: running };
  replies(running, failure, build, failure);
  await expect(calibrateTemplate()).rejects.toThrow("No PDF engine");
  const saved = await uploadTemplate(new File([], "layout.docx"), {}, { calibrate: true });
  expect(saved.ok).toBe(true);
  expect(saved.calibrationError).toContain("No PDF engine");
  expect(saved.log).toContain("saved");
});

it("resumes a measurement that was already running after a reload", async () => {
  vi.useFakeTimers();
  const fetch = replies(running, done);
  const job = await calibrationJob();
  expect(job).toEqual(running);
  const measurement = followCalibration(job);
  await vi.advanceTimersByTimeAsync(2000);
  expect(await measurement).toEqual(result);
  expect(fetch).toHaveBeenCalledTimes(2);
});

it.each([activateTemplateLibrary, installDefaultTemplate])(
  "waits for optional tuning after switching templates",
  async (install) => {
    replies({ ok: true, log: "saved", info: {}, calibration_job: running }, done);
    const saved = await install("classic", { calibrate: true });
    expect(saved.info?.calibration).toEqual(result.calibration);
    expect(saved.log).toContain("measured");
    expect(saved.log).toContain("check fonts");
  },
);
