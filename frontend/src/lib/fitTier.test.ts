import { describe, expect, it } from "vitest";
import type { ApplicationFit } from "../api";
import {
  TIER_TONE,
  fitSettingsSummary,
  sortedChecks,
  tierChipText,
  tierReason,
} from "./fitTier";

const fit = (over: Partial<ApplicationFit> = {}): ApplicationFit => ({
  tier: "B",
  coverage: 0.6,
  checks: [
    { name: "coverage", verdict: "ok", detail: "Your resume shows 6 of 10 must-have skills." },
    { name: "sponsorship", verdict: "unknown", detail: "Sponsorship not mentioned." },
    { name: "grad_window", verdict: "fail", detail: "Asks for graduation in 2028." },
    { name: "experience", verdict: "warn", detail: "Asks for 2 years." },
  ],
  ...over,
});

describe("fit tiers", () => {
  it("colours A, B and C with existing tones", () => {
    expect(TIER_TONE).toEqual({ A: "ready", B: "neutral", C: "attention" });
    expect(tierChipText("C")).toBe("C · Long shot");
  });

  it("summarises the fit settings in one line", () => {
    expect(fitSettingsSummary({})).toBe(
      "Strong at 70% skill match · long shot past 2 years' experience · any lane",
    );
    expect(fitSettingsSummary({ lanes: ["ml", "backend_swe"], max_years: 1, tier_a_coverage: 0.8 }))
      .toBe(
        "Strong at 80% skill match · long shot past 1 year's experience · " +
          "lanes: Backend / software, Machine learning / AI",
      );
  });

  it("lists problems first", () => {
    expect(sortedChecks(fit()).map((c) => c.verdict)).toEqual(["fail", "warn", "unknown", "ok"]);
  });

  it("explains a tier by its fails and warnings", () => {
    expect(tierReason(fit())).toBe("Asks for graduation in 2028.\nAsks for 2 years.");
    const clean = fit({ tier: "A", checks: [fit().checks[0]] });
    expect(tierReason(clean)).toMatch(/Nothing in the posting rules you out/);
    expect(tierReason(fit({ checks: [fit().checks[1]] }))).toBe("");
  });
});
