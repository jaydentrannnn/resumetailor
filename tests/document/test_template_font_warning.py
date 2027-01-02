"""Warn about unavailable fonts only where LibreOffice makes the PDF."""

import docx

from resume_tailor import config
from resume_tailor.document import system_fonts
from resume_tailor.web import template_info


def test_missing_and_metric_compatible_fonts(tmp_path, monkeypatch):
    path = tmp_path / "template.docx"
    doc = docx.Document()
    doc.styles["Normal"].font.name = "Missing Body"
    doc.add_paragraph("Inherited")
    for name in ("Calibri", "Cambria", "Arial", "Times New Roman", "Courier New", "Installed"):
        doc.add_paragraph().add_run("Sample").font.name = name
    doc.save(path)
    monkeypatch.setattr(config, "DEFAULT_TEMPLATE_PATH", path)
    monkeypatch.setattr(config, "PDF_BACKEND", "soffice")
    monkeypatch.setattr(system_fonts, "installed", lambda: [
        "carlito", "Caladea", "Liberation Sans", "Liberation Serif", "Liberation Mono", "Installed",
    ])
    warning = system_fonts.template_warning()
    assert "Missing Body" in warning and "Calibri" not in warning and "Installed" not in warning
    assert warning == template_info.info().font_warning
    fonts = tmp_path / "office" / "share" / "fonts" / "truetype"
    fonts.mkdir(parents=True)
    (fonts / "own.ttf").write_bytes(b"x")
    monkeypatch.setattr(config, "SOFFICE_BINARY", str(tmp_path / "office" / "program" / "soffice"))
    monkeypatch.setattr(system_fonts, "families_in", lambda path: ["Missing Body"])
    assert not system_fonts.template_warning()  # LibreOffice brings it
    monkeypatch.setattr(config, "PDF_BACKEND", "word")
    assert not system_fonts.template_warning()
    monkeypatch.setattr(config, "PDF_BACKEND", "soffice")
    path.write_bytes(b"unreadable")
    assert not system_fonts.template_warning()
