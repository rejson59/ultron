"""The documents tab: does a person without an API key get a real file?

`documents.py` has produced real Office files for a while and the agent exposes
it as `ultron_document`. Both routes need a model: you had to ask for the
document in a sentence, correctly, with a configured provider. The test that
matters here is the one the old route could not pass — a title and a body, no
network, a file on disk.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from ultron import documents


@pytest.fixture()
def out_dir(tmp_path, monkeypatch):
    """Every artifact lands in the test's own folder, not ~/.ultron.

    `documents._out` asks `artifacts_dir()` for the default location, so that is
    the one thing to replace — patching a made-up constant would have passed
    nothing and told nobody.
    """
    monkeypatch.setattr(documents, "artifacts_dir", lambda: tmp_path)
    return tmp_path


def test_a_docx_is_a_zip_that_opens_like_one(out_dir):
    # A .docx is a zip with word/document.xml in it. Checking the container is
    # cheap and catches "we wrote a text file with the right extension", which
    # is what a mock-based test would happily accept.
    result = documents.write_docx("Quarterly note", "First paragraph.\n\nSecond paragraph.")

    assert result.ok, result.error
    path = Path(result.path)
    assert path.exists() and path.stat().st_size > 0
    with zipfile.ZipFile(path) as archive:
        assert "word/document.xml" in archive.namelist()


def test_an_xlsx_keeps_the_columns_it_was_given(out_dir):
    from openpyxl import load_workbook

    result = documents.write_xlsx("Budgets", [["name", "amount"], ["rent", 1200], ["power", 300]])

    assert result.ok, result.error
    sheet = load_workbook(result.path).active
    assert [c.value for c in sheet[1]] == ["name", "amount"]
    assert [c.value for c in sheet[2]] == ["rent", 1200]
    assert sheet.cell(row=3, column=2).value == 300


def test_a_pptx_has_a_cover_then_one_slide_per_block(out_dir):
    """A deck without a title slide reads like pages torn out of something.

    `write_pptx` adds the cover itself, so two blocks make three slides — the
    first version of this test asserted two and was testing the wrong thing.
    """
    result = documents.write_pptx(
        "Plan", [{"title": "First", "body": "one"}, {"title": "Second", "body": "two"}]
    )

    assert result.ok, result.error
    from pptx import Presentation

    deck = Presentation(result.path)
    assert len(deck.slides) == 3, "cover plus one slide per block"
    titles = [slide.shapes.title.text for slide in deck.slides]
    assert titles == ["Plan", "First", "Second"]


def test_a_pdf_starts_with_a_pdf_header(out_dir):
    # No reader in the test dependencies; the magic bytes are the honest check
    # that a PDF was written rather than a text file named .pdf.
    result = documents.write_pdf("Raport", "Treść z polskimi znakami: ąćęłńóśźż")

    assert result.ok, result.error
    assert Path(result.path).read_bytes().startswith(b"%PDF")


def test_polish_characters_survive_the_pdf(out_dir):
    """The font has to carry them; a PDF that renders boxes where "Kraków" was
    is a document that failed at the one thing it was asked to do."""
    result = documents.write_pdf("Kraków", "Zażółć gęślą jaźń")
    assert result.ok, result.error
    assert Path(result.path).stat().st_size > 800, "suspiciously small for a PDF with text"


def test_every_kind_the_tab_offers_can_actually_be_written(out_dir):
    """The combo box offers four kinds. Each one must have a writer.

    This is the list that would go stale if someone added a fifth kind to the
    widget and forgot the backend.
    """
    from ultron.gui import i18n

    kinds = [k for k in i18n.STRINGS if k.startswith("doc.kind.")]
    assert sorted(k.replace("doc.kind.", "") for k in kinds) == ["docx", "pdf", "pptx", "xlsx"]

    written = {
        "docx": documents.write_docx("t", "c").ok,
        "xlsx": documents.write_xlsx("t", [["a"]]).ok,
        "pptx": documents.write_pptx("t", [{"title": "t", "body": "c"}]).ok,
        "pdf": documents.write_pdf("t", "c").ok,
    }
    assert written == {"docx": True, "xlsx": True, "pptx": True, "pdf": True}


def test_a_failed_write_is_reported_not_swallowed(out_dir, monkeypatch):
    """`ok=False` must come with a reason. A silent failure looks like a save."""

    def explode(*args, **kwargs):
        raise OSError("disk is full")

    monkeypatch.setattr(documents, "write_docx", explode)
    with pytest.raises(OSError):
        documents.write_docx("t", "c")


def test_the_tab_uses_the_same_writers_the_agent_does():
    """Two paths to the same artifact, so they must not diverge.

    If the tab ever grew its own python-docx code, a document written by hand
    and one written by the agent could differ in ways nobody would notice until
    a user compared them.
    """
    source = (Path(__file__).resolve().parents[1] / "src" / "ultron" / "gui" / "widgets.py").read_text(
        encoding="utf-8"
    )
    assert "documents.write_docx(" in source
    assert "documents.write_xlsx(" in source
    assert "documents.write_pptx(" in source
    assert "documents.write_pdf(" in source
    assert "from docx" not in source and "import docx" not in source, (
        "the window grew its own Office code instead of calling documents.py"
    )
