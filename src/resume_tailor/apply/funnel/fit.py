"""How well a posting fits the student, as checks and a tier. Pure, no LLM.

Beyond must-have skill coverage (`screen._coverage`), a posting is checked for what
gets an application thrown out before anyone reads it: the graduation window (class
year, "returning to school"), visa sponsorship, years of experience, seniority, the
student's chosen lanes (title families) and work location.

Each check gives a verdict: ``ok``, ``warn``, ``fail`` or ``unknown`` (the posting
says nothing). The tier is:

- **C**: any ``fail`` (graduation window, sponsorship conflict, citizenship or
  clearance, far too much experience, too senior) — the posting stays listed, last;
- **A**: no ``warn`` and must-have coverage known and at least ``tier_a_coverage``;
- **B**: everything else, however low the coverage. Nothing is hidden for coverage.

Inputs come from the row and the profile (`fit_rows` reads them); this module only
decides.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field

from resume_tailor.apply.discovery import posting_location

from . import eligibility

Verdict = Literal["ok", "warn", "fail", "unknown"]
Tier = Literal["A", "B", "C"]

#: Title patterns per lane (the student picks lanes in Apply settings).
LANES: dict[str, re.Pattern[str]] = {
    "backend_swe": re.compile(
        r"\b(?:software|back[- ]?end|full[- ]?stack|platform|infrastructure|systems|cloud|"
        r"devops|site reliability|distributed|api|application)\b.{0,40}?"
        r"\b(?:engineer\w*|developer|development)\b|\bswe\b|\bsde\b|\bsre\b|"
        r"software development engineer|\bprogrammer\b", re.I),
    "ml": re.compile(
        r"\b(?:machine learning|ml|ai|artificial intelligence|deep learning|nlp|"
        r"computer vision|llm|genai|mlops|applied scien\w*|research engineer)\b", re.I),
    "data": re.compile(
        r"\b(?:data (?:scien\w*|engineer\w*|analy\w*)|analytics|business intelligence|bi)\b",
        re.I),
    "frontend": re.compile(r"\b(?:front[- ]?end|ui|web|mobile|ios|android)\b.{0,30}?"
                           r"\b(?:engineer\w*|developer)\b", re.I),
}
LANE_LABELS = {"backend_swe": "Backend / software", "ml": "Machine learning / AI",
               "data": "Data", "frontend": "Frontend / mobile"}

#: Months past a graduation window that still get a "warn": a quarter-system June
#: graduate is who a "December to May" new-grad posting means.
GRAD_GRACE_MONTHS = 2
_YEAR = r"(20\d\d)"
_MONTH = (r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?|"
          r"(spring|summer|fall|autumn|winter)")
_SEASON_MONTH = {"spring": 5, "summer": 8, "fall": 12, "autumn": 12, "winter": 12}
_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
#: "graduating between December 2027 and June 2028", "expected graduation: Dec 2027 - Jun 2028"
_GRAD_CUE = (r"(?:graduat\w*|graduation(?: date)?|class of|degree (?:completion|conferral)|"
             r"complet\w* (?:your |a |their )?degree)")
_WHEN = rf"(?:(?:{_MONTH})\s*,?\s*(?:of\s+)?)?{_YEAR}"
_GRAD_RANGE = re.compile(
    rf"{_GRAD_CUE}[^.\n]{{0,60}}?{_WHEN}\s*(?:-|–|—|to|through|and|or|until)\s*{_WHEN}", re.I)
#: "graduating December 2027 or later", "graduation date in or after December 2027"
_GRAD_FROM = re.compile(
    rf"{_GRAD_CUE}[^.\n]{{0,60}}?(?:{_WHEN}\s*(?:or|and|&)\s*(?:later|after|beyond)\b|"
    rf"\b(?:after|no earlier than|from)\s+{_WHEN})", re.I)
#: A date named as a limit or a wish does not rule out graduating before it.
_SOFT_DATE = re.compile(r"\b(?:by|before|no later than|prefer\w*|ideally)\b", re.I)
#: Classes that graduate after the internship, not before it.
_UNDERCLASS = re.compile(
    r"\brising (?:sophomores?|juniors?|seniors?)\b|\bpenultimate[- ]year\b", re.I)
_FINAL_YEAR_TOO = re.compile(
    r"\b(?:graduating seniors?|recent (?:college )?grad\w*|new grad\w*|final[- ]year|"
    r"graduate students?|master'?s students?|all current students)\b", re.I)
_GRAD_ONE = re.compile(rf"{_GRAD_CUE}[^.\n]{{0,40}}?{_WHEN}", re.I)
_RETURNING = re.compile(
    r"\b(?:returning to (?:school(?!/home)|your studies|university|campus|full[- ]time education)|"
    r"return to (?:school|campus) (?:after|following|in the fall)|"
    r"continu\w* (?:your |their )?(?:enrollment|education|studies)"
    r"(?: in (?:an? |your )?(?:\w+ )?program)? (?:after|following|upon)|"
    r"enrolled .{0,50}?(?:after|following|upon completion of) the "
    r"(?:internship|program|co-?op)|at least one (?:semester|quarter|term) (?:remaining|left)|"
    r"must be (?:a )?current(?:ly enrolled)? student (?:returning|through))\b", re.I)
_TERM_YEAR = re.compile(r"\b(?:summer|fall|spring|winter)\s+(20\d\d)\b", re.I)
_NO_SPONSOR = re.compile(
    r"\b(?:(?:unable|not able|cannot|can't|can not|will not|won't|do(?:es)? not|not)"
    r" (?:to )?(?:provide|offer|support|sponsor)\w*(?: (?:visa|immigration|employment|work))?"
    r" sponsor\w*|(?:unable|not able|cannot|will not|do(?:es)? not) (?:to )?sponsor\b|"
    r"no (?:visa |immigration )?sponsorship|without (?:the need for )?(?:current or future |"
    r"now or future |any )?(?:visa |employer |immigration )?sponsorship|"
    r"sponsorship (?:is |will )?not (?:be )?(?:available|provided|offered)|"
    r"not eligible for (?:visa )?sponsorship)\b", re.I)
_SPONSORS = re.compile(
    r"\b(?:(?:will|can|able to|happy to|open to) (?:provide )?(?:visa |h-?1b )?sponsor\w*|"
    r"(?:visa|h-?1b|immigration) sponsorship (?:is )?(?:available|provided|offered)|"
    r"sponsorship (?:is )?available)\b", re.I)
_HARD_REASONS = re.compile(r"citizen|clearance", re.I)


class FitCheck(BaseModel):
    name: Literal["coverage", "grad_window", "sponsorship", "experience", "seniority",
                  "lane", "location", "work_authorization"]
    verdict: Verdict
    detail: str = ""


class FitResult(BaseModel):
    tier: Tier
    checks: list[FitCheck] = Field(default_factory=list)
    #: Must-have coverage used (0-1), or None when the posting has none extracted yet.
    coverage: float | None = None


@dataclass
class FitSettings:
    tier_a_coverage: float = 0.7
    max_years: int = 2
    lanes: list[str] = field(default_factory=list)
    masters_admitted: bool = False
    allowed_seniority: list[str] = field(default_factory=lambda: ["intern", "entry"])


@dataclass
class FitInputs:
    role: str = ""
    jd_text: str = ""
    location: str = ""
    #: Must-haves matched / total (page coverage once tailored); total 0 = unknown.
    coverage_matched: int = 0
    coverage_total: int = 0
    seniority: str = ""
    screen_flags: list[str] = field(default_factory=list)
    screen_reasons: list[str] = field(default_factory=list)
    sponsorship_ok: str = "Unknown"
    citizenship_required: str = "Unknown"
    #: The student's graduation month, "YYYY-MM" ("" when unknown).
    grad_month: str = ""
    #: None = the profile does not say.
    needs_sponsorship: bool | None = None
    authorized_countries: list[str] = field(default_factory=list)


def _month_of(month: str | None, season: str | None, *, end: bool) -> int:
    if month:
        return _MONTHS[month[:3].lower()]
    if season:
        return _SEASON_MONTH[season.lower()]
    return 12 if end else 1


def _ym(groups: tuple, offset: int, *, end: bool) -> tuple[int, int]:
    month, season, year = groups[offset:offset + 3]
    return int(year), _month_of(month, season, end=end)


def grad_window(text: str, role: str, grad_month: str,
                masters_admitted: bool) -> tuple[Verdict, str]:
    """Whether the student's graduation month fits what the posting asks."""
    if not grad_month:
        return "unknown", "Add your graduation date to check class-year limits."
    mine = (int(grad_month[:4]), int(grad_month[5:7] or 6))
    label = f"{grad_month[:4]}-{grad_month[5:7]}"
    if found := _GRAD_RANGE.search(text):
        start, end = _ym(found.groups(), 0, end=False), _ym(found.groups(), 3, end=True)
        if start <= mine <= end:
            return "ok", f"Asks for graduates {start[0]}–{end[0]}; you graduate {label}."
        late = (mine[0] - end[0]) * 12 + mine[1] - end[1]
        if 0 < late <= GRAD_GRACE_MONTHS:
            return "warn", (f"Asks for graduation by {end[1]}/{end[0]}; you graduate {label}, "
                            "just after. Worth applying.")
        return "fail", (f"Asks for graduation between {start[1]}/{start[0]} and "
                        f"{end[1]}/{end[0]}; you graduate {label}.")
    if found := _GRAD_FROM.search(text):
        start = _ym(found.groups(), 0 if found.group(3) else 3, end=False)
        return ("fail" if mine < start else "ok"), (
            f"Asks for graduation in {start[1]}/{start[0]} or later; you graduate {label}.")
    if (_RETURNING.search(text) or _RETURNING.search(role)) and not masters_admitted:
        term = _TERM_YEAR.search(role) or _TERM_YEAR.search(text)
        if term and mine < (int(term.group(1)), 9):
            return "fail", (f"Wants students returning to school after {term.group(0)}; "
                            f"you graduate {label}.")
        return "warn", f"Wants students returning to school; you graduate {label}."
    if found := _UNDERCLASS.search(text):
        return ("warn" if _FINAL_YEAR_TOO.search(text) else "fail"), (
            f"Wants {found.group(0).lower().rstrip('s')} students; you graduate {label}.")
    if found := _GRAD_ONE.search(text):
        year, _month = _ym(found.groups(), 0, end=True)
        first = _ym(found.groups(), 0, end=False)
        if found.group(2) and found.group(2).lower() == "summer":
            first = (year, 6)  # A June graduate is a summer graduate.
        soft = _SOFT_DATE.search(text, max(0, found.start() - 30), found.end())
        if first > mine and not soft:
            when = f"{first[1]}/{year}" if found.group(1) or found.group(2) else str(year)
            return "fail", f"Asks for graduation in {when}; you graduate {label}."
        if year == mine[0]:
            return "ok", f"Mentions graduating in {year}; you graduate {label}."
        return "warn", f"Mentions graduating in {year}; you graduate {label}."
    return "unknown", "No class-year limit stated."


def sponsorship(text: str, sponsorship_ok: str, needs: bool | None) -> tuple[Verdict, str]:
    no_sponsor = sponsorship_ok == "No" or bool(_NO_SPONSOR.search(text))
    if no_sponsor:
        if needs:
            return "fail", "Does not sponsor visas, and your profile says you need sponsorship."
        if needs is None:
            return "warn", "Does not sponsor visas; your profile does not say whether you need it."
        return "ok", "Does not sponsor visas; your profile says you don't need it."
    if _SPONSORS.search(text):
        return "ok", "Says it sponsors visas."
    return "unknown", "Sponsorship not mentioned."


def experience(text: str, max_years: int) -> tuple[Verdict, str]:
    years = eligibility.min_required_years(text)
    if years is None:
        return "unknown", "No years-of-experience floor stated."
    if years <= 1:
        return "ok", f"Asks for {years} year{'s' if years != 1 else ''} of experience."
    if years <= max_years:
        return "warn", f"Asks for {years} years of experience."
    return "fail", f"Asks for {years}+ years of experience (your limit is {max_years})."


def assess(inputs: FitInputs, settings: FitSettings | None = None) -> FitResult:
    settings = settings or FitSettings()
    text = inputs.jd_text
    checks: list[FitCheck] = []

    coverage = (inputs.coverage_matched / inputs.coverage_total
                if inputs.coverage_total > 0 else None)
    if coverage is None:
        checks.append(FitCheck(name="coverage", verdict="unknown",
                               detail="Must-have skills not read yet."))
    else:
        verdict: Verdict = "ok" if coverage >= settings.tier_a_coverage else "warn"
        checks.append(FitCheck(
            name="coverage", verdict=verdict,
            detail=f"Your resume shows {inputs.coverage_matched} of {inputs.coverage_total} "
                   "must-have skills."))

    hard = [r for r in inputs.screen_reasons if _HARD_REASONS.search(r)]
    if hard or inputs.citizenship_required == "Yes":
        checks.append(FitCheck(name="work_authorization", verdict="fail",
                               detail="Requires citizenship or a security clearance."))

    for name, (verdict, detail) in (
        ("grad_window", grad_window(text, inputs.role, inputs.grad_month,
                                    settings.masters_admitted)),
        ("sponsorship", sponsorship(text, inputs.sponsorship_ok, inputs.needs_sponsorship)),
        ("experience", experience(text, settings.max_years)),
    ):
        checks.append(FitCheck(name=name, verdict=verdict, detail=detail))  # type: ignore[arg-type]

    if inputs.seniority:
        if "seniority_mismatch" in inputs.screen_flags:
            detail = f"Read as {inputs.seniority}, but the title says early career."
            checks.append(FitCheck(name="seniority", verdict="warn", detail=detail))
        elif inputs.seniority in settings.allowed_seniority:
            checks.append(FitCheck(name="seniority", verdict="ok",
                                   detail=f"{inputs.seniority.capitalize()} level."))
        elif not eligibility.is_early_career_title(inputs.role):
            checks.append(FitCheck(name="seniority", verdict="fail",
                                   detail=f"{inputs.seniority.capitalize()} level role."))

    if settings.lanes:
        hits = [lane for lane in settings.lanes
                if lane in LANES and LANES[lane].search(inputs.role)]
        checks.append(FitCheck(
            name="lane", verdict="ok" if hits else "warn",
            detail=(f"In your lane: {LANE_LABELS[hits[0]]}." if hits
                    else "Outside the lanes you picked.")))

    if inputs.location and inputs.authorized_countries:
        places = posting_location.parse(inputs.location)
        named = [p for p in places if p.countries]
        allowed = {c.upper() for c in inputs.authorized_countries}
        if named and not any({c.upper() for c in p.countries} & allowed for p in named):
            checks.append(FitCheck(name="location", verdict="warn",
                                   detail="In a country you are not authorized to work in."))

    verdicts = {check.verdict for check in checks}
    if "fail" in verdicts:
        tier: Tier = "C"
    elif "warn" not in verdicts and coverage is not None and coverage >= settings.tier_a_coverage:
        tier = "A"
    else:
        tier = "B"
    return FitResult(tier=tier, checks=checks, coverage=coverage)
