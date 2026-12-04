import type { ApplicationFit, FitCheck, FitTier } from "../api";
import type { Tone } from "./tone";

/** Tier names as the student reads them; the letter stays in the chip for sorting by eye. */
export const TIER_LABEL: Record<FitTier, string> = {
  A: "Strong fit",
  B: "Possible fit",
  C: "Long shot",
};

/** A = ready (green dot), B = neutral, C = attention: existing tones, no new colours. */
export const TIER_TONE: Record<FitTier, Tone> = { A: "ready", B: "neutral", C: "attention" };

/** Title families the fit check knows (`fit.LANES`), in the order the settings list them. */
export const LANE_OPTIONS: [string, string][] = [
  ["backend_swe", "Backend / software"],
  ["ml", "Machine learning / AI"],
  ["data", "Data"],
  ["frontend", "Frontend / mobile"],
];

const RANK: Record<FitCheck["verdict"], number> = { fail: 0, warn: 1, unknown: 2, ok: 3 };

/** Every check, problems first: fails, then warnings, then unknowns, then passes. */
export function sortedChecks(fit: ApplicationFit): FitCheck[] {
  return [...fit.checks].sort((a, b) => RANK[a.verdict] - RANK[b.verdict]);
}

/** Why a row sits in its tier: the fails and warnings, one per line ("" when none). */
export function tierReason(fit: ApplicationFit): string {
  const problems = sortedChecks(fit).filter((c) => c.verdict === "fail" || c.verdict === "warn");
  if (problems.length) return problems.map((c) => c.detail).join("\n");
  return fit.tier === "A" ? "Nothing in the posting rules you out, and your skills match." : "";
}

/** The chip's text, e.g. "A · Strong fit". */
export const tierChipText = (tier: FitTier) => `${tier} · ${TIER_LABEL[tier]}`;

/** The fit settings in one line, for the collapsed filters tile (defaults as `fit.py`). */
export function fitSettingsSummary(screen: {
  lanes?: string[];
  max_years?: number;
  tier_a_coverage?: number;
}): string {
  const coverage = Math.round((screen.tier_a_coverage ?? 0.7) * 100);
  const years = screen.max_years ?? 2;
  const names = LANE_OPTIONS.filter(([id]) => screen.lanes?.includes(id)).map(([, l]) => l);
  return [
    `Strong at ${coverage}% skill match`,
    `long shot past ${years} ${years === 1 ? "year's" : "years'"} experience`,
    names.length ? `lanes: ${names.join(", ")}` : "any lane",
  ].join(" · ");
}
