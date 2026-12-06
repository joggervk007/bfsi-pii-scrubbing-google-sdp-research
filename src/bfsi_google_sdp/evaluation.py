from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .entities import Finding
from .extractors import extract_pdf_pages
from .ground_truth import GroundTruthItem, load_ground_truth
from .sdp_adapter import GoogleSdpInspector


def evaluate_pdf(
    input_pdf: Path,
    annotations_xlsx: Path,
    project_id: str,
    location: str = "global",
    document_filename: str | None = None,
    output_json: Path | None = None,
) -> dict[str, Any]:
    inspector = GoogleSdpInspector(project_id=project_id, location=location)
    pages = extract_pdf_pages(input_pdf)
    findings: list[Finding] = []
    for page_number, text in enumerate(pages, start=1):
        if text.strip():
            findings.extend(inspector.inspect_text(text, page_number=page_number))

    truth = load_ground_truth(annotations_xlsx, document_filename or input_pdf.name)
    report = score_findings(findings, truth, input_pdf)
    if output_json:
        output_json.parent.mkdir(parents=True, exist_ok=True)
        output_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def score_findings(findings: list[Finding], truth: list[GroundTruthItem], input_pdf: Path) -> dict[str, Any]:
    matched_truth: set[int] = set()
    matched_findings: set[int] = set()
    matches: list[dict[str, Any]] = []
    false_positives: list[dict[str, Any]] = []

    for finding_index, finding in enumerate(findings):
        match_index = _best_truth_match(finding, truth, matched_truth)
        if match_index is None:
            false_positives.append(finding.as_dict())
            continue
        matched_truth.add(match_index)
        matched_findings.add(finding_index)
        matches.append({"finding": finding.as_dict(), "ground_truth": truth[match_index].as_dict()})

    false_negatives = [item.as_dict() for index, item in enumerate(truth) if index not in matched_truth]
    precision = len(matches) / len(findings) if findings else 0.0
    recall = len(matches) / len(truth) if truth else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if precision + recall else 0.0
    return {
        "input_pdf": str(input_pdf),
        "ground_truth_count": len(truth),
        "google_sdp_finding_count": len(findings),
        "matched_count": len(matches),
        "false_positive_count": len(false_positives),
        "false_negative_count": len(false_negatives),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "matches": matches,
        "false_positives": false_positives,
        "false_negatives": false_negatives,
    }


def _best_truth_match(finding: Finding, truth: list[GroundTruthItem], already_matched: set[int]) -> int | None:
    finding_key = _text_key(finding.text)
    for index, item in enumerate(truth):
        if index in already_matched or item.page_number != finding.page_number:
            continue
        truth_key = _text_key(item.text)
        if finding.entity_type == item.entity_type and (finding_key == truth_key or finding_key in truth_key or truth_key in finding_key):
            return index
    return None


def _text_key(text: str) -> str:
    return re.sub(r"\W+", "", text).lower()
