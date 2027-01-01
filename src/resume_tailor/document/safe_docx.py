"""A Word file that can only show what is inside it, for LibreOffice on a server.

A .docx may point at other files: a linked picture, a field that includes another document,
an embedded web page. LibreOffice follows those with the app's own rights, so on a server
one person's file could pull another's into its PDF. `alone` copies just the Word parts
and drops every such pointer first. Ordinary links to click stay.

A desktop never needs this: there the file and the computer belong to the same person.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

from lxml import etree

#: The folders of a Word file. Anything else (say an OpenDocument ``content.xml``) could
#: make LibreOffice read the file as another format.
_PARTS = ("[Content_Types].xml", "_rels/", "word/", "docProps/", "customXml/")
_XML = (".xml", ".rels", ".vml")
#: The only other files kept. An .svg can name further files, and Word always saves a
#: .png of it too; an embedded document is one this module has not looked into.
_PICTURES_AND_FONTS = (
    ".png", ".jpg", ".jpeg", ".jpe", ".jfif", ".gif", ".bmp", ".tif", ".tiff", ".emf", ".wmf",
    ".emz", ".wmz", ".ico", ".odttf", ".ttf", ".otf",
)
#: Parts LibreOffice would read as a document of its own.
_WHOLE_DOCUMENTS = ("afchunk", "subdocument", "attachedtemplate", "package", "oleobject")
#: What a part may not be declared as: LibreOffice could then open the file in another
#: program, whose formulas load files too.
_OTHER_PROGRAMS = ("spreadsheetml", "presentationml", "opendocument", "ms-excel", "ms-powerpoint")
#: Fields that put another file, or a program's data, on the page.
_LOADING_FIELDS = frozenset({
    "INCLUDE", "INCLUDETEXT", "INCLUDEPICTURE", "IMPORT", "LINK", "DDE", "DDEAUTO",
    "DATABASE", "RD", "EMBED",
})
_LINK_ATTRIBUTES = frozenset({"src", "href", "althref"})
#: Byte-order marks, the second byte of UTF-16 and spaces.
_BEFORE_XML = b"\xef\xbb\xbf\xff\xfe\x00 \t\r\n"
_MAX_BYTES = 200 * 1024 * 1024


class UnsafeDocument(RuntimeError):
    """The file cannot be shown here; the message is for the person who uploaded it."""


_LINKED = UnsafeDocument(
    "This Word file loads another file. Remove the linked content in Word, then try again."
)
_NOT_WORD = UnsafeDocument("This is not a readable Word (.docx) file.")


def alone(source: Path, target: Path) -> Path:
    """Write ``source`` to ``target`` without anything that points outside it.

    Raises:
        UnsafeDocument: It is no Word file, or a field in it loads another one.
    """
    try:
        with zipfile.ZipFile(source) as old, zipfile.ZipFile(
            target, "w", compression=zipfile.ZIP_DEFLATED
        ) as new:
            entries = [
                entry for entry in old.infolist()
                if entry.filename.startswith(_PARTS)
                and entry.filename.lower().endswith(_XML + _PICTURES_AND_FONTS)
            ]
            if sum(entry.file_size for entry in entries) > _MAX_BYTES:
                raise UnsafeDocument("This Word file is too large.")
            if not {"[Content_Types].xml", "word/document.xml"} <= {e.filename for e in entries}:
                raise _NOT_WORD
            for entry in entries:
                name = entry.filename.lower()
                raw = old.read(entry)
                if name.endswith(_XML):
                    raw = _clean(raw, relationships=name.endswith(".rels"))
                elif raw.lstrip(_BEFORE_XML)[:1] == b"<":
                    raise _NOT_WORD  # a part pretending to be a picture
                new.writestr(entry.filename, raw)
    except (zipfile.BadZipFile, etree.XMLSyntaxError, NotImplementedError, EOFError) as exc:
        raise _NOT_WORD from exc
    return target


def _clean(raw: bytes, *, relationships: bool) -> bytes:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    root = etree.fromstring(raw, parser)
    if root.getroottree().docinfo.doctype:
        raise _NOT_WORD  # Word never writes one
    changed = _drop_relationships(root) if relationships else _drop_links(root)
    if not relationships:
        _check_fields(root)
    if not changed:
        return raw
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _drop_relationships(root: etree._Element) -> bool:
    gone = [
        item for item in root.iter("{*}Relationship")
        if (kind := (item.get("Type") or "").rsplit("/", 1)[-1].lower()) != "hyperlink"
        and (
            kind in _WHOLE_DOCUMENTS
            or (item.get("TargetMode") or "").strip().lower() == "external"
            or ":" in (item.get("Target") or "")
            or "%3a" in (item.get("Target") or "").lower()
        )
    ]
    for item in gone:
        item.getparent().remove(item)
    return bool(gone)


def _drop_links(root: etree._Element) -> bool:
    """Old-style pictures (VML) can name a file directly, without a relationship. So can a
    mail merge, and the list of parts can call the file something other than Word's."""
    changed = False
    for item in root.iter(etree.Element):
        for name in list(item.attrib):
            if etree.QName(name).localname.lower() in _LINK_ATTRIBUTES:
                del item.attrib[name]
                changed = True
    gone = [
        item for item in root.iter("{*}mailMerge", "{*}Default", "{*}Override")
        if etree.QName(item).localname == "mailMerge"
        or any(kind in (item.get("ContentType") or "").lower() for kind in _OTHER_PROGRAMS)
    ]
    for item in gone:
        item.getparent().remove(item)
    return changed or bool(gone)


def _check_fields(root: etree._Element) -> None:
    """Refuse a field that loads a file. Word may split a field's text over several runs,
    so each field's text is put together before its name is read."""
    open_fields: list[list[str]] = []
    # Any namespace: Word's "strict" format has the same names in another one.
    for item in root.iter("{*}fldSimple", "{*}fldChar", "{*}instrText"):
        kind = etree.QName(item).localname
        if kind == "fldSimple":
            _check_field(_attribute(item, "instr"))
        elif kind == "instrText":
            if open_fields:
                open_fields[-1].append(item.text or "")
        elif _attribute(item, "fldCharType") == "begin":
            open_fields.append([])
        elif open_fields and _attribute(item, "fldCharType") in {"separate", "end"}:
            _check_field("".join(open_fields[-1]))
            if _attribute(item, "fldCharType") == "end":
                open_fields.pop()
    for parts in open_fields:  # never closed: read it anyway
        _check_field("".join(parts))


def _attribute(item: etree._Element, name: str) -> str:
    found = (value for key, value in item.attrib.items() if etree.QName(key).localname == name)
    return next(found, "")


def _check_field(text: str) -> None:
    words = text.split(maxsplit=1)
    if words and words[0].strip('"\\').upper() in _LOADING_FIELDS:
        raise _LINKED
