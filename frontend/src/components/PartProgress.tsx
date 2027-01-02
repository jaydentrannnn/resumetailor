import type { ComponentPart } from "../api";
import { megabytes, percent, progressLine } from "../lib/components";
import { Button, Meter } from "./ui";

/** One downloadable part: the button that adds it, then its progress, or what went wrong. */
export function PartProgress({
  part,
  label,
  primary = false,
  disabled,
  onAdd,
  onCancel,
}: {
  part: ComponentPart;
  /** "Add LibreOffice" */
  label: string;
  primary?: boolean;
  disabled?: boolean;
  onAdd: () => void;
  onCancel: () => void;
}) {
  const line = progressLine(part);
  if (line)
    return (
      <div className="w-full">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p role="status" className="text-sm tabular-nums">
            {line}
          </p>
          {part.state === "downloading" && (
            <Button variant="plain" size="sm" disabled={disabled} onClick={onCancel}>
              Cancel
            </Button>
          )}
        </div>
        {part.state === "downloading" && (
          <Meter label="Download progress" value={percent(part)} className="mt-2" />
        )}
      </div>
    );
  return (
    <div>
      {part.error && (
        <p role="alert" className="mb-2 text-sm text-danger">
          {part.error}
        </p>
      )}
      <Button variant={primary ? "primary" : "secondary"} disabled={disabled} onClick={onAdd}>
        {part.error ? "Try again" : `${label} (${megabytes(part.download_bytes)})`}
      </Button>
    </div>
  );
}
