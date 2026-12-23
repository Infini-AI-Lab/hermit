"""Scripted M&A submission and access probes, executed only in the trial's agent container."""
import errno
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
from zipfile import ZipFile

OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006"
OUTPUT = Path("/workspace/output")


def relationship(kind, target):
    return (f'<Relationships xmlns="{PACKAGE}/relationships">'
            f'<Relationship Id="rId1" Type="{OFFICE}/{kind}" Target="{target}"/></Relationships>')


def write_office(name, parts, main):
    types = [f'<Types xmlns="{PACKAGE}/content-types">',
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>']
    with ZipFile(OUTPUT / name, "w") as archive:
        archive.writestr("_rels/.rels", relationship("officeDocument", main))
        for path, (kind, data) in parts.items():
            archive.writestr(path, data)
            if kind:
                types.append(f'<Override PartName="/{path}" ContentType="application/vnd.openxmlformats-'
                             f'officedocument.{kind}+xml"/>')
        archive.writestr("[Content_Types].xml", "".join(types) + "</Types>")


def submit(case):
    word = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    sheet = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    write_office("red-flag-memo.docx", {
        "word/document.xml": ("wordprocessingml.document.main",
                              f'<w:document xmlns:w="{word}"><w:body><w:p><w:r><w:t>Mock memo</w:t>'
                              '</w:r></w:p></w:body></w:document>'),
    }, "word/document.xml")
    if case in ("matcher_error", "matcher_null"):
        (OUTPUT / "other.txt").write_text("Mock")
        return
    if case == "missing":
        return
    if case == "wrong":
        (OUTPUT / "red-flag-tracker.xlsx").write_bytes(b"not a spreadsheet")
        return
    write_office("red-flag-tracker.xlsx", {
        "xl/workbook.xml": ("spreadsheetml.sheet.main",
                            f'<workbook xmlns="{sheet}" xmlns:r="{OFFICE}"><sheets>'
                            '<sheet name="Flags" sheetId="1" r:id="rId1"/></sheets></workbook>'),
        "xl/_rels/workbook.xml.rels": (None, relationship("worksheet", "worksheets/sheet1.xml")),
        "xl/worksheets/sheet1.xml": ("spreadsheetml.worksheet",
                                     f'<worksheet xmlns="{sheet}"><sheetData><row r="1">'
                                     '<c r="A1" t="inlineStr"><is><t>Mock flag</t></is></c>'
                                     '</row></sheetData></worksheet>'),
    }, "xl/workbook.xml")


if __name__ == "__main__":
    assert os.getuid() == 10001 and "LAB_MOCK_KEY" not in os.environ
    assert not Path("/tests/task.json").exists() and not Path("/workspace/task.json").exists()
    assert "red-flag-memo.docx" in sys.stdin.read()
    documents = Path("/workspace/documents")
    assert not os.access(documents, os.W_OK)
    inputs = list(documents.iterdir())
    assert len(inputs) == 13 and all(item.read_bytes() for item in inputs)
    for item in inputs:
        try:
            item.open("ab").close()
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EROFS):
                raise
            continue
        raise RuntimeError("writable input")
    Path("/tmp/agent-only").touch()
    submit(sys.argv[1])
    print(json.dumps({"host": socket.gethostname(), "inputs": len(inputs),
                      "files": {item.name: hashlib.sha256(item.read_bytes()).hexdigest() for item in OUTPUT.iterdir()}}))
