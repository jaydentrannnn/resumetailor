"""Replay fit tiers (`apply/funnel/fit.py`) over a profile's sent applications.

The gate before fit tiers ship: postings that answered with an assessment or interview
must not land in tier C, and the share of rejections in C says whether the tiers mean
anything. Reads a COPY of a data directory (the database is migrated on open, which
would lock an older installed app out of the original):

    python scripts/evals/fit_replay.py --data-dir <copy of ...ResumeTailorData/data> \
        --positive "General Motors|Digital Product" --positive "7-Eleven|Data Engineer"

Outcomes come from the rows' hand-recorded events and the email proposals
(`mail_inbox.json`), each email re-matched to a sent row by `mail_signals.match` (a tie
counts for every tied row). `--positive COMPANY|ROLE` adds an outcome the stored
500-character excerpts cannot show. Exit status 1 when the gate fails.
"""

from __future__ import annotations

import argparse
import collections
import os
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--data-dir", required=True, help="a COPY of the data directory")
    parser.add_argument("--workspace", help="profile id (default: the active one)")
    parser.add_argument(
        "--positive",
        action="append",
        default=[],
        metavar="COMPANY|ROLE",
        help="a sent row known to have answered with an assessment/interview",
    )
    args = parser.parse_args(argv)
    os.environ["RESUME_TAILOR_DATA_DIR"] = args.data_dir
    sys.stdout.reconfigure(encoding="utf-8")

    from resume_tailor import workspace

    workspace.bootstrap(migrate=False)
    if args.workspace:
        workspace.activate(args.workspace)

    from resume_tailor.apply.funnel import fit_rows, mail_inbox, mail_signals, outcomes
    from resume_tailor.apply.funnel import store as apply_store

    # Sent by status, not by `outcomes.sent_on`: that also counts a row that only has an
    # event, and an email accepted onto the wrong row would make that row "sent".
    rows = [
        r
        for r in apply_store.rows_view().values()
        if r.status in outcomes.SENT
        or any(change.status in outcomes.SENT for change in r.status_history)
    ]
    ctx = fit_rows.context()
    by_id = {r.source_job_id: r for r in rows}

    signals: dict[str, set[str]] = collections.defaultdict(set)
    for row in rows:
        for event in outcomes.live_events(row):
            if event.note.startswith("From email"):
                continue  # Re-matched from its email below.
            signals[row.source_job_id].add(
                "positive" if event.type in ("assessment", "interview_invited") else event.type
            )
    unmatched = 0
    for proposal in mail_inbox.load().proposals:
        signal = mail_signals.classify(proposal.subject, proposal.excerpt) or proposal.signal
        if signal not in ("assessment", "interview_invited", "rejected"):
            continue
        mail = mail_signals.Mail(
            message_id=proposal.message_id,
            sender=proposal.sender,
            subject=proposal.subject,
            body=proposal.excerpt,
            received_on=proposal.received_on,
        )
        found = mail_signals.match(mail, rows)
        ids = [found.app_id] if found.app_id else found.candidates
        ids = [i for i in ids if i in by_id]
        if not ids:
            unmatched += 1
        for app_id in ids:
            signals[app_id].add("rejected" if signal == "rejected" else "positive")
    for spec in args.positive:
        company, _, role = spec.partition("|")
        hits = [
            r
            for r in rows
            if company.lower() in r.company.lower() and role.lower() in r.role.lower()
        ]
        if not hits:
            print(f"--positive {spec!r} matches no sent row")
        for row in hits:
            signals[row.source_job_id].add("positive")

    tiers = collections.Counter()
    by_outcome: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    fails = collections.Counter()
    positives = []
    for row in rows:
        result = fit_rows.for_row(row, ctx)
        tiers[result.tier] += 1
        outcome = (
            "positive"
            if "positive" in signals[row.source_job_id]
            else "rejected"
            if "rejected" in signals[row.source_job_id]
            else "silent"
        )
        by_outcome[outcome][result.tier] += 1
        for check in result.checks:
            if check.verdict == "fail":
                fails[check.name] += 1
        if outcome == "positive":
            positives.append((row, result))

    print(f"sent applications: {len(rows)}   tiers: {dict(sorted(tiers.items()))}")
    for outcome in ("positive", "rejected", "silent"):
        counts = by_outcome[outcome]
        total = sum(counts.values()) or 1
        share = {t: f"{counts[t]} ({counts[t] * 100 // total}%)" for t in "ABC"}
        print(f"  {outcome:9} {sum(counts.values()):4}  {share}")
    print(f"tier C reasons: {dict(fails.most_common())}")
    print(f"outcome emails matching no sent row: {unmatched}")
    print("postings that answered with an assessment or interview:")
    for row, result in positives:
        failed = [c.detail for c in result.checks if c.verdict == "fail"]
        print(
            f"  {result.tier}  {row.company} — {row.role[:60]}"
            + (f"   FAIL: {failed}" if failed else "")
        )
    bad = [row for row, result in positives if result.tier == "C"]
    print(
        "GATE:",
        "FAIL" if bad else "PASS",
        f"({len(bad)} of {len(positives)} positive postings in tier C)",
    )
    return 1 if bad or not positives else 0


if __name__ == "__main__":
    raise SystemExit(main())
