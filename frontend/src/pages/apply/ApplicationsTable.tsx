import { useUiMode } from "../../lib/uiMode";
import { useCallback, type ReactNode } from "react";
import { useNavigate, type To } from "react-router-dom";
import type { ApplicationRow } from "../../api";
import { DataTable, Pagination } from "../../components/TableControls";
import { Button, SelectionBar } from "../../components/ui";
import type { OpenTabs } from "../../lib/applicationRows";
import { bulkMarkable, bulkMovable } from "../../lib/applicationActions";
import { EXCLUSIVE_NOTE } from "../../lib/applyPage";
import { useRunState } from "../../state/runState";
import { applicationColumns } from "./applicationColumns";
import { TableFilters } from "./TableFilters";
import type { ApplicationTableState, Scope } from "./useApplicationTable";

// Tests and older imports reach PostedDate through this module.
export { PostedDate } from "./PostedDate";

/** Everything a table row can do, owned by the page (it holds the operation state). */
export interface TableActions {
  busy: boolean;
  /** An Apply task or the nightly run is in progress: edits to the lists wait. */
  active: boolean;
  /** Find jobs or the nightly run has Apply to itself: every workflow action waits. */
  exclusiveBusy: boolean;
  /** Rows a running task still owns, and those waiting to come back in a Fill; their
   * Prepare/Fill actions wait (`lib/applyPage.ts` `heldNote`). */
  held: Set<string>;
  waiting: Set<string>;
  browserUsable: boolean;
  openTabs: OpenTabs;
  start: (
    action: "find" | "prepare" | "fill",
    ids?: string[],
    mode?: "initial" | "continue" | "reopen",
    force?: boolean,
  ) => void;
  reopen: (rows: ApplicationRow[]) => void;
  /** Tailor files again (forced), asking first when a filled tab is still open. */
  retailor: (rows: ApplicationRow[]) => void;
  move: (ids: string[], archived: boolean) => void;
  undo: (row: ApplicationRow) => void;
  retry: (row: ApplicationRow) => void;
  mark: (row: ApplicationRow, status: "submitted" | "skipped") => void;
  /** Skip every row given (bulk); the page moves them to Done and offers Undo. */
  skip: (rows: ApplicationRow[]) => void;
  /** Mark every row given submitted (bulk, after a confirm), with Undo. */
  markSubmitted: (rows: ApplicationRow[]) => void;
  focusTab: (row: ApplicationRow) => void;
  detail: (row: ApplicationRow, tab?: string) => To;
  rememberScroll: () => void;
}

/**
 * One tab's application list: the filter row (group tabs, search, status filter,
 * Columns, Refresh, the tab's tools), then the tab panel: the selection bar while rows are
 * checked and a paginated table whose primary row action names the next step. The page
 * keeps one instance mounted across tabs (only `scope`/`state` change), so the tablist in
 * `lead` stays in the DOM and keeps focus while the arrow keys switch tabs.
 */
export function ApplicationsTable({
  scope,
  state,
  actions,
  lead,
  search,
  intro,
  tools,
  bulk,
  note,
  empty,
  onClearSearch,
}: {
  scope: Scope;
  state: ApplicationTableState;
  actions: TableActions;
  /** Left of the filter row: the group tabs. */
  lead?: ReactNode;
  /** The page-wide search box, in the filter row after the tabs. */
  search?: ReactNode;
  /** The top of the tab panel, above the table (the Needs you descriptions). */
  intro?: ReactNode;
  /** The tab's own tools in the filter row (Find jobs and its options). */
  tools?: ReactNode;
  /** The tab's bulk actions, in the selection bar while rows are checked. */
  bulk?: ReactNode;
  /** A quiet line under the filter row (sources, auto-submit, blockers). */
  note?: ReactNode;
  /** Shown when the list is empty and no filter is set. */
  empty: ReactNode;
  /** Clears the page-wide search (the box sits in the filter row). */
  onClearSearch: () => void;
}) {
  const navigate = useNavigate();
  const { settings, setSettings } = useRunState();
  const { busy } = actions;
  const { simple } = useUiMode();
  // Optional columns are per tab, remembered in Apply settings for this profile.
  const prefs = settings.apply.table_prefs ?? {};
  const extraColumns = prefs[scope]?.columns ?? [];
  const setExtraColumns = useCallback(
    (next: string[]) => {
      const table_prefs = {
        ...prefs,
        [scope]: { columns: next, status: prefs[scope]?.status ?? "" },
      };
      setSettings({ ...settings, apply: { ...settings.apply, table_prefs } });
    },
    [prefs, scope, setSettings, settings],
  );
  const archived = scope === "archive";
  const rows = state.data?.applications ?? [];
  const selectedIds = state.selectedRows.map((row) => row.source_job_id);
  const onScreen = new Set(rows.map((row) => row.source_job_id));
  const elsewhere = selectedIds.filter((id) => !onScreen.has(id)).length;
  // Rows a running task holds are left out; one at a time, a row's menu takes them over.
  const markable = bulkMarkable(state.selectedRows, actions.held);
  // Archive/Restore likewise leaves out held rows; the rest move while the task runs.
  const movable = bulkMovable(state.selectedRows, actions.held);
  const leftOut = selectedIds.length - movable.length;

  return (
    <div className="space-y-3">
      <TableFilters
        simple={simple}
        scope={scope}
        state={state}
        extraColumns={extraColumns}
        onExtraColumns={setExtraColumns}
        lead={lead}
        search={search}
        tools={tools}
      />
      {/* The filter row (with the tablist) stays outside the panel: a tablist must not
          sit inside its own tabpanel. */}
      <div role="tabpanel" className="space-y-3">
        {intro}
        {note}
        {/* Always on screen (0 selected, actions off): selecting never shifts the rows.
            Simple view has no row checkboxes, so no bar either. */}
        {!simple && (
          <SelectionBar
            count={selectedIds.length}
            onClear={state.clearSelection}
            clearLabel="Clear"
          >
            {elsewhere > 0 && (
              <span className="mr-1 text-xs text-ink-muted">({elsewhere} on other pages)</span>
            )}
            {bulk}
            <Button
              variant="plain"
              size="sm"
              disabled={busy || actions.exclusiveBusy || !movable.length}
              title={
                actions.exclusiveBusy
                  ? EXCLUSIVE_NOTE
                  : leftOut
                    ? `${leftOut} held by a running Apply task ${leftOut === 1 ? "is" : "are"} left out`
                    : undefined
              }
              onClick={() =>
                actions.move(
                  movable.map((row) => row.source_job_id),
                  !archived,
                )
              }
            >
              {archived ? "Restore" : "Archive"}
            </Button>
            {!archived && (
              <>
                <Button
                  size="sm"
                  disabled={busy || !markable.length}
                  title="You sent these yourself: mark them submitted and move them to Done"
                  onClick={() => actions.markSubmitted(markable)}
                >
                  Mark submitted ({markable.length})
                </Button>
                <Button
                  size="sm"
                  variant="danger"
                  disabled={busy || !markable.length}
                  title="Mark the selected applications as skipped and move them to Done"
                  onClick={() => actions.skip(markable)}
                >
                  Skip ({markable.length})
                </Button>
              </>
            )}
          </SelectionBar>
        )}
        {/* The table sits on the tile itself: no second box around it. */}
        <DataTable
          bare
          className="border-t border-line"
          rows={rows}
          id={(row) => row.source_job_id}
          rowLabel={(row) => `${row.company} ${row.role}`}
          columns={applicationColumns({ scope, actions, extraColumns, navigate, simple })}
          selectable={!simple}
          selected={state.selected}
          onSelected={state.setSelected}
          sort={state.sort}
          direction={state.direction}
          onSort={(id) =>
            state.change({
              sort: id,
              direction: state.sort === id && state.direction === "asc" ? "desc" : "asc",
            })
          }
          loading={state.loading}
          error={state.error}
          empty={
            state.q || state.status || state.tier ? (
              <>
                No applications match these filters.{" "}
                <button
                  type="button"
                  className="rt-link mt-2 block w-full"
                  onClick={() => {
                    if (state.status || state.tier) state.change({ status: "", tier: "" });
                    onClearSearch();
                  }}
                >
                  Clear filters
                </button>
              </>
            ) : (
              empty
            )
          }
        />
        <Pagination
          page={state.page}
          size={state.size}
          total={state.data?.total ?? 0}
          onPage={(page) => {
            state.change({ page: String(page + 1) });
            document.getElementById(`${scope}-toolbar`)?.scrollIntoView();
          }}
          onSize={(size) =>
            // Keep the first row in view: the new page is the one that still holds it.
            state.change({
              size: String(size),
              page: String(Math.floor((state.page * state.size) / size) + 1),
            })
          }
        />
      </div>
    </div>
  );
}
