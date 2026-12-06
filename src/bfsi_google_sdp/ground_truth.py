from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .entities import ANNOTATION_LABEL_MAP


@dataclass(frozen=True)
class GroundTruthItem:
    document_filename: str
    page_number: int
    pii_type: str
    entity_type: str
    text: str

    def as_dict(self) -> dict[str, object]:
        return {
            "document_filename": self.document_filename,
            "page_number": self.page_number,
            "pii_type": self.pii_type,
            "entity_type": self.entity_type,
            "text": self.text,
        }


def load_ground_truth(path: Path, document_filename: str) -> list[GroundTruthItem]:
    import pandas as pd

    df = pd.read_excel(path, sheet_name="PII Annotations")
    document_key = _document_key(document_filename)
    items: list[GroundTruthItem] = []
    seen: set[tuple[int, str, str]] = set()
    for row in df.to_dict("records"):
        row_name = str(row.get("Document Filename", "") or "")
        if _document_key(row_name) != document_key:
            continue
        text = str(row.get("Original Text (exact)", "") or "").strip()
        if not text or text.lower() == "nan":
            continue
        page_value = row.get("Page #")
        if not page_value or str(page_value).lower() == "nan":
            continue
        pii_type = str(row.get("PII Type (Table 7.1)", "") or "").strip()
        entity_type = normalize_label(pii_type)
        page_number = int(float(page_value))
        key = (page_number, entity_type, _text_key(text))
        if key in seen:
            continue
        seen.add(key)
        items.append(GroundTruthItem(row_name, page_number, pii_type, entity_type, text))
    return items


def normalize_label(label: str) -> str:
    normalized = re.sub(r"\s+", " ", label.strip()).upper()
    normalized = re.sub(r"\s*/\s*", " / ", normalized)
    return ANNOTATION_LABEL_MAP.get(normalized, normalized.replace(" ", "_"))


def _document_key(filename: str) -> str:
    stem = Path(filename).stem.lower()
    stem = re.sub(r"\s+\d+$", "", stem)
    stem = re.sub(r"\(\d+\)$", "", stem)
    return re.sub(r"[^a-z0-9]+", "", stem)


def _text_key(text: str) -> str:
    return re.sub(r"\W+", "", text).lower()
