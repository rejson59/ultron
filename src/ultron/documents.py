"""Documents: create real .docx / .xlsx / .pptx / .pdf files.

Brahma's "office architect" is one of its most useful features; here it is a
small, typed module that the Forge routes to explicitly instead of letting a
generated skill reinvent file writing badly. Every function returns a
``DocumentResult`` with the path and a short summary, so the agent can report
exactly what was produced.

Dependencies (python-docx, openpyxl, python-pptx, fpdf2) are optional; the
module reports what is missing instead of failing with an ImportError trace.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .paths import artifacts_dir


@dataclass
class DocumentResult:
    ok: bool
    path: Optional[Path]
    summary: str
    error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "path": str(self.path) if self.path else None,
            "summary": self.summary,
            "error": self.error,
        }


def _out(path: Optional[str], default_name: str) -> Path:
    if path:
        target = Path(path).expanduser()
    else:
        target = artifacts_dir() / default_name
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


# ── Word ────────────────────────────────────────────────────────────────
def write_docx(
    title: str,
    content: str,
    path: Optional[str] = None,
    subtitle: str = "",
) -> DocumentResult:
    try:
        from docx import Document
    except ImportError:
        return DocumentResult(False, None, "", "python-docx is not installed (pip install 'ultron[office]')")

    target = _out(path, f"{_slug(title)}.docx")
    doc = Document()
    doc.add_heading(title, level=0)
    if subtitle:
        paragraph = doc.add_paragraph(subtitle)
        paragraph.style = doc.styles["Subtitle"]

    blocks = _split_blocks(content)
    for kind, text in blocks:
        if kind == "h1":
            doc.add_heading(text, level=1)
        elif kind == "h2":
            doc.add_heading(text, level=2)
        elif kind == "bullet":
            doc.add_paragraph(text, style="List Bullet")
        else:
            doc.add_paragraph(text)

    core = doc.core_properties
    core.author = "Ultron"
    core.title = title
    doc.save(str(target))
    return DocumentResult(True, target, f"Word document with {len(blocks)} block(s), {len(content)} chars")


# ── Excel ───────────────────────────────────────────────────────────────
def write_xlsx(
    title: str,
    rows: Sequence[Sequence[Any]],
    path: Optional[str] = None,
    sheet_name: str = "Sheet1",
    formulas: Optional[Dict[str, str]] = None,
) -> DocumentResult:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        return DocumentResult(False, None, "", "openpyxl is not installed (pip install 'ultron[office]')")

    if not rows:
        return DocumentResult(False, None, "", "no rows to write")

    target = _out(path, f"{_slug(title)}.xlsx")
    wb = Workbook()
    ws = wb.active
    ws.title = (sheet_name or "Sheet1")[:31]

    header_fill = PatternFill("solid", fgColor="0E7490")
    header_font = Font(bold=True, color="FFFFFF")

    for r_index, row in enumerate(rows, start=1):
        for c_index, value in enumerate(row, start=1):
            cell = ws.cell(row=r_index, column=c_index, value=value)
            if r_index == 1:
                cell.fill = header_fill
                cell.font = header_font
    for c_index in range(1, max(len(r) for r in rows) + 1):
        ws.column_dimensions[get_column_letter(c_index)].width = 18
    if formulas:
        for ref, formula in formulas.items():
            ws[ref] = formula
    wb.save(str(target))
    return DocumentResult(True, target, f"Workbook: {len(rows)} rows × {max(len(r) for r in rows)} columns")


# ── PowerPoint ──────────────────────────────────────────────────────────
def write_pptx(title: str, slides: List[Dict[str, str]], path: Optional[str] = None) -> DocumentResult:
    try:
        from pptx import Presentation
        from pptx.util import Pt
    except ImportError:
        return DocumentResult(False, None, "", "python-pptx is not installed (pip install 'ultron[office]')")

    target = _out(path, f"{_slug(title)}.pptx")
    prs = Presentation()
    cover = prs.slides.add_slide(prs.slide_layouts[0])
    cover.shapes.title.text = title
    if len(cover.placeholders) > 1:
        cover.placeholders[1].text = "Prepared by Ultron"

    for slide_spec in slides:
        if isinstance(slide_spec, str):
            slide_spec = {"title": "", "body": slide_spec}
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = slide_spec.get("title", "")
        body = slide.placeholders[1].text_frame
        body.clear()
        # Model output arrives either as a list of strings or as one
        # newline-joined blob; accepting only the latter was a real bug.
        raw = slide_spec.get("bullets") or slide_spec.get("body") or ""
        if isinstance(raw, str):
            bullets = [line.strip() for line in raw.split("\n") if line.strip()]
        else:
            bullets = [str(item).strip() for item in raw if str(item).strip()]
        for index, bullet in enumerate(bullets):
            paragraph = body.paragraphs[0] if index == 0 else body.add_paragraph()
            paragraph.text = bullet
            paragraph.font.size = Pt(18)
    prs.save(str(target))
    return DocumentResult(True, target, f"Presentation: {len(prs.slides)} slides")


# ── PDF ─────────────────────────────────────────────────────────────────
_FONT_CANDIDATES = {
    "regular": ("DejaVuSans.ttf", "LiberationSans-Regular.ttf", "Arial.ttf", "arial.ttf",
                "Arial Unicode.ttf", "Arial Unicode MS.ttf"),
    "bold": ("DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "Arial Bold.ttf", "arialbd.ttf",
             "Arial Unicode.ttf"),
}
#: Where a font with Polish coverage actually lives on each platform.
#: `/Library/Fonts` alone was not enough on macOS: the system UI fonts are in
#: `/System/Library/Fonts`, and the first version of this list did not look
#: there. The result was a Polish PDF rendered as "Wst?p" on every Mac — the
#: fallback worked exactly as designed, and the design was invisible until CI
#: ran on macOS and a diacritic came back as a question mark.
_FONT_DIRS = (
    "/usr/share/fonts/truetype/dejavu",
    "/usr/share/fonts/truetype/liberation",
    "/usr/share/fonts/TTF",
    "/usr/share/fonts/truetype",
    "/System/Library/Fonts",
    "/System/Library/Fonts/Supplemental",
    "/Library/Fonts",
    str(Path.home() / "Library" / "Fonts"),
    "C:/Windows/Fonts",
    "C:/Users/Public/Documents/Fonts",
)


def find_unicode_font(bold: bool = False) -> Optional[Path]:
    """Locate a TTF with Polish/Cyrillic coverage for the PDF renderer."""
    names = _FONT_CANDIDATES["bold" if bold else "regular"]
    for directory in _FONT_DIRS:
        base = Path(directory)
        if not base.is_dir():
            continue
        for name in names:
            candidate = base / name
            if candidate.is_file():
                return candidate
    return None


def write_pdf(title: str, content: str, path: Optional[str] = None, subtitle: str = "") -> DocumentResult:
    """Write a PDF that keeps Polish characters.

    fpdf's built-in fonts are latin-1 only, so "ł", "ą", "ę" raise rather than
    render. We therefore embed a Unicode TTF when one exists; if none is found
    we fall back to latin-1 transliteration and say so in the summary.
    """
    try:
        from fpdf import FPDF
    except ImportError:
        return DocumentResult(False, None, "", "fpdf2 is not installed (pip install 'ultron[office]')")

    target = _out(path, f"{_slug(title)}.pdf")
    regular = find_unicode_font(False)
    bold = find_unicode_font(True) or regular
    unicode_ok = regular is not None

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_page()
    pdf.set_left_margin(18)
    pdf.set_right_margin(18)

    if unicode_ok:
        pdf.add_font("Body", "", str(regular))
        pdf.add_font("Body", "B", str(bold))
        family = "Body"
        clean = lambda text: text or ""  # noqa: E731 - full Unicode is fine now
    else:
        family = "Helvetica"
        clean = _latin

    def set_font(style: str, size: int) -> None:
        if style == "I" and not unicode_ok:
            pdf.set_font(family, "I", size)
        elif style == "I":
            pdf.set_font(family, "", size)  # italic variant often missing; keep regular
        else:
            pdf.set_font(family, style or "", size)

    set_font("B", 22)
    pdf.multi_cell(0, 12, clean(title), new_x="LMARGIN", new_y="NEXT")
    if subtitle:
        set_font("I", 12)
        pdf.multi_cell(0, 8, clean(subtitle), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    for kind, text in _split_blocks(content):
        if kind == "h1":
            set_font("B", 16)
            pdf.ln(3)
            pdf.multi_cell(0, 9, clean(text), new_x="LMARGIN", new_y="NEXT")
        elif kind == "h2":
            set_font("B", 13)
            pdf.ln(2)
            pdf.multi_cell(0, 8, clean(text), new_x="LMARGIN", new_y="NEXT")
        elif kind == "bullet":
            set_font("", 11)
            pdf.multi_cell(0, 6, clean(("• " if unicode_ok else "- ") + text), new_x="LMARGIN", new_y="NEXT")
        else:
            set_font("", 11)
            pdf.multi_cell(0, 6, clean(text), new_x="LMARGIN", new_y="NEXT")
            pdf.ln(1)
    pdf.output(str(target))
    note = "" if unicode_ok else (
        " — WARNING: no Unicode font was found on this machine, so Polish "
        "characters were replaced and the text is wrong. Install a font "
        "(fonts-dejavu on Linux) and write the file again"
    )
    return DocumentResult(True, target, f"PDF: {pdf.pages_count} page(s){note}")


# ── helpers ─────────────────────────────────────────────────────────────
def _slug(text: str) -> str:
    keep = [c.lower() if c.isalnum() else "_" for c in text.strip()]
    slug = "".join(keep).strip("_")
    while "__" in slug:
        slug = slug.replace("__", "_")
    return (slug or "document")[:60]


def _latin(text: str) -> str:
    """fpdf's core fonts are latin-1; degrade gracefully instead of crashing."""
    return (text or "").encode("latin-1", "replace").decode("latin-1")


def _split_blocks(content: str) -> List[tuple[str, str]]:
    """A tiny markdown subset: '# ', '## ', '- ' and paragraphs."""
    blocks: List[tuple[str, str]] = []
    for raw in (content or "").split("\n"):
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.startswith("## "):
            blocks.append(("h2", line[3:].strip()))
        elif line.startswith("# "):
            blocks.append(("h1", line[2:].strip()))
        elif line.lstrip().startswith(("- ", "* ")):
            blocks.append(("bullet", line.lstrip()[2:].strip()))
        else:
            blocks.append(("p", line.strip()))
    return blocks


def write_from_spec(spec: Dict[str, Any]) -> DocumentResult:
    """One entry point for the agent: {'kind': 'docx|xlsx|pptx|pdf', ...}."""
    kind = (spec.get("kind") or "").lower()
    if kind == "docx":
        return write_docx(spec.get("title", "Document"), spec.get("content", ""), spec.get("path"), spec.get("subtitle", ""))
    if kind == "xlsx":
        rows = spec.get("rows") or []
        if isinstance(rows, str):
            try:
                rows = json.loads(rows)
            except json.JSONDecodeError:
                return DocumentResult(False, None, "", "rows must be a list of lists or JSON")
        return write_xlsx(spec.get("title", "Workbook"), rows, spec.get("path"), spec.get("sheet_name", "Sheet1"), spec.get("formulas"))
    if kind == "pptx":
        return write_pptx(spec.get("title", "Slides"), spec.get("slides") or [], spec.get("path"))
    if kind == "pdf":
        return write_pdf(spec.get("title", "Report"), spec.get("content", ""), spec.get("path"), spec.get("subtitle", ""))
    return DocumentResult(False, None, "", f"unknown document kind {kind!r} (docx|xlsx|pptx|pdf)")
