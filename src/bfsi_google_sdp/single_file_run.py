"""Headless one-document inspection and ground-truth comparison export."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile
import xml.etree.ElementTree as ET

from .entities import Finding
from .extractors import extract_pdf_pages
from .ground_truth import normalize_label
from .pdf_scrubber import inspect_pdf_with_google_sdp, write_redacted_pdf


RESULT_HEADERS = [
    "Google SDP Detected Value", "Found", "Replacement Value", "Detection Source",
    "Google SDP InfoType", "Google SDP Likelihood", "Match Type",
    "Replacement Status", "Original Still Extractable (page)", "Comparison Notes",
]


def read_annotation_cells(workbook: Path, sheet_name: str = "PII Annotations") -> list[dict[str, object]]:
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with ZipFile(workbook) as archive:
        strings = ["".join(item.itertext()) for item in ET.fromstring(archive.read("xl/sharedStrings.xml"))] if "xl/sharedStrings.xml" in archive.namelist() else []
        relationships = {item.attrib["Id"]: item.attrib["Target"] for item in ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))}
        book = ET.fromstring(archive.read("xl/workbook.xml"))
        sheet = next(item for item in book.find("s:sheets", ns) if item.attrib["name"] == sheet_name)
        target = relationships[sheet.attrib["{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"]]
        target = target.lstrip("/") if target.startswith("/") else "xl/" + target
        rows = []
        for row in ET.fromstring(archive.read(target)).findall("s:sheetData/s:row", ns):
            values = {}
            for cell in row:
                address = cell.attrib["r"]
                value = cell.find("s:v", ns)
                text = value.text if value is not None else None
                if cell.attrib.get("t") == "s" and text is not None:
                    text = strings[int(text)]
                elif cell.attrib.get("t") == "inlineStr":
                    inline = cell.find("s:is", ns)
                    text = "".join(inline.itertext()) if inline is not None else None
                values[re.sub(r"\d", "", address)] = text
            rows.append({"row_number": int(row.attrib["r"]), "cells": values})
    return rows


def text_key(value: str) -> str:
    return re.sub(r"[\W_]+", " ", value.casefold()).strip()


def match_kind(original: str, detected: str) -> str | None:
    original_key, detected_key = text_key(original), text_key(detected)
    if not original_key or not detected_key:
        return None
    if original_key == detected_key:
        return "Exact (normalized)"
    if f" {original_key} " in f" {detected_key} ":
        return "Ground truth contained in detection"
    if f" {detected_key} " in f" {original_key} ":
        return "Partial only"
    return None


def finding_key(item: dict) -> tuple:
    return tuple(item.get(field) for field in ("page_number", "entity_type", "text", "start", "end", "source"))


def compare_annotations(rows: list[dict], filename: str, findings: list[Finding], report: dict, output_pages: list[str]) -> dict:
    applied = defaultdict(list)
    for item in report["applied"]:
        applied[finding_key(item)].append(item)
    unmatched = {finding_key(item): item["reason"] for item in report["unmatched"]}
    updates, matched_indices = [], set()
    type_counts = defaultdict(Counter)
    for row in rows:
        cells = row["cells"]
        if cells.get("B") != filename:
            continue
        page = int(float(cells["C"]))
        original, entity = str(cells.get("G") or ""), normalize_label(str(cells.get("D") or ""))
        candidates = []
        for index, finding in enumerate(findings):
            if finding.page_number != page or finding.entity_type != entity:
                continue
            kind = match_kind(original, finding.text)
            if kind:
                rank = {"Exact (normalized)": 0, "Ground truth contained in detection": 1, "Partial only": 2}[kind]
                candidates.append((rank, index, kind, finding))
        candidates.sort(key=lambda item: (item[0], -len(item[3].text)))
        selected = candidates[0] if candidates else None
        found = selected is not None
        still_extractable = bool(text_key(original)) and f" {text_key(original)} " in f" {text_key(output_pages[page - 1])} " if 1 <= page <= len(output_pages) else None
        values = [None, found, None, None, None, None, "No match", "Not detected", still_extractable, None]
        if selected:
            _, index, kind, finding = selected
            key = finding_key(finding.as_dict())
            replacements = list(dict.fromkeys(item["replacement"] for item in applied.get(key, [])))
            values = [finding.text, found, " | ".join(replacements) or None, finding.source, finding.info_type,
                      finding.likelihood if finding.source == "google-sdp" else "Not scored (local match)", kind,
                      "Replaced" if replacements else unmatched.get(key, "Not replaced"), still_extractable,
                      "Partial match counted as Found; the complete value may not have been detected or replaced." if kind == "Partial only" else None]
            if found:
                matched_indices.add(index)
        type_counts[str(cells.get("D"))]["annotations"] += 1
        type_counts[str(cells.get("D"))]["found"] += int(found)
        updates.append({"row_number": row["row_number"], "values": values})
    extras = []
    for index, finding in enumerate(findings):
        if index in matched_indices:
            continue
        key = finding_key(finding.as_dict())
        replacements = list(dict.fromkeys(item["replacement"] for item in applied.get(key, [])))
        extras.append([filename, finding.page_number, finding.entity_type, finding.info_type, finding.text,
                       " | ".join(replacements) or None, finding.source,
                       finding.likelihood if finding.source == "google-sdp" else None,
                       finding.score if finding.source == "google-sdp" else None,
                       "Replaced" if replacements else unmatched.get(key, "Not replaced")])
    found_count = sum(row["values"][1] for row in updates)
    return {"result_headers": RESULT_HEADERS, "updates": updates, "extra_detections": extras,
            "annotation_count": len(updates), "found_count": found_count,
            "not_found_count": len(updates) - found_count,
            "partial_only_count": sum(row["values"][6] == "Partial only" for row in updates),
            "full_match_count": sum(row["values"][1] and row["values"][6] != "Partial only" for row in updates),
            "matching_policy": "partial_counts_as_found_v2",
            "annotation_coverage": found_count / len(updates) if updates else None,
            "annotation_originals_remaining": sum(row["values"][8] is True for row in updates),
            "by_pii_type": dict(type_counts),
            "comparison_method": "Same page and normalized entity type. Full normalized matches and partial-only matches count as Found; Match Type distinguishes them. Annotation rows are scored independently; annotations without offsets do not support one-to-one occurrence matching.",
            "extra_detection_definition": "Retained detections not selected as a full or partial match for a ground-truth row; review required, not automatically false positives."}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input_pdf", type=Path)
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument("--stage-dir", type=Path, required=True)
    parser.add_argument("--publish-dir", type=Path, required=True)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--min-likelihood", default="VERY_UNLIKELY")
    args = parser.parse_args()
    args.stage_dir.mkdir(parents=True, exist_ok=True)
    snapshot = args.stage_dir / "workbook_before.xlsx"
    shutil.copyfile(args.workbook, snapshot)
    rows = read_annotation_cells(snapshot)
    if not any(row["cells"].get("B") == args.input_pdf.name for row in rows):
        raise ValueError("Document has no ground-truth rows in this workbook.")
    stem = args.input_pdf.stem
    output = args.stage_dir / f"{stem}_Google_SDP_scrubbed.pdf"
    raw_path = args.stage_dir / f"{stem}_Google_SDP_raw.json"
    cache = args.stage_dir / "processed_findings.json"
    started = datetime.now(timezone.utc).isoformat()
    print("Inspecting only:", args.input_pdf.name, flush=True)
    findings = inspect_pdf_with_google_sdp(args.input_pdf, args.project_id, min_likelihood=args.min_likelihood, raw_response_json=raw_path)
    cache.write_text(json.dumps([f.as_dict() for f in findings], indent=2), encoding="utf-8")
    print("Inspection complete; retained findings:", len(findings), flush=True)
    report = write_redacted_pdf(args.input_pdf, output, findings)
    output_pages = extract_pdf_pages(output)
    comparison = compare_annotations(rows, args.input_pdf.name, findings, report, output_pages)
    raw = json.loads(raw_path.read_text(encoding="utf-8"))
    report.update({"output_pdf": str(args.publish_dir / output.name), "source_filename": args.input_pdf.name,
                   "min_likelihood": args.min_likelihood, "pages_processed": len(output_pages),
                   "raw_google_finding_count": sum(page["raw_finding_count"] for page in raw["pages"]),
                   "started_at_utc": started, "finished_at_utc": datetime.now(timezone.utc).isoformat(),
                   "source_sha256": hashlib.sha256(args.input_pdf.read_bytes()).hexdigest()})
    (args.stage_dir / f"{stem}_Google_SDP_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    comparison.update({"document_filename": args.input_pdf.name, "pages_processed": len(output_pages),
                       "min_likelihood": args.min_likelihood, "raw_google_findings": report["raw_google_finding_count"],
                       "google_findings_after_filtering": report["google_sdp_findings"],
                       "local_exact_matches": report["local_exact_match_findings"],
                       "applied_replacements": report["applied_replacements"], "unmatched_findings": report["unmatched_findings"]})
    (args.stage_dir / "comparison_export.json").write_text(json.dumps(comparison, indent=2), encoding="utf-8")
    (args.stage_dir / f"{stem}_Google_SDP_metrics.json").write_text(json.dumps({k: v for k, v in comparison.items() if k not in {"updates", "extra_detections", "result_headers"}}, indent=2), encoding="utf-8")
    print(json.dumps({k: comparison[k] for k in ("annotation_count", "found_count", "not_found_count", "partial_only_count", "raw_google_findings", "applied_replacements", "unmatched_findings")}), flush=True)


if __name__ == "__main__":
    main()
