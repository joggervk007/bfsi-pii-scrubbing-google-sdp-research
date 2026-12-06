from __future__ import annotations

from pathlib import Path


def extract_pdf_pages(path: Path) -> list[str]:
    import pdfplumber

    pages: list[str] = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            pages.append(page.extract_text() or "")
    return pages


def extract_text_file(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")
