"""Step 2 of ingestion: convert a PDF into a structured Docling document.

The lossless Docling JSON is kept next to the raw file so chunking can be
re-run without parsing again. OCR is off: the v0.1 sources have a text layer,
and a document without one fails the coverage check instead of being OCR'd
silently.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from docling_core.types.doc import DoclingDocument

MIN_TEXT_COVERAGE = 0.95


class ParseQualityError(RuntimeError):
    pass


@dataclass(frozen=True)
class ParseResult:
    document: DoclingDocument
    json_path: Path
    page_count: int
    pages_with_text: int
    parser_version: str

    @property
    def coverage(self) -> float:
        return self.pages_with_text / self.page_count if self.page_count else 0.0


def text_coverage(doc: DoclingDocument) -> tuple[int, int]:
    """Return (pages with at least one non-empty text item, total pages)."""
    pages_with_text: set[int] = set()
    for item, _level in doc.iterate_items():
        text = getattr(item, "text", None)
        if text is None and hasattr(item, "export_to_markdown"):
            try:
                text = item.export_to_markdown(doc=doc)
            except TypeError:
                text = None
        if text and text.strip():
            for prov in getattr(item, "prov", []) or []:
                pages_with_text.add(prov.page_no)
    total = len(doc.pages) or (max(pages_with_text) if pages_with_text else 0)
    return len(pages_with_text), total


def check_coverage(doc: DoclingDocument, minimum: float = MIN_TEXT_COVERAGE) -> tuple[int, int]:
    with_text, total = text_coverage(doc)
    if total == 0 or with_text / total < minimum:
        raise ParseQualityError(
            f"Only {with_text}/{total} pages yield text (minimum {minimum:.0%}). "
            "The PDF probably needs OCR; it is not ingested."
        )
    return with_text, total


def docling_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return f"docling {version('docling')}"
    except PackageNotFoundError:
        return f"docling-core {version('docling-core')}"


def convert_pdf(pdf_path: Path) -> DoclingDocument:
    """Run Docling on a PDF (needs the ``ml`` extra; uses CUDA when available)."""
    try:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption
    except ImportError as exc:  # pragma: no cover - depends on optional extra
        raise RuntimeError("Parsing needs the ml extra: uv sync --extra ml") from exc

    options = PdfPipelineOptions(do_ocr=False, do_table_structure=True)
    converter = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
    )
    return converter.convert(str(pdf_path)).document


def parse(pdf_path: Path, cache_dir: Path, *, converter=convert_pdf) -> ParseResult:
    """Parse ``pdf_path`` (or reuse the cached JSON) and check text coverage."""
    json_path = cache_dir / "docling.json"
    if json_path.exists():
        doc = DoclingDocument.load_from_json(json_path)
    else:
        doc = converter(pdf_path)
        cache_dir.mkdir(parents=True, exist_ok=True)
        doc.save_as_json(json_path)
    with_text, total = check_coverage(doc)
    return ParseResult(doc, json_path, total, with_text, docling_version())
