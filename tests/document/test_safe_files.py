"""A Word file from anyone: it runs no code and shows nothing but itself."""

import zipfile

import pytest
from docx import Document
from docxtpl import DocxTemplate

from resume_tailor.document import convert, render, safe_docx

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
STRICT = "http://purl.oclc.org/ooxml/wordprocessingml/main"
RELS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


@pytest.mark.parametrize("tag", [
    "{{ ''.__class__.__mro__[1].__subclasses__() }}",
    "{{ cycler.__init__.__globals__.os.popen('whoami').read() }}",
    "{{ self.__init__.__globals__ }}",
    "{{ name.__class__.__base__ }}",
    "{{ ('{0.__class__.__mro__}').format(name) }}",
])
def test_a_tag_cannot_reach_python(tmp_path, tag):
    doc = Document()
    doc.add_paragraph(tag)
    doc.save(tmp_path / "t.docx")
    tpl = DocxTemplate(tmp_path / "t.docx")
    try:
        render._fill(tpl, {"name": "Ann"})
    except ValueError:
        return
    tpl.save(tmp_path / "out.docx")
    text = "".join(p.text for p in Document(tmp_path / "out.docx").paragraphs)
    assert "class" not in text and "object" not in text, text


def _word(path, body="", rels="", extra=None, ns=W):
    """A small Word file with ``body`` in its document part and ``rels`` beside it."""
    parts = {
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/'
        'content-types"><Default Extension="xml" ContentType="application/xml"/></Types>',
        "_rels/.rels": f'<Relationships><Relationship Id="r1" Type="{RELS}/officeDocument" '
        'Target="word/document.xml"/></Relationships>',
        "word/document.xml": f'<w:document xmlns:w="{ns}" xmlns:v="urn:v"><w:body>{body}'
        "</w:body></w:document>",
        "word/_rels/document.xml.rels": f"<Relationships>{rels}</Relationships>",
        **(extra or {}),
    }
    with zipfile.ZipFile(path, "w") as out:
        for name, text in parts.items():
            out.writestr(name, text)
    return path


def _clean(tmp_path, **kwargs):
    made = safe_docx.alone(_word(tmp_path / "in.docx", **kwargs), tmp_path / "out.docx")
    with zipfile.ZipFile(made) as archive:
        return {name: archive.read(name).decode("utf-8", "replace") for name in archive.namelist()}


@pytest.mark.parametrize("kind,target,mode", [
    ("image", "file:///data/people/x/photo.png", "External"), ("image", "file:///x", ""),
    ("image", "file%3A///x", ""), ("attachedTemplate", "../x.dotx", ""),
    ("aFChunk", "chunk.html", ""), ("subDocument", "other.docx", "External"),
    ("package", "embeddings/x.docx", ""), ("image", "http://127.0.0.1/", "external"),
])
def test_pointers_to_other_files_are_dropped(tmp_path, kind, target, mode):
    rels = (f'<Relationship Id="r2" Type="{RELS}/{kind}" Target="{target}" TargetMode="{mode}"/>'
            f'<Relationship Id="r3" Type="{RELS}/hyperlink" Target="https://a.example" '
            'TargetMode="External"/><Relationship Id="r4" Type="'
            f'{RELS}/image" Target="media/a.png"/>')
    left = _clean(tmp_path, rels=rels)["word/_rels/document.xml.rels"]
    assert 'Id="r2"' not in left and 'Id="r3"' in left and 'Id="r4"' in left


def test_an_old_style_picture_names_no_file(tmp_path):
    files = _clean(tmp_path, body='<v:imagedata src="/data/people/x/photo.png" id="kept"/>')
    assert "photo" not in files["word/document.xml"] and "kept" in files["word/document.xml"]


SPLIT = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> INCLUDE</w:instrText>'
         '</w:r><w:r><w:instrText>PICTURE "/x"</w:instrText></w:r>'
         '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


@pytest.mark.parametrize("ns", [W, STRICT])
@pytest.mark.parametrize("body", [
    '<w:fldSimple w:instr=" includetext &quot;/x&quot;"/>', '<w:fldSimple w:instr="DDEAUTO a b"/>',
    SPLIT, SPLIT.replace('<w:r><w:fldChar w:fldCharType="end"/></w:r>', ""),
    SPLIT.replace("<w:r><w:instrText> INC", SPLIT.replace("INCLUDE", "PA").replace("PICTURE", "GE")
                  + "<w:r><w:instrText> INC"),
])
def test_a_field_that_loads_a_file_is_refused(tmp_path, body, ns):
    with pytest.raises(safe_docx.UnsafeDocument, match="loads another file"):
        _clean(tmp_path, body=body, ns=ns)


def test_an_ordinary_field_stays(tmp_path):
    body = SPLIT.replace("INCLUDE", "PA").replace('PICTURE "/x"', "GE")
    assert "fldChar" in _clean(tmp_path, body=body)["word/document.xml"]


def test_only_word_parts_come_along(tmp_path):
    files = _clean(tmp_path, extra={
        "content.xml": "<x/>", "mimetype": "application/vnd.oasis.opendocument.text",
        "word/embeddings/other.docx": "PK", "word/media/a.svg": "<svg/>", "word/media/a.png": "PNG",
        "word/header.bin": "<w:hdr/>",
    })
    assert set(files) == {"[Content_Types].xml", "_rels/.rels", "word/document.xml",
                          "word/_rels/document.xml.rels", "word/media/a.png"}


@pytest.mark.parametrize("extra", [
    {"word/media/header.png": "\ufeff <w:hdr/>"}, {"word/styles.xml": "<broken"},
    {"word/styles.xml": '<!DOCTYPE a [<!ENTITY b SYSTEM "file:///x">]><a>&b;</a>'},
])
def test_a_part_that_hides_something_is_refused(tmp_path, extra):
    with pytest.raises(safe_docx.UnsafeDocument):
        _clean(tmp_path, extra=extra)


def test_a_file_that_is_not_word_is_refused(tmp_path):
    (tmp_path / "in.docx").write_bytes(b"<html>")
    with pytest.raises(safe_docx.UnsafeDocument):
        safe_docx.alone(tmp_path / "in.docx", tmp_path / "out.docx")


def test_a_real_template_comes_through_whole(tmp_path, built_template):
    made = safe_docx.alone(built_template, tmp_path / "out.docx")
    texts = [[p.text for p in Document(path).paragraphs] for path in (built_template, made)]
    assert texts[0] == texts[1] and any(texts[0])


def test_only_a_server_converts_a_cleaned_copy(tmp_path, monkeypatch, request):
    given = []

    def engine(docx_path, pdf_path, **_kwargs):
        given.append(docx_path)
        pdf_path.write_bytes(b"%PDF")

    monkeypatch.setitem(convert._BACKENDS, "stub", engine)
    source = _word(tmp_path / "in.docx")
    convert.convert(source, tmp_path / "out.pdf", backend="stub")
    request.getfixturevalue("on_server")
    convert.convert(source, tmp_path / "out.pdf", backend="stub")
    assert given[0] == source and given[1] != source and given[1].name == source.name
