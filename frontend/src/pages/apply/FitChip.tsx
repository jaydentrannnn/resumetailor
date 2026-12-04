import type { ApplicationFit } from "../../api";
import { StatusChip } from "../../components/ui";
import { DetailChip } from "../../components/ui/DetailChip";
import { TIER_TONE, tierChipText, tierReason } from "../../lib/fitTier";

/** The row's fit tier as a chip; hover, focus or tap shows why it sits there. */
export function FitChip({ fit }: { fit?: ApplicationFit | null }) {
  if (!fit) return <span className="text-xs text-ink-muted">—</span>;
  const reason = tierReason(fit);
  const text = tierChipText(fit.tier);
  return reason ? (
    <DetailChip tone={TIER_TONE[fit.tier]} detail={reason} label="Why this tier">
      {text}
    </DetailChip>
  ) : (
    <StatusChip tone={TIER_TONE[fit.tier]}>{text}</StatusChip>
  );
}
