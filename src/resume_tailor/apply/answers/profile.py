"""Applicant form-filling profile — work auth, address, EEO, canned Q&A.

Lives beside ``settings.json`` as ``applicant_profile.json`` so
``PUT /api/settings`` cannot silently drop it. Never part of ``MasterResume``.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from resume_tailor import config
from resume_tailor.infra import atomic, secret_store
from resume_tailor.infra.per_person import StoredPath

_log = logging.getLogger(__name__)

WorkAuthorization = Literal["", "citizen", "permanent_resident", "visa_holder", "other"]
VisaStatus = Literal[
    "", "none", "f1", "f1_opt", "f1_stem_opt", "f1_cpt", "h1b", "h4_ead", "other"
]
ClassYear = Literal["", "freshman", "sophomore", "junior", "senior", "graduate"]
SecurityClearance = Literal["", "none", "eligible", "secret", "top_secret"]
NoticeUnit = Literal["day", "week", "month"]

VISA_LABELS: dict[str, str] = {
    "none": "No visa needed (citizen or permanent resident)",
    "f1": "F-1 student",
    "f1_opt": "F-1 (OPT)",
    "f1_stem_opt": "F-1 (STEM OPT)",
    "f1_cpt": "F-1 (CPT)",
    "h1b": "H-1B",
    "h4_ead": "H-4 EAD",
    "other": "Other",
}


def sponsorship_from_visa(visa: str) -> tuple[bool, bool] | None:
    """``(sponsorship now, sponsorship in future)`` a visa status implies, else None.

    Only a default: an explicit Yes/No on the profile always wins. F-1 students (CPT,
    OPT, STEM OPT) and H-4 EAD holders can work now but need sponsorship later; an H-1B
    holder needs a transfer now. "Other" implies nothing.
    """
    return {
        "none": (False, False),
        "f1": (False, True),
        "f1_cpt": (False, True),
        "f1_opt": (False, True),
        "f1_stem_opt": (False, True),
        "h4_ead": (False, True),
        "h1b": (True, True),
    }.get(visa)


#: Veteran self-identification is four answers, not Yes/No: forms tell "not a veteran"
#: from "a veteran, just not a protected one" (CACI, 2026-09), and a Yes/No profile could
#: not say which applied. Blank skips the question. Matching: `field_matcher.VETERAN_TIERS`.
VeteranStatus = Literal["", "protected", "veteran_not_protected", "not_veteran", "decline"]
VETERAN_CHOICES: tuple[str, ...] = ("", "protected", "veteran_not_protected", "not_veteran", "decline")
VETERAN_LABELS: dict[str, str] = {
    "protected": "I am a protected veteran",
    "veteran_not_protected": "I am a veteran, but not a protected veteran",
    "not_veteran": "I am not a veteran",
    "decline": "Decline to self-identify",
}


class EEOAnswers(BaseModel):
    """Voluntary self-identification answers; "decline" picks the form's decline option."""

    gender: str = "decline"
    race: str = "decline"
    race_detail: str = ""
    hispanic_latino: bool | None = None
    hispanic_latino_declined: bool = False
    veteran: VeteranStatus = "decline"
    #: The free-text answer an older profile held ("No") when it was converted to a
    #: ``veteran`` category; the Profile page asks the applicant to confirm the
    #: conversion and clears this once they have.
    veteran_legacy: str = ""
    disability: str = "decline"
    sexual_orientation: str = "decline"

    @model_validator(mode="before")
    @classmethod
    def _migrate_veteran(cls, data: Any) -> Any:
        """Read a pre-category ``veteran`` answer ("No", "Yes", a long-form sentence)."""
        if not isinstance(data, dict):
            return data
        raw = data.get("veteran")
        if not isinstance(raw, str) or raw in VETERAN_CHOICES:
            return data
        from resume_tailor.apply.forms.field_matcher import veteran_category  # noqa: PLC0415

        text = raw.strip()
        category = "" if not text else veteran_category(text) or "decline"
        migrated = {**data, "veteran": category}
        if text and text.casefold() != "decline":
            # "No" could mean "not a veteran" or "not a *protected* veteran": asked, not assumed.
            migrated["veteran_legacy"] = migrated.get("veteran_legacy") or text
        return migrated


#: Proficiency categories and levels a language row may carry; forms word their own
#: options, matched by rank (`field_matcher.level_option`).
LANGUAGE_CATEGORIES = ("Overall", "Reading", "Speaking", "Writing", "Comprehension")
LANGUAGE_LEVELS = ("Beginner", "Intermediate", "Advanced", "Fluent", "Native")


class LanguageEntry(BaseModel):
    """One spoken language: fluency flag and a level per category (blank = not asked)."""

    language: str = ""
    fluent: bool = False
    levels: dict[str, str] = Field(default_factory=dict)


#: 1: government-employee and conflict-of-interest answers have no default "No".
ANSWERS_VERSION = 1
#: Yes/No facts an older profile defaulted to "No" without asking (audit #31).
_UNCONFIRMED_NO = ("government_employee", "conflict_of_interest")


class ApplicantProfile(BaseModel):
    """Flat answers reused across ATS forms; not resume content."""

    first_name: str = ""
    middle_name: str = ""
    last_name: str = ""
    preferred_name: str = ""
    pronouns: str = ""
    email: str = ""
    phone: str = ""
    phone_device_type: str = ""
    phone_country_code: str = "+1"
    phone_country_region: str = ""
    address_line1: str = ""
    address_line2: str = ""
    city: str = ""
    state: str = ""
    postal_code: str = ""
    country: str = "United States"
    linkedin_url: str = ""
    github_url: str = ""
    portfolio_url: str = ""
    #: When True, filler only fills ``portfolio_url`` into labels that explicitly
    #: mention portfolio/personal site/website — never a generic "URL" field.
    portfolio_only_when_asked: bool = True
    work_authorization: WorkAuthorization = ""
    authorized_to_work: bool | None = None
    #: The first of ``authorization_countries`` (kept for older readers).
    authorization_country: str = ""
    #: Every country the applicant may work in without sponsorship ("United States",
    #: "Vietnam"); a posting elsewhere is answered "not authorized, needs sponsorship".
    authorization_countries: list[str] = Field(default_factory=list)
    #: Country of citizenship, for export-control questions ("a citizen of Iran, Cuba...").
    citizenship: str = ""
    #: "Are you a current or former government employee / have you served in the military?"
    #: None = not answered: Fill leaves the question for the applicant (audit #31).
    government_employee: bool | None = None
    #: "Do you have a conflict of interest (outside work, ties to a customer or competitor)?"
    conflict_of_interest: bool | None = None
    requires_sponsorship_now: bool | None = None
    requires_sponsorship_future: bool | None = None
    f1_opt_eligible: bool | None = None
    #: "YYYY-MM-DD"; a legacy free-text date is converted on load (`_normalize_dates`).
    earliest_start: str = ""
    #: Structured notice period; ``notice_period`` is its display string ("2 weeks"),
    #: kept so older readers work. Forms ask in other units, so `notice.py` converts.
    notice_period_value: int | None = Field(default=None, ge=0, le=999)
    notice_period_unit: NoticeUnit = "week"
    notice_period: str = ""
    #: Completed qualification (a standard picker value or custom text). Other education
    #: facts (school, major, degree, GPA and dates) come from the master
    #: resume's education entries (`packet_fields._build_education`).
    highest_education_obtained: str = ""
    salary_expectation: str = ""
    #: Structured range behind salary answers (`apply/salary.py`); seeded once from
    #: ``salary_expectation`` when all four are empty.
    salary_hourly_min: float | None = None
    salary_hourly_max: float | None = None
    salary_yearly_min: float | None = None
    salary_yearly_max: float | None = None
    willing_to_relocate: bool | None = None
    #: "Are you available to work during the work period specified in the job posting?"
    #: (an internship's dates); blank leaves the question for the applicant.
    available_for_work_period: bool | None = None
    location_preference: str = ""
    over_18: bool | None = None
    relatives_at_company: bool | None = None
    #: "Are you currently subject to a non-compete agreement?"
    subject_to_noncompete: bool | None = None
    referred_by: str = ""
    how_heard: str = "Found through a job postings aggregator."
    workday_email: str = ""
    workday_password: str = ""
    #: Drives sponsorship defaults (`sponsorship_from_visa`) and "Visa status" questions.
    visa_status: VisaStatus = ""
    #: "YYYY-MM"; overrides the resume's education end date on forms. Blank = resume.
    graduation_date: str = ""
    #: Blank = derived from the graduation date (`packet_profile_fields.class_year_for`).
    class_year: ClassYear = ""
    #: Blank = earliest undergraduate start year, like automatic class standing.
    high_school_graduation_year: str = Field(default="", pattern=r"^$|^\d{4}$")
    #: Agree to required routine notices: privacy, EEO and data notices, screening
    #: consent. Optional opt-ins are always declined.
    auto_accept_notices: bool = True
    #: Agree to binding ones too: terms, arbitration, certifications that the application
    #: is accurate, typed e-signatures (`form_facts.agreement`). Off until opted in.
    auto_accept_agreements: bool = False
    #: Explicit answers to broad recruiting questions; unset means ask the applicant.
    consider_other_positions: bool | None = None
    minimum_qualifications_answer: bool | None = None
    experience_basis: Literal["experience", "experience_projects", "experience_projects_education", "custom"] = "experience"
    experience_years_custom: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    #: Overrides the resume's GPA on forms ("3.7/4.0"). Blank = resume.
    gpa_display: str = ""
    #: Uploaded transcript (PDF) in the workspace's files folder, for transcript uploads.
    transcript_path: StoredPath = ""
    #: Uploaded portfolio / work sample (PDF), for "Portfolio" upload fields.
    portfolio_path: StoredPath = ""
    security_clearance: SecurityClearance = ""
    drivers_license: bool | None = None
    hours_per_week_available: int | None = Field(default=None, ge=0, le=80)
    #: A school (.edu) address for forms that ask for one; blank = the email when .edu.
    school_email: str = ""
    eeo: EEOAnswers = Field(default_factory=EEOAnswers)
    languages: list[LanguageEntry] = Field(default_factory=list)
    custom_answers: dict[str, str] = Field(default_factory=dict)

    #: The file's answer-defaults stamp (`load_profile` migrates older files once).
    answers_version: int = ANSWERS_VERSION

    @model_validator(mode="before")
    @classmethod
    def _split_acknowledgements(cls, data: Any) -> Any:
        """A profile saved before notices and agreements were split keeps its notices
        choice; agreements start off (audit #32)."""
        if not isinstance(data, dict) or "auto_accept_routine_acknowledgements" not in data:
            return data
        out = dict(data)
        legacy = out.pop("auto_accept_routine_acknowledgements")
        out.setdefault("auto_accept_notices", bool(legacy) if legacy is not None else True)
        return out

    @model_validator(mode="before")
    @classmethod
    def _sync_notice_period(cls, data: Any) -> Any:
        """Keep the structured notice period and its display string in agreement.

        A number wins; otherwise the free text an older profile held is parsed
        ("Two weeks" -> 2 weeks, "immediately" -> 0). Text that states no amount
        ("negotiable") stays as typed with no number.
        """
        if not isinstance(data, dict):
            return data
        from resume_tailor.apply.answers import notice  # noqa: PLC0415

        value, unit = data.get("notice_period_value"), data.get("notice_period_unit") or "week"
        if isinstance(value, int) and not isinstance(value, bool):
            return {**data, "notice_period_unit": unit, "notice_period": notice.label(value, unit)}
        parsed = notice.parse(str(data.get("notice_period") or ""))
        if parsed is None:
            return {**data, "notice_period_value": None}
        amount, parsed_unit = parsed
        return {
            **data,
            "notice_period_value": amount,
            "notice_period_unit": parsed_unit,
            "notice_period": notice.label(amount, parsed_unit),
        }

    @model_validator(mode="before")
    @classmethod
    def _default_phone_region(cls, data: Any) -> Any:
        """Fill a blank phone region from the dial code, so shared codes ("+1") resolve.

        The profile's own country wins when it uses that code; otherwise the first
        country listed with it. A code no country uses is left alone.
        """
        if not isinstance(data, dict) or str(data.get("phone_country_region") or "").strip():
            return data
        from resume_tailor.apply.answers import reference_data  # noqa: PLC0415

        code = str(data.get("phone_country_code") or "+1").strip()
        home = reference_data.country(str(data.get("country") or "United States"))
        if home is not None and home["dial"] == code:
            return {**data, "phone_country_region": home["name"]}
        sharing = [entry for entry in reference_data.COUNTRIES if entry["dial"] == code]
        return {**data, "phone_country_region": sharing[0]["name"]} if sharing else data

    @model_validator(mode="before")
    @classmethod
    def _normalize_dates(cls, data: Any) -> Any:
        """Store the earliest start as ISO and the graduation month as YYYY-MM."""
        if not isinstance(data, dict):
            return data
        from resume_tailor.content import dates  # noqa: PLC0415

        out = dict(data)
        for key, precision in (("earliest_start", "day"), ("graduation_date", "month")):
            raw = out.get(key)
            if isinstance(raw, str) and raw.strip():
                out[key] = dates.normalize(raw, precision)
        return out

    @model_validator(mode="before")
    @classmethod
    def _sync_authorization_countries(cls, data: Any) -> Any:
        """The list is the source of truth; a profile saved before it existed seeds it
        from ``authorization_country``, which then mirrors the list's first entry."""
        if not isinstance(data, dict):
            return data
        raw = data.get("authorization_countries") or []
        countries = list(dict.fromkeys(str(c).strip() for c in raw if str(c).strip()))
        single = str(data.get("authorization_country") or "").strip()
        if not countries and single:
            countries = [single]
        return {
            **data,
            "authorization_countries": countries,
            "authorization_country": countries[0] if countries else "",
        }

    @model_validator(mode="before")
    @classmethod
    def _seed_salary_range(cls, data: Any) -> Any:
        """Seed the structured range from the free-text expectation, once.

        Only a profile saved before the range existed (none of its keys present) is
        seeded; a range the applicant later cleared stays cleared.
        """
        keys = ("salary_hourly_min", "salary_hourly_max", "salary_yearly_min", "salary_yearly_max")
        if not isinstance(data, dict) or any(key in data for key in keys) or not data.get("salary_expectation"):
            return data
        from resume_tailor.apply.answers.salary import profile_ranges

        ranges = profile_ranges(str(data["salary_expectation"]))
        seeded = dict(data)
        if "hour" in ranges:
            seeded["salary_hourly_min"], seeded["salary_hourly_max"] = ranges["hour"]
        if "year" in ranges:
            seeded["salary_yearly_min"], seeded["salary_yearly_max"] = ranges["year"]
        return seeded


def _path() -> Path:
    """Active workspace's applicant-profile path."""
    return config.APPLICANT_PROFILE_PATH


#: Education facts a profile held before the master resume became their only source.
_LEGACY_EDUCATION = ("school", "degree_level", "major", "gpa", "education_start_month", "graduation_month")


def _backup(path: Path) -> None:
    """Timestamped ``.bak.json`` sibling, the naming the master-resume saves use."""
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path.with_suffix(f".{stamp}.bak.json").write_text(path.read_text(encoding="utf-8"), encoding="utf-8")


def _migrate_education(path: Path, raw: dict[str, Any]) -> None:
    """Move a legacy profile's major and GPA into its master-resume entry, once.

    Only blanks on the resume entry whose school matches are filled; both files are backed
    up first, and the profile is rewritten without the legacy keys. When the resume cannot
    be read, nothing is touched and the next load tries again.
    """
    from resume_tailor.apply.forms import field_matcher
    from resume_tailor.content import data

    try:
        resume = data.load()
    except Exception:  # noqa: BLE001 - no readable resume yet: retry on a later load
        return
    school = str(raw.get("school") or "").strip()
    schools = [edu.school for edu in resume.education]
    match = field_matcher.closest_option(schools, school, key="school") if school else None
    entries = [edu for edu in resume.education if match is not None and edu.school == match]
    if len(entries) == 1:
        entry = entries[0]
        major, gpa = str(raw.get("major") or "").strip(), str(raw.get("gpa") or "").strip()
        if (major and not entry.majors) or (gpa and not entry.gpa):
            entry.majors = entry.majors or ([major] if major else [])
            entry.gpa = entry.gpa or gpa
            resume_path = config.MASTER_RESUME_PATH
            _backup(resume_path)
            resume_path.write_text(
                json.dumps(resume.model_dump(by_alias=True), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
    elif school:
        _log.warning("profile education for %r matched no single resume entry; not migrated", school)
    _backup(path)
    save_profile(ApplicantProfile.model_validate(raw))


def _unconfirm_defaults(path: Path, raw: dict[str, Any]) -> dict[str, Any]:
    """Turn a stored default "No" for government employment or a conflict of interest
    into "not answered", once: older profiles saved "No" without asking. A Yes stays."""
    out = {**raw, "answers_version": ANSWERS_VERSION}
    for key in _UNCONFIRMED_NO:
        if out.get(key) is False:
            out[key] = None
    _backup(path)
    save_profile(ApplicantProfile.model_validate(out))
    return out


#: Secret-store key of the profile's Workday password (see `secret_store.profile_name`).
_PASSWORD_SECRET = "workday_password"


def _stored_password() -> str:
    try:
        return secret_store.get(secret_store.profile_name(_PASSWORD_SECRET)) or ""
    except secret_store.SecretStoreError as exc:
        _log.warning("could not read the saved Workday password: %s", exc)
        return ""


def load_profile() -> tuple[ApplicantProfile, bool]:
    """Load the profile; return ``(profile, seeded)`` where seeded means file was missing.

    ``workday_password`` is filled from the secret store; the JSON file holds it only
    when the store could not take it (see `save_profile`). A plaintext password found
    in the file is moved into the store once, after a backup.
    """
    path = _path()
    if not path.is_file():
        return ApplicantProfile(), True
    raw = json.loads(path.read_text(encoding="utf-8"))
    if config.is_server() and isinstance(raw, dict) and raw.pop("workday_password", ""):
        # An older file copied here: take it off this disk before anything backs it up.
        atomic.write_text(path, json.dumps(raw, indent=2) + "\n")
    if isinstance(raw, dict) and any(key in raw for key in _LEGACY_EDUCATION):
        _migrate_education(path, raw)
    if isinstance(raw, dict) and int(raw.get("answers_version") or 0) < ANSWERS_VERSION:
        raw = _unconfirm_defaults(path, raw)
    profile = ApplicantProfile.model_validate(raw)
    if config.is_server():
        return profile, False
    if profile.workday_password:
        _backup(path)
        save_profile(profile)
    else:
        profile.workday_password = _stored_password()
    return profile, False


def load_languages() -> list[LanguageEntry] | None:
    """The profile's spoken languages for screening, without touching the secret store.

    An absent profile lists none (``[]``); an unreadable one gives None, so the language
    screen is skipped rather than guessed.
    """
    path = _path()
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [LanguageEntry.model_validate(entry) for entry in raw.get("languages") or []]
    except (OSError, ValueError, AttributeError):
        return None


def save_profile(profile: ApplicantProfile) -> ApplicantProfile:
    """Write ``applicant_profile.json`` atomically and return the saved model.

    The Workday password goes to the secret store and the file gets an empty string.
    An empty password leaves the stored one alone (`clear_workday_password` removes
    it), so code that rebuilds a profile from the file cannot wipe it by accident. If
    the store refuses the password (a locked keychain), it stays in the file rather
    than being lost, and a warning is logged.
    """
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    on_disk = profile.model_dump()
    if config.is_server():
        if profile.workday_password:
            raise ValueError("Save your Workday password in the laptop app.")
        on_disk.pop("workday_password")
    elif profile.workday_password:
        try:
            secret_store.set(
                secret_store.profile_name(_PASSWORD_SECRET), profile.workday_password
            )
            on_disk["workday_password"] = ""
        except secret_store.SecretStoreError as exc:
            _log.warning("Workday password kept in applicant_profile.json: %s", exc)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(on_disk, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)
    return profile


def clear_workday_password() -> None:
    """Forget the active profile's saved Workday password."""
    secret_store.delete(secret_store.profile_name(_PASSWORD_SECRET))
