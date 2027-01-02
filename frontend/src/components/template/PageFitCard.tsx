import { Tile } from "../ui";
import { useEffect, useState } from "react";
import {
  calibrateTemplate,
  calibrationJob,
  followCalibration,
  type CalibrationInfo,
} from "../../api";
import { describe } from "../../lib/errors";
import { useToast } from "../../lib/toast";
import { useTemplateState } from "../../state/templateState";
import { Button, Stat, StatusChip } from "../ui";
import { FullOnly } from "../FullOnly";

/**
 * "Page fit tuning": how precisely the app knows this template's line width and page
 * length, when that was measured, and a button to measure it again.
 */
export function PageFitCard({ calibration }: { calibration: CalibrationInfo }) {
  const { refresh, uploading, libraryBusy } = useTemplateState();
  const toast = useToast();
  const [running, setRunning] = useState(false);
  const [log, setLog] = useState<string | null>(null);
  const tuned = calibration.source !== "fallback" && !!calibration.calibrated_at;
  const status = !tuned ? "Not tuned yet" : calibration.stale ? "Out of date" : "Tuned";

  async function show(result: Awaited<ReturnType<typeof calibrateTemplate>>) {
    setLog([result.log, ...result.warnings.map((w) => `warning: ${w}`)].join("\n").trim());
    if (result.ok) toast.success("Page fit tuned for this template");
    else toast.error("Couldn't tune page fit", result.log.split("\n")[0]);
    await refresh();
  }

  async function tune() {
    setRunning(true);
    try {
      await show(await calibrateTemplate());
    } catch (reason) {
      const message = describe(reason).detail;
      setLog(message);
      toast.error("Couldn't tune page fit", message);
    } finally {
      setRunning(false);
    }
  }

  useEffect(() => {
    let cancelled = false;
    void calibrationJob()
      .then(async (job) => {
        if (cancelled) return;
        if (job.state === "running") {
          setRunning(true);
          try {
            const result = await followCalibration(job);
            if (!cancelled) await show(result);
          } catch (reason) {
            if (!cancelled) {
              const message = describe(reason).detail;
              setLog(message);
              toast.error("Couldn't tune page fit", message);
            }
          } finally {
            if (!cancelled) setRunning(false);
          }
        } else if (job.state === "error" && job.error) {
          setLog(job.error);
        } else if (job.state === "done" && job.result) {
          setLog(
            [job.result.log, ...job.result.warnings.map((w) => `warning: ${w}`)].join("\n").trim(),
          );
        }
      })
      .catch(() => {
        /* The card still shows the last saved measurement. */
      });
    return () => {
      cancelled = true;
    };
    // Resume only the measurement that was already running when the page opened.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <Tile>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="rt-tile-title">Page fit tuning</h2>
            <StatusChip tone={!tuned || calibration.stale ? "attention" : "done"}>
              {status}
            </StatusChip>
          </div>
          <p className="mt-1 text-sm text-ink-muted">
            The app measures how much text fits on a line and a page of this template, so it can
            keep your resume to the page count you ask for. Tune it again after switching templates
            or installing fonts.
          </p>
        </div>
      </div>
      <div className="mt-5 flex flex-wrap items-center justify-between gap-4">
        {/* The measured numbers mean something only to whoever debugs a fit: Full view. */}
        <FullOnly>
          <div className="flex flex-wrap gap-x-10 gap-y-4">
            <Stat value={calibration.lines_per_page} label="lines per page" />
            <Stat value={calibration.chars_per_line} label="characters per line" />
          </div>
        </FullOnly>
        <Button
          variant={tuned && !calibration.stale ? "secondary" : "primary"}
          size="xl"
          loading={running}
          disabled={uploading || libraryBusy}
          onClick={() => void tune()}
        >
          {running ? "Measuring…" : "Tune page fit"}
        </Button>
      </div>
      {tuned && calibration.calibrated_at && (
        <p className="mt-4 font-mono text-xs text-ink-muted">
          Measured {new Date(calibration.calibrated_at).toLocaleString()}.
        </p>
      )}
      {calibration.message && <p className="mt-2 text-sm text-attn">{calibration.message}</p>}
      {log && (
        <FullOnly>
          <details className="mt-2 text-xs text-ink-muted">
            <summary className="cursor-pointer">Measurement log</summary>
            <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap">{log}</pre>
          </details>
        </FullOnly>
      )}
    </Tile>
  );
}
