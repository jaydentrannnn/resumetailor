import type { ReactNode } from "react";
import { Button } from "../../components/ui";
import { HIRING_FILTER } from "../../api";
import { applicationStatusLabel, HIRING_OPTIONS } from "../../lib/applicationStatus";
import { REVIEW_STATUSES } from "../../lib/applyPage";
import { tierChipText } from "../../lib/fitTier";
import type { ApplicationTableState, Scope } from "./useApplicationTable";

const ALL_STATUSES = [
  "discovered",
  "jd_fetched",
  "needs_browser",
  "screened_out",
  "screened_in",
  "tailoring",
  "tailor_failed",
  "ready",
  "filling",
  "awaiting_otp",
  "fill_failed",
  "awaiting_review",
  "submitted",
  "submit_unconfirmed",
  "interview",
  "rejected",
  "ghosted",
  "skipped",
];

/** Optional columns a tab can add, by id. */
function optionalColumns(scope: Scope): string[] {
  return scope === "archive"
    ? ["fit", "coverage", "discovered_at", "salary", "sources"]
    : scope === "review"
      ? ["fit", "discovered_at", "salary", "sources"]
      : ["discovered_at", "salary", "sources"];
}

/**
 * The filter row above a table, one line: the group tabs, the page-wide search filling
 * the space between, then the status filter, the Columns picker, Refresh and the tab's
 * own tools.
 */
export function TableFilters({
  scope,
  state,
  extraColumns,
  onExtraColumns,
  lead,
  search,
  tools,
  simple = false,
}: {
  scope: Scope;
  state: ApplicationTableState;
  extraColumns: string[];
  onExtraColumns: (next: string[]) => void;
  /** Left side of the row (the Needs you / In progress / Done tabs). */
  lead?: ReactNode;
  /** The search box, stretched to fill the row. */
  search?: ReactNode;
  /** The tab's own tools after Refresh (Find jobs and its options). */
  tools?: ReactNode;
  /** Simple view: the tabs, search and tools only (a status filter in use still shows). */
  simple?: boolean;
}) {
  const archived = scope === "archive";
  return (
    <div id={`${scope}-toolbar`} className="flex flex-wrap items-center gap-x-3 gap-y-2.5">
      {lead}
      {search && <div className="min-w-56 flex-1">{search}</div>}
      <div className="flex flex-wrap items-center gap-2">
        {(!simple || !!state.status) && (
          <select
            aria-label="Filter by status"
            className="field rt-control w-auto max-w-[14rem] py-0 text-[13px]"
            value={state.status}
            onChange={(e) => state.change({ status: e.target.value })}
          >
            <option value="">All statuses</option>
            {[...new Set([...ALL_STATUSES, ...Object.keys(state.data?.counts ?? {})])]
              // `counts` covers this table's rows: a running row stays where it ran from, so
              // "Filling" can show up under Needs you as well.
              .filter(
                (value) =>
                  archived ||
                  !!state.data?.counts[value] ||
                  REVIEW_STATUSES.has(value) === (scope === "review"),
              )
              .map((value) => (
                <option value={value} key={value}>
                  {applicationStatusLabel(value)} ({state.data?.counts[value] ?? 0})
                </option>
              ))}
            {archived && (
              <optgroup label="What happened">
                {HIRING_OPTIONS.map(([key, label]) => (
                  <option value={HIRING_FILTER + key} key={key}>
                    {label}
                  </option>
                ))}
              </optgroup>
            )}
          </select>
        )}
        {(!simple || !!state.tier) && (
          <select
            aria-label="Filter by fit"
            className="field rt-control w-auto max-w-[12rem] py-0 text-[13px]"
            value={state.tier}
            onChange={(e) => state.change({ tier: e.target.value })}
          >
            <option value="">All fits</option>
            {(["A", "B", "C"] as const).map((tier) => (
              <option value={tier} key={tier}>
                {tierChipText(tier)}
              </option>
            ))}
          </select>
        )}
        {!simple && (
          <details className="relative">
            <summary className="rt-control inline-flex cursor-pointer list-none items-center rounded-sm bg-plain font-medium text-ink hover:bg-plain-hover px-3 text-[13px]">
              Columns
            </summary>
            <div className="absolute right-0 z-20 mt-1 w-40 space-y-2 rounded-sm border border-line bg-chrome p-3 text-xs shadow-lg">
              {optionalColumns(scope).map((id) => (
                <label className="flex items-center gap-2" key={id}>
                  <input
                    type="checkbox"
                    checked={extraColumns.includes(id)}
                    onChange={(e) =>
                      onExtraColumns(
                        e.target.checked
                          ? [...extraColumns, id]
                          : extraColumns.filter((v) => v !== id),
                      )
                    }
                  />
                  {id === "coverage"
                    ? "skill match"
                    : id === "fit"
                      ? "fit"
                      : id === "discovered_at"
                        ? "found"
                        : id.replaceAll("_", " ")}
                </label>
              ))}
            </div>
          </details>
        )}
        {!simple && (
          <Button variant="plain" onClick={state.refresh}>
            Refresh
          </Button>
        )}
        {tools}
      </div>
    </div>
  );
}
