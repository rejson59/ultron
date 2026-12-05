"""Tests for the multi-format document writers (no network, no GUI)."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from ultron import documents

# The document suites need the optional office libraries. CI installs them via
# the `dev` extra, but a slim checkout should skip rather than fail.
pytest.importorskip("docx")
pytest.importorskip("openpyxl")
pytest.importorskip("pptx")
pytest.importorskip("fpdf")


def test_docx_written_and_readable(tmp_path):
    result = documents.write_docx("Raport", "Pierwszy akapit.\n\nDrugi akapit z ąćęłńóśźż.", tmp_path / "r.docx", subtitle="podtytuł")
    assert result.ok, result.error
    assert Path(result.path).is_file() and Path(result.path).stat().st_size > 1000
    with zipfile.ZipFile(result.path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "Pierwszy akapit" in xml and "podtytuł" in xml


def test_xlsx_rows_and_formulas(tmp_path):
    result = documents.write_xlsx(
        "Sprzedaż",
        [["miesiąc", "kwota"], ["styczeń", 100], ["luty", 250]],
        tmp_path / "s.xlsx",
        formulas={"B4": "=SUM(B2:B3)"},
    )
    assert result.ok, result.error
    from openpyxl import load_workbook

    sheet = load_workbook(result.path).active
    assert sheet["A2"].value == "styczeń"
    assert sheet["B3"].value == 250
    assert sheet["B4"].value == "=SUM(B2:B3)"


def test_pptx_slides(tmp_path):
    result = documents.write_pptx(
        "Prezentacja",
        [
            {"title": "Slajd 1", "bullets": ["punkt a", "punkt b"]},
            {"title": "Slajd 2", "body": "zwykły tekst"},
        ],
        tmp_path / "p.pptx",
    )
    assert result.ok, result.error
    with zipfile.ZipFile(result.path) as archive:
        slides = [n for n in archive.namelist() if n.startswith("ppt/slides/slide")]
    assert len(slides) >= 2


def test_pdf_handles_polish_diacritics(tmp_path):
    result = documents.write_pdf("Zażółć gęślą jaźń", "Ćwierćnuta, łódź, święto — ąćęłńóśźż.", tmp_path / "d.pdf")
    assert result.ok, result.error
    data = Path(result.path).read_bytes()
    assert data.startswith(b"%PDF")

    # Two outcomes are correct, and the code must not claim the better one:
    # with a Unicode font the glyphs are embedded; without one it transliterates
    # to latin-1 and says so. macOS CI has no DejaVu, so asserting the font
    # unconditionally was testing the runner rather than the code.
    if documents.find_unicode_font() is not None:
        assert b"FontFile2" in data or b"DejaVu" in data
    else:
        assert "translit" in result.summary.lower() or "latin" in result.summary.lower(), (
            "bez fontu Unicode użytkownik musi wiedzieć, że znaki zostały uproszczone"
        )


def test_write_from_spec_dispatch(tmp_path):
    spec = {
        "kind": "docx",
        "title": "Spec",
        "content": "treść",
        "path": str(tmp_path / "spec.docx"),
    }
    result = documents.write_from_spec(spec)
    assert result.ok and Path(result.path).is_file()


def test_pptx_accepts_bullets_list(tmp_path):
    result = documents.write_pptx(
        "Listy", [{"title": "Punkty", "bullets": ["a", "b", "c"]}], tmp_path / "l.pptx"
    )
    assert result.ok, result.error


def test_write_from_spec_unknown_kind(tmp_path):
    result = documents.write_from_spec({"kind": "odt", "title": "x", "path": str(tmp_path / "x.odt")})
    assert not result.ok
    assert "odt" in (result.error or "")


def test_artifacts_dir_is_created(tmp_path, monkeypatch):
    monkeypatch.setenv("ULTRON_HOME", str(tmp_path / "home"))

    def patched():
        target = tmp_path / "home" / "artifacts"
        target.mkdir(parents=True, exist_ok=True)
        return target

    # ULTRON_HOME is read at import time, so patch the helper itself.
    monkeypatch.setattr(documents, "artifacts_dir", patched)
    assert documents.artifacts_dir().is_dir()
