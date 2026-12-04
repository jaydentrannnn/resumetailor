import type { ApplicationRow, FitCheck, JobStatus } from "../../../api";
import { StatusMark } from "../../../components/ui";
import { fitChecks, pageStrengths } from "../../../lib/fitSummary";
import { sortedChecks } from "../../../lib/fitTier";
import { TONE_TEXT, type Tone } from "../../../lib/tone";
import { FitChip } from "../FitChip";

const VERDICT_TONE: Record<FitCheck["verdict"], Tone> = {
  fail: "attention",
  warn: "neutral",
  unknown: "muted",
  ok: "ready",
};

/**
 * Fit: the tier and every check behind it (graduation window, sponsorship, years asked
 * for, lane, location, skills), the must-haves the tailored page shows, and what
 * screening flagged without rejecting. Missing skills are in the report below, so they
 * are not repeated here. Nothing when there is none of these.
 */
export function FitNotes({ app, job }: { app: ApplicationRow; job: JobStatus | null }) {
  const strengths = pageStrengths(job?.report?.coverage_funnel);
  const checks = fitChecks(app);
  const fit = app.fit;
  if (!fit && !strengths.length && !checks.length) return null;
  return (
    <div className="mt-5 border-t border-line pt-4 text-sm">
      <div className="flex items-center gap-2">
        <p className="font-semibold text-ink">Fit</p>
        {fit && <FitChip fit={fit} />}
      </div>
      {fit && (
        <ul className="mt-2 space-y-1" aria-label="Fit checks">
          {sortedChecks(fit).map((check) => (
            <li key={check.name} className="flex items-start gap-2 text-ink-2">
              <span className={`mt-0.5 shrink-0 ${TONE_TEXT[VERDICT_TONE[check.verdict]]}`}>
                <StatusMark tone={VERDICT_TONE[check.verdict]} />
              </span>
              <span className={check.verdict === "unknown" ? "text-ink-muted" : undefined}>
                {check.detail}
              </span>
            </li>
          ))}
        </ul>
      )}
      {strengths.length > 0 && (
        <p className="mt-2 text-ink-2">
          <span className="text-ink-muted">Required skills the page shows: </span>
          {strengths.join(", ")}
        </p>
      )}
      {checks.length > 0 && (
        <>
          <p className="mt-2 text-ink-muted">Worth checking before you apply</p>
          <ul className="mt-1 list-disc space-y-1 pl-5 text-ink-muted">
            {checks.map((check) => (
              <li key={check}>{check}</li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}
