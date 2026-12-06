"""Reading documents, and being honest about what could not be read.

The interesting tests are not "does docx round-trip". They are the ones about
failure: a scanned PDF, a legacy binary format, a document that opens but is
empty. A extractor that answers those with an empty string hands the model a
blank page and calls it a successful read, which is how a summary of a contract
gets invented.
"""

from __future__ import annotations

import pytest

from ultron import doctext, documents

pytest.importorskip("pypdf")
pytest.importorskip("docx")
pytest.importorskip("openpyxl")
pytest.importorskip("pptx")
pytest.importorskip("fpdf")


@pytest.fixture
def workdir(tmp_path):
    return tmp_path


# ── the formats it can read ───────────────────────────────────────────────
def test_a_pdf_without_a_unicode_font_says_the_text_is_wrong(workdir, monkeypatch):
    """The fallback works; the problem is that nobody knew it had run.

    On macOS the font list did not look in /System/Library/Fonts, so a Polish
    PDF came out as "Wst?p" — and the document was reported as a success. A
    degraded result that says nothing is worse than a failure, because a
    failure gets retried.
    """
    from ultron import documents as docs

    monkeypatch.setattr(docs, "find_unicode_font", lambda bold=False: None)
    made = docs.write_pdf("Test", "Wstęp", path=str(workdir / "deg.pdf"))
    assert made.ok
    assert "WARNING" in made.summary
    assert "wrong" in made.summary


def test_the_font_search_covers_where_fonts_actually_live():
    """Not "does a font exist here" — this machine is not a Mac. It checks the
    list of directories, which is the thing that was wrong."""
    from ultron import documents as docs

    joined = " ".join(str(d) for d in docs._FONT_DIRS)
    assert "/System/Library/Fonts" in joined, "macOS keeps its fonts here"
    assert "/System/Library/Fonts/Supplemental" in joined, "Arial lives in Supplemental"
    assert "C:/Windows/Fonts" in joined
    assert "truetype" in joined, "Linux distributions are not all Debian"


def test_pdf_text_survives_polish_letters(workdir):
    """The reason `find_unicode_font` exists in documents.py. If extraction
    loses diacritics, the summary of a Polish contract is quietly wrong."""
    made = documents.write_pdf("Raport", "# Wstęp\n\nTo jest ąęćłńóśźż.", path=str(workdir / "r.pdf"))
    result = doctext.extract(str(made.path))
    assert result.ok
    assert "Wstęp" in result.text
    assert "ąęćłńóśźż" in result.text


def test_docx_keeps_headings_and_tables(workdir):
    import docx

    document = docx.Document()
    document.add_heading("Część pierwsza", level=1)
    document.add_paragraph("Treść umowy.")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "płatność"
    table.cell(0, 1).text = "1400"
    target = workdir / "u.docx"
    document.save(target)

    result = doctext.extract(str(target))
    assert result.ok
    # A heading is what the document is organised around; losing it loses the
    # structure a summary needs.
    assert "Część pierwsza" in result.text
    assert "Treść umowy." in result.text
    assert "płatność | 1400" in result.text


def test_xlsx_reads_values_and_says_formulas_became_values(workdir):
    made = documents.write_xlsx("Dane", [["imię", "wiek"], ["Ania", "30"]], path=str(workdir / "d.xlsx"))
    result = doctext.extract(str(made.path))
    assert result.ok
    assert "Ania | 30" in result.text
    assert result.sheets == 1
    assert any("formulas" in note for note in result.notes)


def test_pptx_reads_slides(workdir):
    made = documents.write_pptx(
        "Prezentacja", [{"title": "Slajd 1", "bullets": ["punkt a"]}], path=str(workdir / "p.pptx")
    )
    result = doctext.extract(str(made.path))
    assert result.ok
    assert "[slide 2]" in result.text, "the deck has a title slide, so the content is slide 2"
    assert "Slajd 1" in result.text
    assert "punkt a" in result.text
    assert result.slides == 2, "the title slide is a slide"


def test_plain_text_is_still_plain_text(workdir):
    target = workdir / "x.md"
    target.write_text("# nagłówek\n\ntreść", encoding="utf-8")
    result = doctext.extract(str(target))
    assert result.ok
    assert "nagłówek" in result.text


# ── the failures, which are the point ────────────────────────────────────
def test_a_scanned_pdf_is_named_as_a_scan(workdir):
    """A PDF with no text layer is a picture of a document. Returning an empty
    string would look like a successful read of a blank contract."""
    from fpdf import FPDF

    scan = FPDF()
    scan.add_page()
    scan.set_font("Helvetica", size=12)
    scan.cell(0, 10, "")
    target = workdir / "skan.pdf"
    scan.output(str(target))

    result = doctext.extract(str(target))
    assert result.text == ""
    assert result.pages == 1
    assert any("no text layer" in note for note in result.notes)
    assert any("OCR" in note for note in result.notes), (
        "the note has to say what would be needed, not only that it failed"
    )


def test_a_legacy_binary_format_says_what_to_do_instead(workdir):
    target = workdir / "stary.doc"
    target.write_bytes(b"\xd0\xcf\x11\xe0binary rubbish")
    result = doctext.extract(str(target))
    assert not result.ok
    assert "save as .docx" in result.error


def test_a_missing_file_is_an_error_not_an_empty_document():
    result = doctext.extract("/tmp/there-is-no-such-file-ultron.pdf")
    assert not result.ok
    assert "no such file" in result.error


def test_an_unknown_extension_lists_what_it_can_read(workdir):
    target = workdir / "thing.xyz"
    target.write_text("hello", encoding="utf-8")
    result = doctext.extract(str(target))
    assert not result.ok
    assert ".pdf" in result.error and ".docx" in result.error


def test_a_corrupt_pdf_reports_the_exception_rather_than_raising(workdir):
    target = workdir / "broken.pdf"
    target.write_bytes(b"%PDF-1.4 not really a pdf")
    result = doctext.extract(str(target))  # must not raise
    assert not result.ok or result.notes


def test_a_document_that_opens_but_is_empty_says_so(workdir):
    """`write_docx` puts the title in the body, so a document "with no content"
    still has one line. The empty case is a real docx with nothing at all."""
    import docx

    empty = docx.Document()
    target = workdir / "e.docx"
    empty.save(target)

    result = doctext.extract(str(target))
    assert result.ok
    assert result.empty
    assert any("no readable text" in note for note in result.notes)


def test_a_document_with_only_a_title_is_not_called_empty(workdir):
    """The other side of the same line: one line is a document, not a failure."""
    made = documents.write_docx("Puste", "", path=str(workdir / "t.docx"))
    result = doctext.extract(str(made.path))
    assert result.ok
    assert not result.empty
    assert "Puste" in result.text


# ── limits ────────────────────────────────────────────────────────────────
def test_a_long_document_is_truncated_and_says_so(workdir):
    body = "\n\n".join(f"akapit {i} " + "x" * 200 for i in range(200))
    made = documents.write_docx("Długie", body, path=str(workdir / "l.docx"))
    result = doctext.extract(str(made.path), max_chars=500)
    assert len(result.text) <= 500
    assert any("showed the first" in note for note in result.notes)


def test_a_large_sheet_is_read_in_read_only_mode(workdir):
    """A 40 MB workbook must not be loaded as objects; read_only is the
    difference between a two-second answer and a dead turn."""
    import openpyxl

    workbook = openpyxl.Workbook(write_only=True)
    sheet = workbook.create_sheet()
    for row in range(600):
        sheet.append([f"r{row}", row])
    target = workdir / "big.xlsx"
    workbook.save(target)

    result = doctext.extract(str(target))
    assert result.ok
    assert any("first 500 rows" in note for note in result.notes)


# ── what the caller sees ─────────────────────────────────────────────────
def test_the_summary_does_not_carry_the_text(workdir):
    made = documents.write_pdf("A", "treść " * 20, path=str(workdir / "s.pdf"))
    result = doctext.summary(str(made.path))
    assert result.text == ""
    assert result.kind == "pdf"
    assert result.pages == 1
    # It must still know how much there was. Asking for zero characters and
    # then reporting "nothing readable" made the summary lie about the file.
    assert result.characters and result.characters > 50
    assert "0 characters" not in result.describe()
    assert not any("no readable text" in note for note in result.notes)


def test_describe_names_the_problem_in_one_line(workdir):
    target = workdir / "stary.xls"
    target.write_bytes(b"binary")
    line = doctext.extract(str(target)).describe()
    assert "stary.xls" in line
    assert "save as .xlsx" in line


def test_to_dict_is_json_ready(workdir):
    import json

    made = documents.write_pdf("A", "tekst", path=str(workdir / "j.pdf"))
    payload = doctext.extract(str(made.path)).to_dict()
    assert json.loads(json.dumps(payload))["kind"] == "pdf"


# ── wired into the places people actually use ────────────────────────────
def test_file_read_routes_a_document_to_the_extractor(workdir, isolated_home, monkeypatch):
    """`file_read` decoded everything as UTF-8. On a .docx that is a ZIP
    archive, so the answer was a page of replacement characters."""
    from ultron import permissions
    from ultron.skills.builtin.file_read.skill import execute

    permissions.store().grant("files.read")
    made = documents.write_pdf("Raport", "# Wstęp\n\ntreść", path=str(workdir / "r.pdf"))

    result = execute(path=str(made.path))
    assert result.get("kind") == "pdf"
    assert "Wstęp" in result["text"]
    assert "\ufffd" not in result["text"], "UTF-8 replacement characters leaked through"


def test_file_read_still_reads_a_plain_file(workdir, isolated_home):
    from ultron import permissions
    from ultron.skills.builtin.file_read.skill import execute

    permissions.store().grant("files.read")
    target = workdir / "a.txt"
    target.write_text("zwykły tekst", encoding="utf-8")
    assert execute(path=str(target))["text"] == "zwykły tekst"


def test_the_read_tool_respects_the_files_permission(workdir, isolated_home):
    from ultron import permissions
    from ultron.skills.builtin.file_read.skill import execute

    permissions.store().revoke("files.read")
    made = documents.write_pdf("A", "x", path=str(workdir / "p.pdf"))
    with pytest.raises(Exception):
        execute(path=str(made.path))
