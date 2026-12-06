"""Reading a document, which is not the same as reading a file.

The agent could already *write* .docx, .xlsx, .pptx and .pdf. It could not
read one. ``file_read`` decodes bytes as UTF-8 with ``errors="replace"``, which
is correct for a text file and produces a page of replacement characters for a
document — a ZIP archive in the .docx case, a compressed stream in the .pdf
case. So "read this contract and summarise it" failed in the least useful way
possible: it looked like it might have worked.

Brahma has ``docx_tools`` (531 lines), ``pdf_tools`` (848) and
``ppt_template_workflow`` (1078) doing extraction. This covers the same ground
with one deliberate difference: every answer says what it could **not** read.

That matters more than the extraction. A PDF is not text — it is a set of
drawing instructions, and text extraction is a reconstruction that fails
silently on scanned pages (no text at all), on columns (the reading order is
wrong but fluent), and on tables (the cells arrive as a list of words). A tool
that returns "here is the text" for a scan of a contract, having extracted
nothing, is worse than one that says "there is no text layer in this file; it
is a scan, and reading it needs OCR, which this does not do."
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

#: Longer than this and the caller gets a slice plus a count, not a wall of text.
MAX_CHARS = 60_000

#: A document with fewer characters than this per page is almost certainly a
#: scan. The first version used 20 and called a genuine one-line PDF a scan:
#: "Wstęp\ntreść" is ten characters on one page and it is real text. A scan
#: yields a handful of stray characters per page — a page number, a footer —
#: so the threshold is low enough to keep short real documents and high enough
#: to catch a picture of a page.
SCAN_THRESHOLD_CHARS_PER_PAGE = 5


@dataclass
class Extract:
    """What was read, how, and what could not be."""

    path: str = ""
    kind: str = ""
    text: str = ""
    pages: Optional[int] = None
    sheets: Optional[int] = None
    slides: Optional[int] = None
    #: Kept for `summary`, which reports the size but hands back no text.
    characters: Optional[int] = None
    notes: List[str] = field(default_factory=list)
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error

    @property
    def empty(self) -> bool:
        return self.ok and not self.text.strip()

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "path": self.path,
            "kind": self.kind,
            "characters": len(self.text),
            "text": self.text,
            "notes": self.notes,
        }
        if self.pages is not None:
            payload["pages"] = self.pages
        if self.sheets is not None:
            payload["sheets"] = self.sheets
        if self.slides is not None:
            payload["slides"] = self.slides
        if self.characters is not None:
            payload["characters"] = self.characters
        if self.error:
            payload["error"] = self.error
        return payload

    def describe(self) -> str:
        if self.error:
            return f"{self.path}: {self.error}"
        count = self.characters if self.characters is not None else len(self.text)
        head = f"{self.path}: {count} characters"
        if self.pages is not None:
            head += f" from {self.pages} page(s)"
        if self.sheets is not None:
            head += f" from {self.sheets} sheet(s)"
        if self.slides is not None:
            head += f" from {self.slides} slide(s)"
        if self.notes:
            head += " — " + "; ".join(self.notes)
        return head


#: Extensions this module knows how to open, mapped to the reader's name.
READABLE = {
    ".pdf": "pdf", ".docx": "docx", ".xlsx": "xlsx", ".pptx": "pptx",
    ".csv": "csv", ".md": "text", ".txt": "text", ".log": "text", ".json": "text",
}

#: Things people expect to work and which this refuses rather than mangles.
REFUSED = {
    ".doc": "the old binary .doc format is not a ZIP; open it in Word and save as .docx",
    ".xls": "the old binary .xls format is not a ZIP; save as .xlsx",
    ".ppt": "the old binary .ppt format is not a ZIP; save as .pptx",
    ".rtf": "RTF is a markup format with its own escaping; this does not parse it",
}


def _truncate(text: str, notes: List[str]) -> str:
    if len(text) <= MAX_CHARS:
        return text
    notes.append(
        f"showed the first {MAX_CHARS} of {len(text)} characters; "
        "ask for a range if you need more"
    )
    return text[:MAX_CHARS]


# ── the readers ───────────────────────────────────────────────────────────
def _read_pdf(target: Path, out: Extract) -> None:
    try:
        from pypdf import PdfReader
    except ImportError:
        out.error = (
            "reading PDFs needs pypdf, which is not installed: "
            "pip install 'ultron[office]' (or pip install pypdf)"
        )
        return

    reader = PdfReader(str(target))
    out.pages = len(reader.pages)
    chunks: List[str] = []
    unreadable = 0
    for index, page in enumerate(reader.pages):
        try:
            chunks.append(page.extract_text() or "")
        except Exception:
            # One broken page must not lose the other two hundred.
            unreadable += 1
            chunks.append("")

    out.text = "\n\n".join(chunk.strip() for chunk in chunks if chunk.strip())
    if unreadable:
        out.notes.append(f"{unreadable} page(s) could not be decoded")

    # The honest part. A PDF with no text layer is a picture of a document.
    if out.pages and len(out.text) < out.pages * SCAN_THRESHOLD_CHARS_PER_PAGE:
        out.text = ""
        out.notes.append(
            f"no text layer: {out.pages} page(s) but almost no extractable text, "
            "so this is a scan. Reading it needs OCR, which Ultron does not do; "
            "the pages are images of text, not text"
        )
        return

    # Columns come out interleaved. Detecting them reliably is not possible
    # from the text alone, so the caveat is stated instead of guessed at.
    if out.pages and out.pages > 2:
        out.notes.append(
            "text was reconstructed from PDF drawing instructions; in a "
            "multi-column page the reading order may be wrong even where the "
            "words are right"
        )


def _read_docx(target: Path, out: Extract) -> None:
    try:
        import docx  # python-docx
    except ImportError:
        out.error = "reading .docx needs python-docx: pip install 'ultron[office]'"
        return

    document = docx.Document(str(target))
    lines: List[str] = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        style = (paragraph.style.name if paragraph.style is not None else "") or ""
        if style.lower().startswith("heading"):
            # Keep the structure: a summary that cannot see headings misses
            # what the document is organised around.
            lines.append(f"{'#' * 2} {text}")
        else:
            lines.append(text)

    tables = len(document.tables)
    for number, table in enumerate(document.tables, start=1):
        lines.append(f"\n[table {number}]")
        for row in table.rows:
            cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
            lines.append(" | ".join(cells))
    if tables:
        out.notes.append(
            f"{tables} table(s) flattened to rows with ' | ' between cells; "
            "merged cells repeat their text"
        )

    out.text = "\n".join(lines)


def _read_xlsx(target: Path, out: Extract) -> None:
    try:
        import openpyxl
    except ImportError:
        out.error = "reading .xlsx needs openpyxl: pip install 'ultron[office]'"
        return

    # read_only keeps a 40 MB sheet from being loaded into memory as objects.
    workbook = openpyxl.load_workbook(str(target), data_only=True, read_only=True)
    out.sheets = len(workbook.sheetnames)
    chunks: List[str] = []
    truncated_sheets: List[str] = []
    for name in workbook.sheetnames:
        sheet = workbook[name]
        rows: List[str] = []
        for index, row in enumerate(sheet.iter_rows(values_only=True)):
            if index >= 500:
                truncated_sheets.append(name)
                break
            cells = ["" if value is None else str(value) for value in row]
            while cells and not cells[-1]:
                cells.pop()
            if cells:
                rows.append(" | ".join(cells))
        if rows:
            chunks.append(f"[sheet: {name}]\n" + "\n".join(rows))
    workbook.close()
    out.text = "\n\n".join(chunks)
    if truncated_sheets:
        out.notes.append(
            f"showed the first 500 rows of: {', '.join(truncated_sheets)}"
        )
    out.notes.append(
        "formulas are shown as their last computed values, not as formulas"
    )


def _read_pptx(target: Path, out: Extract) -> None:
    try:
        from pptx import Presentation
    except ImportError:
        out.error = "reading .pptx needs python-pptx: pip install 'ultron[office]'"
        return

    deck = Presentation(str(target))
    out.slides = len(deck.slides)
    chunks: List[str] = []
    for number, slide in enumerate(deck.slides, start=1):
        lines = [f"[slide {number}]"]
        for shape in slide.shapes:
            if not getattr(shape, "has_text_frame", False):
                continue
            for paragraph in shape.text_frame.paragraphs:
                text = "".join(run.text for run in paragraph.runs).strip()
                if text:
                    lines.append(text)
        if len(lines) > 1:
            chunks.append("\n".join(lines))
    out.text = "\n\n".join(chunks)
    out.notes.append(
        "speaker notes are not included, and a chart or image carries no text"
    )


def _read_text(target: Path, out: Extract) -> None:
    out.text = target.read_text(encoding="utf-8", errors="replace")


_READERS = {
    "pdf": _read_pdf, "docx": _read_docx, "xlsx": _read_xlsx,
    "pptx": _read_pptx, "text": _read_text,
}


def extract(path: str, max_chars: int = MAX_CHARS) -> Extract:
    """Read a document into text, saying what could not be read.

    Never raises: the caller is usually a model asking a question, and a
    traceback in place of an answer teaches it nothing.
    """
    global MAX_CHARS
    target = Path(path).expanduser()
    if not target.is_file():
        return Extract(path=str(target), error="no such file")

    suffix = target.suffix.lower()
    out = Extract(path=str(target))

    if suffix in REFUSED:
        out.kind = suffix.lstrip(".")
        out.error = REFUSED[suffix]
        return out

    kind = READABLE.get(suffix)
    if kind is None:
        out.kind = suffix.lstrip(".") or "unknown"
        out.error = (
            f"cannot read {suffix or 'a file with no extension'} as a document; "
            f"known: {', '.join(sorted(READABLE))}"
        )
        return out

    out.kind = kind
    try:
        _READERS[kind](target, out)
    except Exception as exc:  # noqa: BLE001 - the answer is the point
        out.error = f"{type(exc).__name__}: {exc}"
        return out

    previous = MAX_CHARS
    MAX_CHARS = max_chars
    try:
        out.text = _truncate(out.text, out.notes)
    finally:
        MAX_CHARS = previous

    if not out.text.strip() and not out.error:
        out.notes.append("the file opened but contained no readable text")
    return out


def summary(path: str) -> Extract:
    """Metadata only: does this look worth reading, and how big is it.

    The first version asked for zero characters and then reported "the file
    opened but contained no readable text" — because it had thrown the text
    away and checked the empty result. A summary must not lie about the thing
    it is summarising.
    """
    out = extract(path)
    out.characters = len(out.text)
    out.text = ""
    out.notes = [
        note for note in out.notes
        if "showed the first" not in note and "no readable text" not in note
    ]
    return out
