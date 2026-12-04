import type { ApplySettings } from "../../api";
import { Switch } from "../../components/ui";
import { LANE_OPTIONS } from "../../lib/fitTier";

/** A whole number from a box, clamped to `lo`–`hi`. */
const clamp = (value: string, lo: number, hi: number) =>
  Math.min(hi, Math.max(lo, Math.round(Number(value) || 0)));

/**
 * Fit tier settings (`fit.py`): which title families count as your lane, the years of
 * experience past which a posting is a long shot, the skill match tier A needs, and
 * whether an admitted master's counts as returning to school. Tiers rank and colour
 * postings; none of these hides one.
 */
export function FitSettingsFields({
  apply,
  onChange,
}: {
  apply: ApplySettings;
  onChange: (patch: Partial<ApplySettings>) => void;
}) {
  const screen = apply.screen;
  const lanes = screen.lanes ?? [];
  const set = (patch: Partial<ApplySettings["screen"]>) =>
    onChange({ screen: { ...screen, ...patch } });

  return (
    <div className="space-y-4 text-sm">
      <fieldset>
        <legend className="mb-1.5 font-medium">Your lanes</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-2">
          {LANE_OPTIONS.map(([id, label]) => (
            <label key={id} className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={lanes.includes(id)}
                onChange={(e) =>
                  set({
                    lanes: e.target.checked ? [...lanes, id] : lanes.filter((lane) => lane !== id),
                  })
                }
              />
              {label}
            </label>
          ))}
        </div>
        <p className="mt-1 text-xs text-ink-muted">
          Postings outside the lanes you tick are never tier A. None ticked: every title counts.
        </p>
      </fieldset>
      <div className="grid gap-4 sm:grid-cols-2">
        <label className="block">
          <span className="mb-1 block">Long shot when a posting asks for more than</span>
          <input
            type="number"
            min={0}
            max={10}
            className="field mr-1.5 inline-block w-16"
            value={screen.max_years ?? 2}
            onChange={(e) => set({ max_years: clamp(e.target.value, 0, 10) })}
          />
          years' experience
        </label>
        <label className="block">
          <span className="mb-1 block">Strong fit needs a skill match of at least</span>
          <input
            type="number"
            min={30}
            max={100}
            step={5}
            className="field mr-1.5 inline-block w-16"
            value={Math.round((screen.tier_a_coverage ?? 0.7) * 100)}
            onChange={(e) => set({ tier_a_coverage: clamp(e.target.value, 30, 100) / 100 })}
          />
          %
        </label>
      </div>
      <label className="flex items-center gap-2.5 font-medium">
        <Switch
          checked={!!screen.masters_admitted}
          onChange={(on) => set({ masters_admitted: on })}
        />
        I'm admitted to a master's that starts after I graduate
      </label>
      <p className="-mt-2 text-xs text-ink-muted">
        Internships that ask you to return to school after the summer then count as a fit.
      </p>
    </div>
  );
}
