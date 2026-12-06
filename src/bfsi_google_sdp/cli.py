from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

try:
    from .evaluation import evaluate_pdf
    from .extractors import extract_text_file
    from .pdf_scrubber import scrub_pdf_with_google_sdp
    from .sdp_adapter import GoogleSdpInspector
except ImportError:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from bfsi_google_sdp.evaluation import evaluate_pdf
    from bfsi_google_sdp.extractors import extract_text_file
    from bfsi_google_sdp.pdf_scrubber import scrub_pdf_with_google_sdp
    from bfsi_google_sdp.sdp_adapter import GoogleSdpInspector


def main() -> int:
    parser = argparse.ArgumentParser(description="BFSI Google SDP prototype CLI.")
    parser.add_argument("--project-id", default=os.environ.get("GOOGLE_CLOUD_PROJECT"))
    parser.add_argument("--location", default=os.environ.get("GOOGLE_CLOUD_LOCATION", "global"))
    subparsers = parser.add_subparsers(dest="command", required=True)

    inspect_parser = subparsers.add_parser("inspect-text", help="Inspect a UTF-8 text file with Google SDP.")
    inspect_parser.add_argument("input", type=Path)
    inspect_parser.add_argument("--output-json", type=Path)

    scrub_parser = subparsers.add_parser("scrub-pdf", help="Inspect a PDF with Google SDP and write a scrubbed PDF.")
    scrub_parser.add_argument("input_pdf", type=Path)
    scrub_parser.add_argument("--output", type=Path, required=True)
    scrub_parser.add_argument("--report-json", type=Path)

    eval_parser = subparsers.add_parser("evaluate-pdf", help="Evaluate Google SDP findings against the ground-truth workbook.")
    eval_parser.add_argument("input_pdf", type=Path)
    eval_parser.add_argument("annotations_xlsx", type=Path)
    eval_parser.add_argument("--document-filename")
    eval_parser.add_argument("--output-json", type=Path)

    args = parser.parse_args()
    project_id = _require_project_id(args.project_id)

    if args.command == "inspect-text":
        inspector = GoogleSdpInspector(project_id=project_id, location=args.location)
        findings = [item.as_dict() for item in inspector.inspect_text(extract_text_file(args.input))]
        if args.output_json:
            args.output_json.parent.mkdir(parents=True, exist_ok=True)
            args.output_json.write_text(json.dumps(findings, indent=2), encoding="utf-8")
        print(json.dumps(findings, indent=2))
        return 0

    if args.command == "scrub-pdf":
        print(
            json.dumps(
                scrub_pdf_with_google_sdp(
                    input_pdf=args.input_pdf,
                    output_pdf=args.output,
                    project_id=project_id,
                    location=args.location,
                    report_json=args.report_json,
                ),
                indent=2,
            )
        )
        return 0

    if args.command == "evaluate-pdf":
        print(
            json.dumps(
                evaluate_pdf(
                    input_pdf=args.input_pdf,
                    annotations_xlsx=args.annotations_xlsx,
                    project_id=project_id,
                    location=args.location,
                    document_filename=args.document_filename,
                    output_json=args.output_json,
                ),
                indent=2,
            )
        )
        return 0

    return 2


def _require_project_id(project_id: str | None) -> str:
    if not project_id:
        raise SystemExit("Missing --project-id or GOOGLE_CLOUD_PROJECT.")
    return project_id


if __name__ == "__main__":
    raise SystemExit(main())
