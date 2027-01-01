import type { ReactNode } from "react";
import { Link, type NavigateFunction } from "react-router-dom";
import type { ApplicationRow } from "../../api";
import { RowActionsMenu, type MenuItem, type TableColumn } from "../../components/TableControls";
import { buttonClass, StatusChip, TruncatedText, type ButtonVariant } from "../../components/ui";
import {
  applicationStatusLabel,
  applicationStatusTone,
  hiringTone,
} from "../../lib/applicationStatus";
import { useServer } from "../../state/serverMode";
import { canMark, laptopStep, nextAction, retryAction } from "../../lib/applicationActions";
import {
  canContinueFill,
  canContinueWithNewFiles,
  canFillAfterReview,
  canReopenFill,
  isTabClosed,
  retryTitle,
} from "../../lib/applicationRows";
import {
  EXCLUSIVE_NOTE,
  REVIEW_STATUSES,
  TERMINAL_STATUSES,
  canRetailor,
  heldNote,
  readyBlockLabel,
  reviewReason,
} from "../../lib/applyPage";
import { GLOSSARY } from "../../lib/glossary";
import { SkillMatchMeter } from "../../components/SkillMatchMeter";
import { DetailChip } from "../../components/ui/DetailChip";
import { FitChip } from "./FitChip";
import { CapturedBadge } from "../CapturedStubs";
import type { TableActions } from "./ApplicationsTable";
import { PostedDate, WaitingSince } from "./PostedDate";
import type { Scope } from "./useApplicationTable";

// One fixed box for every row action, <button> or <Link>: same width so the column
// lines up, one line (short labels; the full wording is the tooltip), and the compact
// `rt-row-action` height.
const action = (variant: ButtonVariant) =>
  buttonClass(variant, "sm", "rt-row-action w-[5.5rem] shrink-0 whitespace-nowrap px-2");
// The button's colour says what the step is: an orange wash when it needs you (answer,
// review, continue a fill), solid green when it is ready to fill, a red wash to retry a
// failure, and plain grey for a routine step (e.g. "Fetch JD" on a new row) or View.
const retryVariant = (status: string): ButtonVariant =>
  applicationStatusTone(status) === "failed" ? "danger" : "plain";

/** The row's overflow menu: files, links and every action that is not the primary one. */
function rowMenu(
  row: ApplicationRow,
  archived: boolean,
  actions: TableActions,
  server: boolean,
): MenuItem[] {
  const { busy, openTabs } = actions;
  // Prepare/Fill actions run beside other tasks; only this row's own task blocks them. So
  // do Archive, Restore and Undo: the server refuses only a row a task holds, and every
  // row while Find jobs or the nightly run has Apply to itself (`operations.rows_idle`).
  const workflowOff = busy || actions.exclusiveBusy || actions.held.has(row.source_job_id);
  const workflowNote =
    heldNote(row, actions.held, actions.waiting) || (actions.exclusiveBusy ? EXCLUSIVE_NOTE : "");
  const items: MenuItem[] = [];
  if (row.job_id)
    items.push({
      label: "Tailored PDF",
      href: `/api/jobs/${encodeURIComponent(row.job_id)}/preview.pdf`,
    });
  if (row.posting_url) items.push({ label: "Job posting", href: row.posting_url });
  if (archived)
    return [
      ...items,
      {
        label: row.status === "submitted" ? "Restore (undo submitted)" : "Restore",
        disabled: workflowOff,
        action: () => actions.move([row.source_job_id], false),
        description: workflowNote || undefined,
      },
    ];
  if (["submitted", "skipped"].includes(row.status))
    items.push({
      label: "Not submitted — move back",
      disabled: workflowOff,
      description: workflowNote || undefined,
      action: () => actions.undo(row),
    });
  if (canRetailor(row))
    items.push({
      label: "Tailor files again",
      disabled: workflowOff,
      action: () => actions.retailor([row]),
      description: workflowNote || undefined,
    });
  if (!server) {
    const tabOpen = !!row.fill?.browser_target_id && !isTabClosed(row, openTabs);
    if (tabOpen) items.push({ label: "Open application tab", action: () => actions.focusTab(row) });
    if (canContinueFill(row, openTabs))
      items.push({
        label: "Continue fill",
        disabled: workflowOff || !canFillAfterReview(row),
        description: workflowNote || undefined,
        action: () => actions.start("fill", [row.source_job_id], "continue"),
      });
    if (canContinueWithNewFiles(row, openTabs))
      items.push({
        label: "Start over in a new tab",
        disabled: workflowOff,
        description: workflowNote || undefined,
        action: () => actions.reopen([row]),
      });
    if (canReopenFill(row))
      items.push({
        label: "Start over",
        disabled: workflowOff,
        description: workflowNote || undefined,
        action: () => actions.reopen([row]),
      });
  }
  // Any unfinished row, a filling one too: the server stops its task first (audit #2).
  if (canMark(row)) {
    items.push({
      label: "Mark submitted",
      disabled: busy,
      action: () => actions.mark(row, "submitted"),
    });
    items.push({
      label: "Skip",
      disabled: busy,
      action: () => actions.mark(row, "skipped"),
      danger: true,
    });
  }
  return [
    ...items,
    {
      label: "Archive",
      disabled: workflowOff,
      action: () => actions.move([row.source_job_id], true),
      description: workflowNote || undefined,
    },
  ];
}

/**
 * The row's next step as one button (Continue / Start over / Tailor files / Fill / Retry /
 * Review / View) plus its menu. A ready row the server won't fill ("Check resume") gets
 * Review, not View. Both views show it: in Simple it is the only way to tailor and fill.
 */
function RowAction({
  row,
  archived,
  actions,
  navigate,
}: {
  row: ApplicationRow;
  archived: boolean;
  actions: TableActions;
  navigate: NavigateFunction;
}) {
  const { busy, browserUsable, openTabs } = actions;
  const workflowOff = busy || actions.exclusiveBusy || actions.held.has(row.source_job_id);
  const workflowNote =
    heldNote(row, actions.held, actions.waiting) || (actions.exclusiveBusy ? EXCLUSIVE_NOTE : "");
  const needsYou = !archived && REVIEW_STATUSES.has(row.status);
  const reason = needsYou ? reviewReason(row) : null;
  const retryLabel = retryAction(row, archived);
  const blocked = !archived && !!readyBlockLabel(row);
  const server = useServer();
  const handoff = server && laptopStep(row);
  const kind = nextAction(row, openTabs, archived, server);
  // The primary action is left out of the menu; Review stays one menu item away
  // when Continue or Start over takes its place.
  const primaryLabel =
    kind === "continue"
      ? "Continue fill"
      : kind === "reopen"
        ? "Start over"
        : kind === "fill"
          ? "Fill"
          : null;
  const items = [
    ...(kind === "continue" || kind === "reopen"
      ? [{ label: "Review", action: () => navigate(actions.detail(row, "review")) }]
      : []),
    ...rowMenu(row, archived, actions, server).filter((item) => item.label !== primaryLabel),
  ];
  const needsBrowser = "The browser isn't available — see Apply settings";
  let primary: ReactNode;
  if (handoff)
    primary = (
      <Link to={actions.detail(row)} className="rt-link text-right text-xs whitespace-normal">
        {handoff}
      </Link>
    );
  else if (kind === "continue")
    primary = (
      <button
        type="button"
        className={action("attention")}
        title={
          workflowNote ||
          (browserUsable
            ? "Continue the fill (a closed tab is reopened with the saved draft)"
            : needsBrowser)
        }
        disabled={workflowOff || !browserUsable}
        onClick={() => actions.start("fill", [row.source_job_id], "continue")}
      >
        Continue
      </button>
    );
  else if (kind === "reopen")
    primary = (
      <button
        type="button"
        className={action("attention")}
        title={workflowNote || "Open the posting again and fill it from the start"}
        disabled={workflowOff || !browserUsable}
        onClick={() => actions.reopen([row])}
      >
        Start over
      </button>
    );
  else if (kind === "fill" && canContinueWithNewFiles(row, openTabs))
    primary = (
      <button
        type="button"
        className={action("success")}
        title={
          workflowNote ||
          (browserUsable
            ? "Continue with new files: fill the open tab again, replacing the app's earlier uploads"
            : needsBrowser)
        }
        disabled={workflowOff || !browserUsable}
        onClick={() => actions.start("fill", [row.source_job_id], "continue")}
      >
        Continue
      </button>
    );
  else if (kind === "fill")
    primary = (
      <button
        type="button"
        className={action("success")}
        title={
          workflowNote || (browserUsable ? "Open the posting and fill the form" : needsBrowser)
        }
        disabled={workflowOff || !browserUsable}
        onClick={() => actions.start("fill", [row.source_job_id])}
      >
        Fill
      </button>
    );
  else if (kind === "prepare")
    primary = (
      <button
        type="button"
        className={action("plain")}
        title={workflowNote || GLOSSARY.prepare.help}
        disabled={workflowOff}
        onClick={() => actions.start("prepare", [row.source_job_id])}
      >
        {GLOSSARY.prepare.label}
      </button>
    );
  else if (kind === "retry")
    primary = (
      <button
        type="button"
        className={action(retryVariant(row.status))}
        title={workflowNote || (row.retry_kind ? retryTitle(row.retry_kind) : undefined)}
        disabled={workflowOff}
        onClick={() => actions.retry(row)}
      >
        {retryLabel}
      </button>
    );
  else if (kind === "review" && reason?.profilePath)
    primary = (
      <Link to={reason.profilePath} title={reason.why} className={action("attention")}>
        {reason.action}
      </Link>
    );
  else
    primary = (
      <Link
        to={actions.detail(row, kind === "review" ? "review" : "overview")}
        onClick={actions.rememberScroll}
        title={reason?.why ?? (blocked ? "Open the application to check its files" : undefined)}
        className={action(kind === "review" ? "attention" : "plain")}
      >
        {kind === "review" ? (reason?.action ?? "Review") : "View"}
      </Link>
    );
  return (
    <div className="flex flex-nowrap items-center justify-end gap-1">
      {primary}
      <RowActionsMenu label={`More actions for ${row.company} ${row.role}`} items={items} />
    </div>
  );
}

/** Matched skills out of 100 with a mini meter: the tailored page's once the row has a
 * run, the resume's before then, or "Not checked" before screening. */
function SkillMatch({ row }: { row: ApplicationRow }) {
  const total = row.screen?.coverage_total;
  if (!total) return <span className="text-xs text-ink-muted">Not checked</span>;
  const page = row.screen!.page_coverage_matched;
  return (
    <SkillMatchMeter
      matched={page ?? row.screen!.coverage_matched}
      total={total}
      label={`Skill match for ${row.company}`}
      where={page != null ? "on the tailored page" : "in your resume, before tailoring"}
    />
  );
}

/** The row's status; a ready row the server won't fill reads "Check resume" (attention),
 * and a Done row with news after sending shows its hiring progress ("Interviewing"). */
const statusChip = (row: ApplicationRow, archived = false, withError = false) => {
  const blocked = archived ? null : readyBlockLabel(row);
  const hiring = row.hiring;
  return archived && hiring?.stage && (hiring.stage !== "applied" || hiring.closed) ? (
    <StatusChip tone={hiringTone(hiring)}>{hiring.label}</StatusChip>
  ) : blocked ? (
    <StatusChip tone="attention">{blocked}</StatusChip>
  ) : withError && row.error ? (
    // The error rides on the chip (hover, focus or tap): beside it, the narrow Status
    // column squeezed it to a single character.
    <DetailChip tone={applicationStatusTone(row.status)} detail={row.error} label="Why it failed">
      {applicationStatusLabel(row.status)}
    </DetailChip>
  ) : (
    <StatusChip tone={applicationStatusTone(row.status)}>
      {applicationStatusLabel(row.status)}
    </StatusChip>
  );
};

/**
 * The table's columns for one tab: company, posting, platform, status (or "Why it needs
 * you" on Needs you), skill match (In progress), the date, any optional columns picked,
 * and the next step.
 */
export function applicationColumns({
  scope,
  actions,
  extraColumns,
  navigate,
  simple = false,
}: {
  scope: Scope;
  actions: TableActions;
  extraColumns: string[];
  navigate: NavigateFunction;
  /** Simple view: no Platform or optional columns; on In progress, Skill match leads. */
  simple?: boolean;
}): TableColumn<ApplicationRow>[] {
  const archived = scope === "archive";
  const dateColumn = archived ? "archived_at" : scope === "review" ? "status_at" : "posted_at";
  const coverage: TableColumn<ApplicationRow>[] =
    scope === "queue"
      ? [
          {
            id: "fit",
            heading: "Fit",
            sortable: true,
            className: "w-[9.5rem]",
            cell: (row: ApplicationRow) => <FitChip fit={row.fit} />,
          },
          {
            id: "coverage",
            heading: "Skill match",
            sortable: true,
            className: "w-[10%]",
            cell: (row: ApplicationRow) => <SkillMatch row={row} />,
          },
        ]
      : [];
  const status: TableColumn<ApplicationRow> =
    scope === "review"
      ? {
          id: "status",
          heading: "Why it needs you",
          sortable: true,
          className: "w-[28%]",
          cell: (row) => (
            <div className="flex min-w-0 items-center gap-2">
              <span className="shrink-0">{statusChip(row)}</span>
              <TruncatedText
                className="flex-1 text-[13px] font-medium text-ink md:min-h-0!"
                text={`${reviewReason(row).why}${isTabClosed(row, actions.openTabs) ? " · Tab closed" : ""}`}
                label="Why it needs you"
              />
            </div>
          ),
        }
      : {
          id: "status",
          heading: "Status",
          sortable: true,
          className: "w-[10rem]",
          cell: (row) =>
            !archived &&
            row.link?.requested_at &&
            row.status !== "ready" &&
            row.status !== "filling" &&
            !REVIEW_STATUSES.has(row.status) &&
            !TERMINAL_STATUSES.has(row.status) ? (
              <div className="min-w-0">
                <span className="text-xs font-medium">On your home server</span>
                <TruncatedText
                  className={row.link.problem ? "text-xs text-danger" : "text-xs text-ink-muted"}
                  text={
                    row.link.problem || applicationStatusLabel(row.link.other_status) || "Waiting"
                  }
                  label="Home server status"
                />
              </div>
            ) : (
              <div className="flex min-w-0 items-center gap-2">
                <span className="shrink-0">{statusChip(row, archived, !archived)}</span>
                {row.screen_label && (
                  <TruncatedText
                    className="flex-1 text-xs text-ink-muted md:min-h-0!"
                    text={
                      row.screen?.reasons.length
                        ? `${row.screen_label}: ${row.screen.reasons.join("; ")}`
                        : row.screen_label
                    }
                    label="Screening details"
                  />
                )}
              </div>
            ),
        };
  const date: TableColumn<ApplicationRow> = {
    id: dateColumn,
    heading: archived ? "Done on" : scope === "review" ? "Waiting since" : "Posted",
    sortable: true,
    className: "w-[10%] !pr-1 font-mono text-xs text-ink-muted",
    cell: (row) => {
      if (scope === "review") return <WaitingSince at={row.status_at || row.discovered_at} />;
      if (!archived) return <PostedDate row={row} />;
      return row.archived_at ? new Date(row.archived_at).toLocaleDateString() : "—";
    },
  };
  const columns: TableColumn<ApplicationRow>[] = [
    {
      id: "company",
      heading: "Company",
      sortable: true,
      className: "w-[16%]",
      cell: (row) => (
        <div className="min-w-0 leading-[14px]">
          <div className="flex min-w-0 items-center gap-1.5">
            <strong className="truncate font-medium text-ink" title={row.company}>
              {row.company}
            </strong>
            <CapturedBadge row={row} />
          </div>
          {!!row.resume_review?.warnings.length && (
            <TruncatedText
              className="text-xs leading-[14px] text-attn md:min-h-0!"
              text={`${row.resume_review.required ? "Resume needs review" : "Resume warnings reviewed"} · ${row.resume_review.warnings.join(" ")}`}
              label="Resume warnings"
            />
          )}
        </div>
      ),
    },
    {
      id: "role",
      heading: "Job posting",
      sortable: true,
      className: "",
      cell: (row) => (
        <div className="truncate">
          <Link
            className="text-ink-2 underline-offset-2 hover:text-ink hover:underline"
            to={actions.detail(row)}
            onClick={actions.rememberScroll}
          >
            {row.role}
          </Link>
          {row.location && <span className="text-xs text-ink-muted"> · {row.location}</span>}
        </div>
      ),
    },
    {
      id: "ats",
      heading: "Platform",
      sortable: true,
      className: "w-[9%]",
      cell: (row) => <span className="text-ink-muted">{row.ats || "—"}</span>,
    },
    ...(scope === "review" ? [status, date] : [date, ...coverage, status]),
    ...(simple ? [] : extraColumns).map((id) => ({
      id,
      heading:
        id === "coverage"
          ? "Skill match"
          : id === "fit"
            ? "Fit"
            : id === "discovered_at"
              ? "Found"
              : id[0].toUpperCase() + id.slice(1),
      sortable: true,
      className: "w-[10%]",
      cell: (row: ApplicationRow) =>
        id === "sources" ? (
          [...new Set(row.sources)].join(", ")
        ) : id === "coverage" ? (
          <SkillMatch row={row} />
        ) : id === "fit" ? (
          <FitChip fit={row.fit} />
        ) : id === "discovered_at" ? (
          <span className="font-mono text-xs text-ink-muted">
            {row.discovered_at ? new Date(row.discovered_at).toLocaleDateString() : "—"}
          </span>
        ) : (
          String(row[id as "salary"] || "—")
        ),
    })),
    {
      id: "actions",
      heading: "Next step",
      className: "w-[11.5rem] text-right",
      end: true,
      noRowSelect: true,
      cell: (row) => (
        <RowAction row={row} archived={archived} actions={actions} navigate={navigate} />
      ),
    },
  ];
  if (!simple) return columns;
  const kept = columns.filter((column) => column.id !== "ats");
  // In progress: Fit, Match, Company, Job posting, Posted, Status, Next step.
  const lead = kept.filter((column) => column.id === "fit" || column.id === "coverage");
  return [...lead, ...kept.filter((column) => !lead.includes(column))];
}
