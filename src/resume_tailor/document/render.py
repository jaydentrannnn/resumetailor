"""Template filling and PDF measurement — the layout half of the pipeline.

This is the only module that touches the document, and it does so mechanically: it maps
already-final strings onto placeholders. No text is generated here, and nothing here is
ever shown to the model.
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from docxtpl import DocxTemplate, RichText
from jinja2.exceptions import SecurityError
from jinja2.sandbox import SandboxedEnvironment

from .. import config
from ..content.data import MasterResume
from ..infra import telemetry
from . import convert, date_style, template_style
from .cover_settings import CoverSettings
from .template_profile import ContactField, active_layout

#: Word renders hyperlinks in this blue by convention; matching it keeps a rendered
#: project link visually identical to the one in the original export.
_LINK_COLOR = "0000EE"

#: Character style LibreOffice requires on hyperlink runs to export them as PDF Link
#: annotations. Without the style *and* a matching definition in styles.xml, soffice
#: paints the blue underline but drops the click target (Word keeps links either way).
#: See https://bugs.documentfoundation.org/show_bug.cgi?id=146575 and the Stack Overflow
#: report that confirmed editing a link in LO injects this rStyle.
_HYPERLINK_STYLE = "InternetLink"

#: Contact-line separator matching the Google Docs export (U+2022 bullet).
_CONTACT_SEP = " \u2022 "


def _run_kwargs(run) -> dict:
    """The direct character formatting of a template run, as `RichText.add` arguments."""
    font = run.font
    found: dict = {}
    if font.name:
        found["font"] = font.name
    if font.size:
        found["size"] = int(round(font.size.pt * 2))
    if run.bold:
        found["bold"] = True
    if run.italic:
        found["italic"] = True
    if font.color is not None and font.color.rgb is not None:
        found["color"] = str(font.color.rgb)
    return found


_RICH_TAG = re.compile(r"\{\{r\s+([\w.]+)\s*\}\}")


def _tag_formats(tpl: DocxTemplate) -> dict[str, dict]:
    """Formatting of the run each `{{r tag }}` sits in, by tag name.

    docxtpl replaces the whole run holding a `{{r }}` tag with the RichText's own runs,
    so the tag run's font and size are lost unless the RichText restates them. The
    template keeps that run (emptied) with its properties, which is where they are read.
    """
    cached = getattr(tpl, "_rt_tag_formats", None)
    if cached is not None:
        return cached
    from .docx_text import iter_document_paragraphs  # noqa: PLC0415

    found: dict[str, dict] = {}
    if not hasattr(tpl, "init_docx"):  # a test double standing in for the template
        return found
    tpl.init_docx(reload=False)
    for paragraph, _location in iter_document_paragraphs(tpl.docx):
        for run in paragraph.runs:
            match = _RICH_TAG.search(run.text or "")
            if match and match.group(1) not in found:
                found[match.group(1)] = _run_kwargs(run)
    tpl._rt_tag_formats = found
    return found


def _add_hyperlink(
    rt: RichText,
    text: str,
    url_id: str | None,
    fmt: dict | None = None,
    links: template_style.Links | None = None,
) -> None:
    """Append linked (or plain) text with the LibreOffice-safe InternetLink run style.

    `url_id` None means a labelled project with no URL — keep the label, skip the link.
    `fmt` is the surrounding template run's font/size, restated because RichText drops it.
    `links` is the template's link look (`template_style.Links`; default blue, underlined).
    The InternetLink style stays either way (LibreOffice needs it for a live PDF link);
    colour and underline are restated on the run, which wins over the style.
    """
    fmt = fmt or {}
    links = links or template_style.DEFAULT.links
    if not url_id:
        rt.add(text, **fmt)
        return
    if links.color == "blue":
        color = _LINK_COLOR
    else:
        color = fmt.get("color") if fmt.get("color") != _LINK_COLOR else None
    start = len(rt.xml)
    rt.add(
        text,
        **{
            **fmt,
            "url_id": url_id,
            "style": _HYPERLINK_STYLE,
            "color": color or "auto",
            "underline": links.underline,
        },
    )
    if not links.underline:
        # RichText cannot write `w:u="none"`, which the run needs to beat the style.
        added = rt.xml[start:].replace("</w:rPr>", '<w:u w:val="none"/></w:rPr>', 1)
        rt.xml = rt.xml[:start] + added


def _ensure_pdf_hyperlink_styles(docx_path: Path) -> None:
    """Guarantee every hyperlink run carries InternetLink and the style is defined.

    Google Docs exports (and therefore our template) omit the Hyperlink/InternetLink
    character style. docxtpl can emit `w:rStyle` via RichText, but LibreOffice still
    ignores the link unless `styles.xml` defines that styleId. Patching after save keeps
    existing templates working without a rebuild.
    """
    import re

    raw = docx_path.read_bytes()
    out_buf = io.BytesIO()
    changed = False
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zin, zipfile.ZipFile(
        out_buf, "w", compression=zipfile.ZIP_DEFLATED
    ) as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "word/document.xml":
                xml = data.decode("utf-8")

                def inject(match: re.Match[str]) -> str:
                    """Add InternetLink rStyle to the first rPr inside one hyperlink."""
                    block = match.group(0)
                    if f'w:val="{_HYPERLINK_STYLE}"' in block:
                        return block
                    if "<w:rPr>" not in block:
                        # RichText always emits rPr when color/underline/style are set; a
                        # bare hyperlink still needs a property bag for the style.
                        block = block.replace(
                            "<w:r>",
                            f'<w:r><w:rPr><w:rStyle w:val="{_HYPERLINK_STYLE}"/></w:rPr>',
                            1,
                        )
                        return block
                    return re.sub(
                        r"(<w:rPr>)",
                        rf'\1<w:rStyle w:val="{_HYPERLINK_STYLE}"/>',
                        block,
                        count=1,
                    )

                new_xml = re.sub(
                    r"<w:hyperlink\b[^>]*>.*?</w:hyperlink>",
                    inject,
                    xml,
                    flags=re.S,
                )
                if new_xml != xml:
                    changed = True
                    data = new_xml.encode("utf-8")
            elif info.filename == "word/styles.xml":
                xml = data.decode("utf-8")
                if f'w:styleId="{_HYPERLINK_STYLE}"' not in xml:
                    style = (
                        f'<w:style w:type="character" w:styleId="{_HYPERLINK_STYLE}">'
                        f'<w:name w:val="Hyperlink"/>'
                        f"<w:rPr>"
                        f'<w:color w:val="{_LINK_COLOR}"/>'
                        f'<w:u w:val="single"/>'
                        f"</w:rPr>"
                        f"</w:style>"
                    )
                    if "</w:styles>" not in xml:
                        raise RuntimeError(
                            f"{docx_path.name}: styles.xml missing </w:styles>; "
                            "cannot register InternetLink for PDF hyperlinks."
                        )
                    xml = xml.replace("</w:styles>", style + "</w:styles>")
                    changed = True
                    data = xml.encode("utf-8")
            # ZipInfo date_time must stay valid; writestr(info, data) preserves metadata.
            zout.writestr(info, data)

    if changed:
        docx_path.write_bytes(out_buf.getvalue())


def format_month(value: str, style: date_style.DateStyle | None = None) -> str:
    """Render a `YYYY-MM` month as `Mon YYYY` (or the template's style), passing anything
    else through.

    Free-text values like "present" are deliberately left alone rather than rejected —
    the master file is hand-maintained and should tolerate a human writing a date the
    way it appears on the resume.
    """
    try:
        parsed = datetime.strptime(value, "%Y-%m")
    except (ValueError, TypeError):
        return value
    return date_style.format_month(parsed.year, parsed.month, style or date_style.DEFAULT)


def format_range(start: str, end: str, style: date_style.DateStyle | None = None) -> str:
    """Format a start/end pair as `Mon YYYY - Mon YYYY` (or free text).

    ``style`` is the original resume's month style and separator (`date_style`); None is
    the legacy `Mon YYYY - Mon YYYY`.
    """
    if start == end:
        return format_month(start, style)
    separator = (style or date_style.DEFAULT)["separator"]
    return f"{format_month(start, style)}{separator}{format_month(end, style)}"


def project_date(proj, style: date_style.DateStyle | None = None) -> str:
    """A project's printed date: its range (one month when start and end match or one is
    blank), else the free-text `date`."""
    start, end = proj.start.strip(), proj.end.strip()
    if start or end:
        return format_range(start, end, style) if start and end else format_month(start or end, style)
    return format_month(proj.date, style)


_MONTH_ABBR = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}  # fmt: skip

_MONTH_YEAR_RE = re.compile(r"^([A-Za-z]{3,9})\.?\s+(\d{4})$")


def parse_month(text: str) -> str:
    """Inverse of `format_month`: `"Jan 2023"` -> `"2023-01"`.

    Anything that doesn't match a recognizable "Mon YYYY" shape (a bare year, "Present",
    free text) is passed through verbatim, unchanged — `format_month` already tolerates
    exactly this for the same reason: the master file is meant to hold whatever a human
    wrote on their resume, not force every date into a strict machine format.
    """
    stripped = text.strip()
    m = _MONTH_YEAR_RE.match(stripped)
    if not m:
        return stripped
    month = _MONTH_ABBR.get(m.group(1)[:3].lower())
    if month is None:
        return stripped
    return f"{m.group(2)}-{month:02d}"


def parse_range(text: str) -> tuple[str, str]:
    """Inverse of `format_range`: `"Jan 2023 - Present"` -> `("2023-01", "Present")`.

    Splits on the first dash-like separator only, so a free-text date that itself
    contains a hyphen (rare, but the master file does not forbid it) still yields a
    usable `end`. No separator at all puts the whole text in `start` and leaves `end`
    blank, rather than raising — an importer's job is to produce a *draft* the user
    reviews, not to reject a document for one odd date line.
    """
    parts = re.split(r"\s*[-–—]\s*", text.strip(), maxsplit=1)
    if len(parts) == 2:
        return parse_month(parts[0]), parse_month(parts[1])
    return parse_month(parts[0]), ""


def _degree_line(edu) -> str:
    """Degree text, optionally with ` | GPA: …` when the editor toggle is on."""
    if edu.show_gpa and edu.gpa.strip():
        return f"{edu.degree} | GPA: {edu.gpa.strip()}"
    return edu.degree


def _education_details(edu, separator: str = ", ") -> list[str]:
    """Detail bullets for one education entry: coursework line first, then free-text."""
    details: list[str] = []
    if edu.coursework:
        details.append("Relevant Coursework: " + separator.join(edu.coursework))
    details.extend(edu.details)
    return details


def _contact_richtext(
    resume: MasterResume,
    tpl: DocxTemplate,
    *,
    field_order: list[ContactField] | None = None,
    separator: str | None = None,
    tag: str = "contact",
    links: template_style.Links | None = None,
) -> RichText:
    """Build the contact line as RichText with labelled LinkedIn/GitHub hyperlinks.

    Empty fields (and their separators) are omitted so a missing phone or GitHub does
    not leave a dangling separator. Labels are short ("LinkedIn", "GitHub") to keep the
    centered line from wrapping when both profiles are present.

    `field_order` / `separator` come from the active template profile when present;
    otherwise the Google Docs defaults (`_CONTACT_SEP`, location→…→github) apply.
    """
    contact = resume.contact
    order = field_order or [
        "location",
        "email",
        "phone",
        "linkedin",
        "github",
    ]
    sep = _CONTACT_SEP if separator is None else separator

    value_for: dict[str, tuple[str, str | None]] = {
        "location": (contact.location.strip(), None),
        "email": (contact.email.strip(), None),
        "phone": (contact.phone.strip(), None),
        "linkedin": ("LinkedIn", contact.linkedin.strip() or None),
        "github": ("GitHub", contact.github.strip() or None),
    }

    parts: list[tuple[str, str | None]] = []
    for key in order:
        text, url = value_for[key]
        if key in ("linkedin", "github"):
            # Need both a label and a URL; skip when the URL is empty.
            if not url:
                continue
            parts.append((text, url))
        elif text:
            parts.append((text, None))

    fmt = _tag_formats(tpl).get(tag, {})
    rt = RichText()
    for i, (text, url) in enumerate(parts):
        if i:
            rt.add(sep, **fmt)
        if url:
            _add_hyperlink(rt, text, tpl.build_url_id(url), fmt, links)
        else:
            rt.add(text, **fmt)
    return rt


def _enabled_sections(resume: MasterResume, layout: dict | None) -> list:
    layout = layout if layout is not None else active_layout()
    enabled = layout.get("enabled") or {}
    return [
        section for section in resume.sections
        if enabled.get(config.SECTION_KIND_ENABLED_KEY[section.kind],
                       config.SECTION_KIND_ENABLED_DEFAULT[section.kind])
    ]


def page_bullet_ids(
    resume: MasterResume, bullets: dict[str, str], *, layout: dict | None = None
) -> set[str]:
    """The ids in `bullets` that render: their entry sits in an enabled section."""
    return {
        b.id
        for section in _enabled_sections(resume, layout)
        if section.kind in ("experience", "project")
        for entry in section.entries
        for b in entry.bullets
        if b.id in bullets
    }


def visible_text(
    resume: MasterResume, bullets: dict[str, str], *, layout: dict | None = None
) -> list[str]:
    """The skill-bearing text `build_context` puts on the page, one string per item.

    Same selection rules as `build_context`: enabled sections only, an entry whose
    bullets all dropped is omitted (its header and project tech with it), bullets in
    their final wording. Items: job titles, project names and tech, bullets, degree
    lines, coursework and education details, skill-group labels and items, list items.
    Pure: no template, no document.
    """
    out: list[str] = []
    for section in _enabled_sections(resume, layout):
        for entry in section.entries:
            if section.kind in ("experience", "project"):
                lines = [bullets[b.id] for b in entry.bullets if b.id in bullets]
                if lines:
                    out.append(entry.title if section.kind == "experience" else entry.name)
                    out.extend(lines)
                    out.extend(getattr(entry, "tech", []) or [])
            elif section.kind == "education":
                out.append(entry.degree)
                out.extend(entry.coursework)
                out.extend(entry.details)
            elif section.kind == "skills":
                out.append(entry.label)
                out.extend(entry.items)
            else:
                out.append(entry.text)
    return [text for text in out if text]


def build_context(
    resume: MasterResume,
    tpl: DocxTemplate,
    *,
    bullets: dict[str, str] | None = None,
    include_project_links: bool = True,
    layout: dict | None = None,
    contact_fields: list[ContactField] | None = None,
) -> dict:
    """Assemble the Jinja context for the template.

    `bullets` maps bullet id -> final text and acts as both the content source and the
    selection filter: only bullets appearing in it are rendered. An entry whose bullets
    were all dropped is omitted entirely, which is how the fit loop sheds a whole job or
    project when trimming individual lines is not enough.

    Passing `None` renders the full master resume with its original text — the mode used
    for calibration and template smoke tests.

    `include_project_links=False` suppresses the link label, its hyperlink, and the
    ` | ` separator that precedes them — same empty `RichText` a project with no link
    already produces.

    `layout` is the active template profile summary from `template_profile.active_layout`
    (contact separator/order + enabled sections). When omitted, the active profile on
    disk is loaded, falling back to legacy defaults.

    `contact_fields`, when set, overrides `layout`'s contact field order — see
    `include.contact_order`, which is what callers use to resolve a per-run override
    against the template's own default.
    """
    layout = layout if layout is not None else active_layout()
    style = template_style.from_layout(layout)
    enabled = layout.get("enabled") or {
        "education": True,
        "experience": True,
        "projects": True,
        "skills": True,
        "list_section": False,
    }

    def lines(source) -> list[str]:
        if bullets is None:
            return [b.text for b in source]
        return [bullets[b.id] for b in source if b.id in bullets]

    def render_experience(entries) -> list[dict]:
        out = []
        for job in entries:
            rendered = lines(job.bullets)
            if not rendered:
                continue
            out.append(
                {
                    "company": job.company,
                    "location": job.location,
                    "title": job.title,
                    "dates": format_range(job.start, job.end, layout.get("date_style")),
                    "bullets": rendered,
                }
            )
        return out

    def render_projects(entries) -> list[dict]:
        out = []
        for proj in entries:
            rendered = lines(proj.bullets)
            if not rendered:
                continue

            # Each project carries its own URL, so the link is built per entry rather than
            # baked into the template — see scripts/build_template.py. The template uses a
            # `{{r }}` RichText tag, so this must always be a RichText even when there is no
            # URL: a bare string there would be injected as raw XML and break on any "&".
            # The " | " separator is part of this RichText so it vanishes with the link;
            # baking it into the tech run left a dangling pipe when links were suppressed.
            link = RichText()
            if include_project_links and proj.link:
                link_fmt = _tag_formats(tpl).get("proj.link", {})
                # The separator is plain text even when the tag run carries a link's blue.
                sep_fmt = {k: v for k, v in link_fmt.items() if v != _LINK_COLOR}
                link.add(style.separators.project_link, **sep_fmt)
                _add_hyperlink(
                    link,
                    proj.link,
                    tpl.build_url_id(proj.url) if proj.url else None,
                    link_fmt,
                    style.links,
                )

            out.append(
                {
                    "name": proj.name,
                    "tech": style.separators.tech_items.join(proj.tech),
                    "link": link,
                    "date": project_date(proj, layout.get("date_style")),
                    "bullets": rendered,
                }
            )
        return out

    def render_list_items(entries) -> list[str]:
        # Never filtered by `bullets` — list items are never selected, rewritten, or
        # resized by the fit loop; they render in full, the same as skills/coursework.
        return [item.text for item in entries]

    def render_education(entries) -> list[dict]:
        return [
            {
                "school": edu.school,
                "location": edu.location,
                "dates": edu.dates,
                "degree_line": _degree_line(edu),
                "details": _education_details(edu, style.separators.coursework),
            }
            for edu in entries
        ]

    def render_skills(entries) -> list[dict]:
        # Key is `entries`, never `items`: in Jinja, `group.items` resolves to the dict's
        # built-in method rather than the key, and rendering that method's repr injects
        # invalid markup into the document. Keep context keys clear of dict attribute names.
        return [
            {"label": g.label, "entries": style.separators.skills_items.join(g.items)}
            for g in entries
        ]

    _kind_renderers = {
        "experience": render_experience,
        "project": render_projects,
        "list": render_list_items,
        "education": render_education,
        "skills": render_skills,
    }

    # Generic-mode section list — consumed only by a template tagged via
    # `template_generic.build_generic`. A section whose kind the active template cannot
    # render (no prototype) is silently omitted here; `fit.py` is what turns that into a
    # warning, since this function has no result channel of its own to carry one.
    sections = []
    for section in resume.sections:
        key = config.SECTION_KIND_ENABLED_KEY[section.kind]
        if not enabled.get(key, config.SECTION_KIND_ENABLED_DEFAULT[section.kind]):
            continue
        rendered_entries = _kind_renderers[section.kind](section.entries)
        if not rendered_entries:
            continue
        sections.append(
            {
                "id": section.id,
                "title": section.title,
                "kind": section.kind,
                "entries": rendered_entries,
            }
        )

    # Legacy flattened keys — what a fixed-mode template consumes. Built from the same
    # renderers as `sections` above so the two can never disagree on what one entry
    # renders as.
    experience = (
        render_experience(resume.experience) if enabled.get("experience", True) else []
    )
    projects = render_projects(resume.projects) if enabled.get("projects", True) else []
    skills = render_skills(resume.skills) if enabled.get("skills", True) else []
    education = render_education(resume.education) if enabled.get("education", True) else []

    context: dict = {
        "name": resume.contact.name,
        "contact": _contact_richtext(
            resume,
            tpl,
            field_order=contact_fields if contact_fields is not None else layout.get(
                "contact_field_order"
            ),
            separator=layout.get("contact_separator"),
            links=style.links,
        ),
        "education": education,
        "experience": experience,
        "projects": projects,
        "skills": skills,
        "sections": sections,
    }

    context.update(_contact_slots(resume, tpl, layout, contact_fields))
    context["custom"] = custom_values(resume, layout)
    return context


def _contact_slots(
    resume: MasterResume,
    tpl: DocxTemplate,
    layout: dict,
    contact_fields: list[ContactField] | None,
) -> dict[str, RichText]:
    """Table-layout contact block: one RichText per `ContactSlot`, keyed by index
    (`contact_slot_0`, …) — see `template_tags.CONTACT_SLOT_TAG_FMT` for why a named
    key rather than a `contact_slots[i]` subscript. Empty `layout["contact_slots"]`
    (every profile without a table-layout contact block) adds nothing. Shared by the
    resume and the cover letter, whose letterhead carries the same slot tags."""
    slots: dict[str, RichText] = {}
    for i, slot in enumerate(layout.get("contact_slots") or []):
        fields = slot.get("fields", [])
        if contact_fields is not None:
            fields = [f for f in fields if f in contact_fields]
        slots[f"contact_slot_{i}"] = (
            _contact_richtext(
                resume, tpl, field_order=fields, separator=slot.get("separator"),
                tag=f"contact_slot_{i}", links=template_style.from_layout(layout).links,
            )
            if fields
            else RichText()
        )
    return slots


def custom_values(resume: MasterResume, layout: dict) -> dict[str, str]:
    """`{{ custom["key"] }}` values: the resume's own value for each key, else the line
    as uploaded (`layout["custom_defaults"]`), so a key the person never edited renders
    exactly like the original. A resume value of "" is a deliberate removal."""
    values = dict(layout.get("custom_defaults") or {})
    values.update({f.key: f.value for f in resume.custom_fields})
    return values


@telemetry.stage("render")
def render(
    resume: MasterResume,
    *,
    bullets: dict[str, str] | None = None,
    template: Path | None = None,
    out: Path | None = None,
    include_project_links: bool = True,
    contact_fields: list[ContactField] | None = None,
    layout: dict | None = None,
) -> Path:
    """Build the context and render it to a .docx.

    Context building and rendering share one `DocxTemplate` instance deliberately:
    `build_url_id` registers hyperlink relationships on the document, so it must run
    against the same object that is ultimately saved.

    `include_project_links=False` renders projects without their link label, separator,
    or hyperlink.

    `contact_fields`, when set, overrides the active template profile's contact field
    order/inclusion — see `build_context`.

    `layout`, when set, overrides `build_context`'s default `active_layout()` disk
    read — see there. Needed whenever the template being rendered is not (or not yet)
    the one installed at `config.TEMPLATE_PROFILE_PATH`: a staged install verifying
    itself before commit, or a wizard preview of a profile that was never installed at
    all, would otherwise silently render against whatever profile happens to be live.
    """
    template = template or config.DEFAULT_TEMPLATE_PATH
    if not template.exists():
        raise FileNotFoundError(
            f"Template not found: {template}\n"
            "Generate it with: python scripts/build_template.py"
        )
    tpl = DocxTemplate(template)
    context = build_context(
        resume,
        tpl,
        bullets=bullets,
        include_project_links=include_project_links,
        contact_fields=contact_fields,
        layout=layout,
    )

    # autoescape is required, not optional. Without it a literal "&" in the content
    # ("Tools & Languages") is emitted raw into the XML and swallowed as a malformed
    # entity, and RichText hyperlinks render as empty strings. With it, plain strings
    # are escaped and RichText is passed through untouched via its __html__ hook.
    _fill(tpl, context)

    out = out or config.OUTPUT_DIR / "tailored.docx"
    out.parent.mkdir(parents=True, exist_ok=True)
    tpl.save(out)
    # LibreOffice PDF export needs InternetLink on hyperlink runs + in styles.xml;
    # without this the blue underline survives but clicks do not (Docker / soffice).
    _ensure_pdf_hyperlink_styles(out)
    return out


class TagNotAllowed(ValueError):
    """A template has a tag that tries to reach past the resume's own content."""


def _fill(tpl: DocxTemplate, context: dict[str, Any]) -> None:
    """Fill the template's tags. A .docx may come from anyone, and a plain Jinja
    environment would let a tag in it reach Python itself and run anything."""
    try:
        tpl.render(context, jinja_env=SandboxedEnvironment(), autoescape=True)
    except SecurityError as exc:
        raise TagNotAllowed(f"This template has a tag that is not allowed: {exc}") from exc


def build_letter_context(
    resume: MasterResume,
    letter,
    tpl: DocxTemplate,
    *,
    contact_fields: list[ContactField] | None = None,
    layout: dict | None = None,
    settings: CoverSettings | None = None,
) -> dict:
    """Assemble the Jinja context for a cover-letter template.

    ``letter`` is a ``coverletter.CoverLetter`` instance. Letterhead fields come from
    ``resume.contact``; body fields come from the drafted letter. ``settings`` (default:
    every block but the subject, letterhead same as the resume) picks the letterhead lines
    and the blocks that print; an explicit ``contact_fields`` still wins for the contact
    line.
    """
    layout = layout if layout is not None else active_layout()
    settings = settings if settings is not None else CoverSettings()
    if contact_fields is None:
        contact_fields = settings.contact_fields(layout)
    contact = (
        RichText()
        if contact_fields == []  # `_contact_richtext` reads an empty order as "all"
        else _contact_richtext(
            resume,
            tpl,
            field_order=contact_fields if contact_fields is not None else layout.get(
                "contact_field_order"
            ),
            separator=layout.get("contact_separator"),
            links=template_style.from_layout(layout).links,
        )
    )
    custom = {
        key: (value if settings.custom_shown(key) else "")
        for key, value in custom_values(resume, layout).items()
    }
    subject = settings.subject(
        job_title=getattr(letter, "job_title", ""), company=letter.company
    )
    blocks = settings.blocks.model_dump()
    blocks["subject"] = bool(subject)
    return {
        "name": resume.contact.name,
        "contact": contact,
        "date": letter.date,
        "inside_address": list(letter.inside_address),
        "subject": subject,
        "salutation": letter.salutation,
        "paragraphs": list(letter.paragraphs),
        "closing": settings.closing_text.strip() or letter.closing,
        "signature": letter.signature,
        "blocks": blocks,
        **_contact_slots(resume, tpl, layout, contact_fields),
        # One field each, for an own letter's «Email» etc. (`document/cover_own.py`).
        **{
            f"contact_field_{name}": _contact_richtext(
                resume, tpl, field_order=[name], separator="", tag=f"contact_field_{name}"
            )
            for name in ("location", "email", "phone", "linkedin", "github")
        },
        "custom": custom,
    }


def render_letter(
    resume: MasterResume,
    letter,
    *,
    template: Path | None = None,
    out: Path | None = None,
    contact_fields: list[ContactField] | None = None,
    layout: dict | None = None,
    settings: CoverSettings | None = None,
) -> Path:
    """Render a drafted cover letter to a ``.docx`` using the derived cover template."""
    template = template or config.COVER_TEMPLATE_PATH
    if not template.exists():
        raise FileNotFoundError(
            f"Cover letter template not found: {template}\n"
            "Generate it with: python scripts/build_cover_template.py"
        )
    tpl = DocxTemplate(template)
    context = build_letter_context(
        resume,
        letter,
        tpl,
        contact_fields=contact_fields,
        layout=layout,
        settings=settings,
    )
    _fill(tpl, context)
    out = out or config.OUTPUT_DIR / "cover_letter.docx"
    out.parent.mkdir(parents=True, exist_ok=True)
    tpl.save(out)
    _ensure_pdf_hyperlink_styles(out)
    return out


def to_pdf(docx_path: Path, pdf_path: Path | None = None, *, keep_active: bool = False) -> Path:
    """Convert a .docx to PDF using the configured engine (Word or LibreOffice).

    Which engine runs is `config.PDF_BACKEND`; see `convert.py`. Callers that can degrade
    gracefully should catch `RuntimeError` and fall back to the character budget rather
    than failing the run — `fit.fit` does exactly that.

    `keep_active` asks the engine to stay resident between conversions. Word honours it
    (its ~9s startup would otherwise be paid on every fit iteration); LibreOffice ignores
    it, being a one-shot process.
    """
    pdf_path = pdf_path or docx_path.with_suffix(".pdf")
    return convert.convert(docx_path, pdf_path, keep_active=keep_active)


def page_count(pdf_path: Path) -> int:
    from pypdf import PdfReader

    return len(PdfReader(str(pdf_path)).pages)


def line_count(pdf_path: Path) -> int:
    """Total non-blank text lines in the PDF, as physically laid out.

    Layout-mode extraction preserves visual line breaks, so a wrapped bullet counts once
    per rendered line rather than once per paragraph. This is the same measurement
    `scripts/calibrate.py` used to derive `config.LINES_PER_PAGE`, so the two are directly
    comparable — which is what lets the fit loop judge how full a page really is instead
    of trusting the character-budget estimate.
    """
    from pypdf import PdfReader

    total = 0
    for page in PdfReader(str(pdf_path)).pages:
        text = page.extract_text(extraction_mode="layout")
        total += sum(1 for line in text.split("\n") if line.strip())
    return total


def measure(docx_path: Path, *, keep_active: bool = False) -> int:
    """Render `docx_path` to PDF and return its page count."""
    return page_count(to_pdf(docx_path, keep_active=keep_active))


@telemetry.stage("measure")
def measure_detail(docx_path: Path, *, keep_active: bool = False) -> tuple[int, int]:
    """Render `docx_path` to PDF and return `(page_count, line_count)`.

    One conversion, both numbers: pages decide overflow, lines decide underflow.
    """
    pdf = to_pdf(docx_path, keep_active=keep_active)
    return page_count(pdf), line_count(pdf)


@dataclass(frozen=True)
class LineFit:
    lines: int
    last_fill: float
    chars_per_line: float


_LIGATURES = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl"})


def _layout_words(value: str) -> str:
    """Compare PDF and source text despite bullets, ligatures and word wraps."""
    value = value.translate(_LIGATURES).lower()
    value = re.sub(r"[\ue000-\uf8ff•●▪◦·]", "", value)
    value = re.sub(r"-\s*\n\s*", "", value)
    return " ".join(re.findall(r"[\w]+", value, re.UNICODE))


def _layout_from_words(
    words: list[dict], texts: dict[str, str], *, top_tolerance: float = 3.0
) -> dict[str, LineFit]:
    """Match source paragraphs to consecutive PDF word-box lines."""
    groups: list[list[dict]] = []
    for word in sorted(words, key=lambda w: (w.get("page_number", 1), w["top"], w["x0"])):
        if (
            not groups
            or word.get("page_number", 1) != groups[-1][0].get("page_number", 1)
            or abs(word["top"] - groups[-1][0]["top"]) > top_tolerance
        ):
            groups.append([])
        groups[-1].append(word)
    # Reading order within a line is by x: a hyperlink run can sit a point or two
    # above its line and would otherwise lead it, so the line never matched its source.
    for group in groups:
        group.sort(key=lambda w: w["x0"])
    lines = [" ".join(w["text"] for w in group) for group in groups]
    right_edges: dict[int, float] = {}
    for word in words:
        if _layout_words(word["text"]):
            page = word.get("page_number", 1)
            right_edges[page] = max(right_edges.get(page, 0), word["x1"])
    used: set[int] = set()
    found: dict[str, LineFit] = {}
    for bid, source in texts.items():
        target = _layout_words(source).replace(" ", "")
        if not target:
            continue
        best: tuple[int, int] | None = None
        for start in range(len(lines)):
            if start in used:
                continue
            for end in range(start + 1, min(len(lines), start + 7) + 1):
                if any(i in used for i in range(start, end)):
                    break
                candidate = _layout_words("\n".join(lines[start:end])).replace(" ", "")
                if not candidate:
                    continue
                if candidate == target:
                    best = (start, end)
                    break
                if len(candidate) > len(target):
                    break
            if best is not None:
                break
        if best is None:
            continue
        start, end = best
        para = [[w for w in group if _layout_words(w["text"])]
                for group in groups[start:end]]
        if any(not group for group in para):
            continue
        left = min(w["x0"] for group in para for w in group)
        widths = [max(w["x1"] for w in group) - left for group in para]
        # The rightmost rendered text on the page locates its text margin. A
        # paragraph's longest line can still stop short of that margin at a word.
        full_width = max(right_edges[w.get("page_number", 1)] - left
                         for group in para for w in group)
        if full_width <= 0 or max(widths) <= 0:
            continue
        full_index = widths.index(max(widths))
        full_chars = len(" ".join(w["text"] for w in para[full_index]))
        chars_per_line = full_chars * full_width / max(widths)
        found[bid] = LineFit(end - start, min(1.0, widths[-1] / full_width), chars_per_line)
        used.update(range(start, end))
    return found


def line_layout(pdf_path: Path, texts: dict[str, str]) -> dict[str, LineFit]:
    """Measure matched paragraphs in an existing PDF; omit uncertain matches."""
    import pdfplumber

    words: list[dict] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page_number, page in enumerate(pdf.pages, 1):
            words.extend({**word, "page_number": page_number} for word in page.extract_words())
    return _layout_from_words(words, texts)
