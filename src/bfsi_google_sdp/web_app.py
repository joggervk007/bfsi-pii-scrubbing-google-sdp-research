from __future__ import annotations

import argparse
import html
import json
import os
import re
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

try:
    from .extractors import extract_pdf_pages
    from .generators import SyntheticValueGenerator
    from .pdf_scrubber import inspect_pdf_with_google_sdp, write_redacted_pdf
    from .pricing import PricingStore, estimate_pdf_content_inspect_usage
except ImportError:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from bfsi_google_sdp.extractors import extract_pdf_pages
    from bfsi_google_sdp.generators import SyntheticValueGenerator
    from bfsi_google_sdp.pdf_scrubber import inspect_pdf_with_google_sdp, write_redacted_pdf
    from bfsi_google_sdp.pricing import PricingStore, estimate_pdf_content_inspect_usage


APP_DIR = Path(__file__).resolve().parents[2]
UPLOAD_DIR = APP_DIR / "out" / "uploads"
RESULT_DIR = APP_DIR / "out" / "ui_results"
PRICING_DB = APP_DIR / "out" / "pricing.sqlite3"
SUPPORTED_EXTENSIONS = {".pdf"}


STYLE = """
:root {
  color-scheme: light;
  --bg: #f5f7f8;
  --surface: #ffffff;
  --surface-alt: #eef3f1;
  --line: #d2dad7;
  --text: #16201d;
  --muted: #65726e;
  --accent: #0f766e;
  --accent-strong: #0b5f58;
  --danger: #8a1f11;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font: 14px/1.45 "Segoe UI", Arial, sans-serif;
}
header {
  background: var(--surface);
  border-bottom: 1px solid var(--line);
  padding: 16px 22px;
}
h1 { margin: 0; font-size: 20px; font-weight: 650; letter-spacing: 0; }
main { max-width: 1240px; margin: 0 auto; padding: 22px; }
.upload {
  display: grid;
  grid-template-columns: minmax(260px, 1fr) minmax(150px, 220px) auto;
  gap: 12px;
  align-items: end;
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 16px;
}
label { display: grid; gap: 6px; color: var(--muted); font-size: 12px; font-weight: 650; }
input, select {
  min-height: 38px;
  border: 1px solid var(--line);
  border-radius: 6px;
  background: #fff;
  color: var(--text);
  padding: 8px 10px;
}
button, .button {
  min-height: 38px;
  border: 0;
  border-radius: 6px;
  background: var(--accent);
  color: #fff;
  padding: 9px 14px;
  font-weight: 650;
  text-decoration: none;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
}
button:hover, .button:hover { background: var(--accent-strong); }
.button.secondary { background: #32433f; }
.notice { margin: 12px 0 0; color: var(--muted); }
.error { color: var(--danger); }
.summary {
  display: grid;
  grid-template-columns: repeat(6, minmax(120px, 1fr));
  gap: 10px;
  margin: 16px 0;
}
.metric {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 12px;
}
.metric span { display: block; color: var(--muted); font-size: 12px; font-weight: 650; }
.metric strong { display: block; margin-top: 4px; font-size: 18px; }
.metric.wide { grid-column: span 2; }
.actions { display: flex; gap: 10px; flex-wrap: wrap; margin: 0 0 16px; }
.panel {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 8px;
  margin-top: 16px;
  overflow: hidden;
}
.panel h2 {
  margin: 0;
  padding: 12px 14px;
  border-bottom: 1px solid var(--line);
  font-size: 14px;
}
table { width: 100%; border-collapse: collapse; }
th, td { border-bottom: 1px solid var(--line); padding: 8px 10px; text-align: left; vertical-align: top; }
th { background: var(--surface-alt); color: var(--muted); font-size: 12px; font-weight: 650; }
td code { word-break: break-word; }
.scroll { overflow: auto; max-height: 560px; }
pre {
  margin: 0;
  padding: 12px;
  max-height: 360px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
  font: 12px/1.45 Consolas, monospace;
}
@media (max-width: 860px) {
  .upload, .summary { grid-template-columns: 1fr; }
}
"""


INDEX_TEMPLATE = """
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>BFSI Google SDP Scrubber</title>
  <style>{style}</style>
</head>
<body>
  <header><h1>BFSI Google SDP Scrubber</h1></header>
  <main>
    <form class="upload" method="post" action="/analyze" enctype="multipart/form-data">
      <label>PDF file
        <input type="file" name="file" accept=".pdf" required>
      </label>
      <label>Location
        <select name="location">
          <option value="{location}">{location}</option>
          <option value="global">global</option>
        </select>
      </label>
      <label>Detection sensitivity
        <select name="min_likelihood">
          <option value="VERY_UNLIKELY">Highest recall (more false positives)</option>
          <option value="UNLIKELY">Higher recall</option>
          <option value="POSSIBLE">Balanced (previous setting)</option>
          <option value="LIKELY">Higher precision</option>
          <option value="VERY_LIKELY">Highest precision</option>
        </select>
      </label>
      <button type="submit">Upload and Scrub</button>
    </form>
    <p class="notice">Uses live Google Sensitive Data Protection detection with local synthetic replacement and PDF redaction.</p>
    <section class="summary">
      <div class="metric"><span>This Month</span><strong>{month_files}</strong></div>
      <div class="metric"><span>Month Bytes</span><strong>{month_bytes}</strong></div>
      <div class="metric"><span>Month Estimate</span><strong>{month_cost}</strong></div>
      <div class="metric"><span>All Files</span><strong>{all_files}</strong></div>
      <div class="metric"><span>All Bytes</span><strong>{all_bytes}</strong></div>
      <div class="metric"><span>All Estimate</span><strong>{all_cost}</strong></div>
    </section>
    {status}
  </main>
</body>
</html>
"""


RESULT_TEMPLATE = """
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>BFSI Google SDP Results</title>
  <style>{style}</style>
</head>
<body>
  <header><h1>BFSI Google SDP Scrubber</h1></header>
  <main>
    <div class="actions">
      <a class="button secondary" href="/">New Upload</a>
      <a class="button" href="/download-pdf?id={result_id}">Download Scrubbed PDF</a>
      <a class="button secondary" href="/download-report?id={result_id}">Download JSON Report</a>
      {raw_response_button}
    </div>
    <section class="summary">
      <div class="metric"><span>File</span><strong>{filename}</strong></div>
      <div class="metric"><span>Size</span><strong>{size}</strong></div>
      <div class="metric"><span>Pages</span><strong>{pages}</strong></div>
      <div class="metric"><span>SDP detections</span><strong>{detected}</strong></div>
      <div class="metric"><span>Local exact matches</span><strong>{local_matches}</strong></div>
      <div class="metric"><span>Minimum likelihood</span><strong>{min_likelihood}</strong></div>
      <div class="metric"><span>Replaced</span><strong>{replaced}</strong></div>
      <div class="metric"><span>Current Estimate</span><strong>{current_cost}</strong></div>
      <div class="metric"><span>Billable Bytes</span><strong>{billable_bytes}</strong></div>
      <div class="metric"><span>Free Tier Before</span><strong>{free_remaining}</strong></div>
      <div class="metric"><span>Month Estimate</span><strong>{month_cost}</strong></div>
      <div class="metric"><span>USD-INR Rate</span><strong>{usd_inr_rate}</strong></div>
    </section>
    <section class="panel">
      <h2>Cost Basis</h2>
      <pre>{cost_basis}</pre>
    </section>
    <section class="panel">
      <h2>Detected And Replaced Values</h2>
      <div class="scroll">
        <table>
          <thead>
            <tr>
              <th>Page</th>
              <th>InfoType</th>
              <th>Type</th>
              <th>Original</th>
              <th>Replacement</th>
              <th>Confidence</th>
              <th>Source</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>{rows}</tbody>
        </table>
      </div>
    </section>
    <section class="panel">
      <h2>Validation</h2>
      <pre>{validation}</pre>
    </section>
  </main>
</body>
</html>
"""


class UiHandler(BaseHTTPRequestHandler):
    server_version = "BfsiGoogleSdpUI/0.1"

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self._send_html(render_index())
            return
        if parsed.path == "/download-pdf":
            self._download(parse_qs(parsed.query).get("id", [""])[0], ".pdf", "application/pdf")
            return
        if parsed.path == "/download-report":
            self._download(parse_qs(parsed.query).get("id", [""])[0], ".json", "application/json")
            return
        if parsed.path == "/download-sdp-raw":
            self._download(parse_qs(parsed.query).get("id", [""])[0], ".sdp-raw.json", "application/json")
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/analyze":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            form = read_multipart(self)
            result = process_upload(
                filename=str(form["filename"]),
                content=bytes(form["file"]),
                location=str(form.get("location") or os.environ.get("GOOGLE_CLOUD_LOCATION", "global")),
                min_likelihood=str(form.get("min_likelihood") or "VERY_UNLIKELY"),
            )
            self._send_html(render_result(result))
        except Exception as exc:
            self._send_html(render_index(f'<p class="error">{html.escape(str(exc))}</p>'), HTTPStatus.BAD_REQUEST)

    def _send_html(self, body: str, status: HTTPStatus = HTTPStatus.OK) -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _download(self, result_id: str, suffix: str, content_type: str) -> None:
        path = RESULT_DIR / f"{result_id}{suffix}"
        if not re.fullmatch(r"[0-9a-f]{32}", result_id) or not path.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def process_upload(filename: str, content: bytes, location: str, min_likelihood: str = "VERY_UNLIKELY") -> dict[str, object]:
    if min_likelihood not in {"VERY_UNLIKELY", "UNLIKELY", "POSSIBLE", "LIKELY", "VERY_LIKELY"}:
        raise ValueError("Invalid detection sensitivity.")
    project_id = os.environ.get("GOOGLE_CLOUD_PROJECT")
    if not project_id:
        raise ValueError("GOOGLE_CLOUD_PROJECT is not set for the UI process.")

    upload_path = save_upload(filename, content)
    result_id = uuid.uuid4().hex
    output_pdf = RESULT_DIR / f"{result_id}.pdf"
    report_json = RESULT_DIR / f"{result_id}.json"
    raw_response_json = RESULT_DIR / f"{result_id}.sdp-raw.json"

    pages = extract_pdf_pages(upload_path)
    usage = estimate_pdf_content_inspect_usage(pages)
    findings = inspect_pdf_with_google_sdp(upload_path, project_id=project_id, location=location, raw_response_json=raw_response_json, min_likelihood=min_likelihood)
    report = write_redacted_pdf(upload_path, output_pdf, findings)
    replacements = build_replacement_rows(report)
    pricing = PricingStore(PRICING_DB).estimate_and_record(
        filename=Path(filename).name,
        inspected_bytes=usage["inspected_bytes"],
        billable_bytes=usage["billable_bytes"],
        request_count=usage["request_count"],
        finding_count=sum(f.source == "google-sdp" for f in findings),
        replacement_count=int(report.get("applied_replacements") or 0),
    )
    report.update(
        {
            "result_id": result_id,
            "source_filename": Path(filename).name,
            "source_size_bytes": len(content),
            "location": location,
            "min_likelihood": min_likelihood,
            "pages_processed": len(pages),
            "pricing": pricing.as_dict(),
            "replacement_rows": replacements,
            "raw_sdp_response_available": True,
        }
    )
    report_json.parent.mkdir(parents=True, exist_ok=True)
    report_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def save_upload(filename: str, content: bytes) -> Path:
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported file type: {extension}. Upload a PDF for this MVP.")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    path = UPLOAD_DIR / f"{uuid.uuid4().hex}_{Path(filename).name}"
    path.write_bytes(content)
    return path


def build_replacement_rows(report: dict[str, object]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for item in report.get("applied", []):
        if isinstance(item, dict):
            rows.append({**item, "status": "replaced"})
    for item in report.get("unmatched", []):
        if isinstance(item, dict):
            rows.append({**item, "replacement": "", "status": item.get("reason", "not replaced")})
    return sorted(rows, key=lambda row: (int(row.get("page_number") or 0), str(row.get("text") or "")))


def render_index(status: str = "") -> str:
    totals = PricingStore(PRICING_DB).totals()
    return INDEX_TEMPLATE.format(
        style=STYLE,
        location=html.escape(os.environ.get("GOOGLE_CLOUD_LOCATION", "global")),
        month_files=html.escape(str(totals["month_files"])),
        month_bytes=html.escape(format_bytes(int(totals["month_billable_bytes"]))),
        month_cost=html.escape(
            format_money(
                float(totals["month_estimated_cost_usd"]),
                float(totals["month_estimated_cost_inr"]),
            )
        ),
        all_files=html.escape(str(totals["all_files"])),
        all_bytes=html.escape(format_bytes(int(totals["all_billable_bytes"]))),
        all_cost=html.escape(
            format_money(
                float(totals["all_estimated_cost_usd"]),
                float(totals["all_estimated_cost_inr"]),
            )
        ),
        status=status,
    )


def render_result(report: dict[str, object]) -> str:
    rows = []
    for row in report.get("replacement_rows", []):
        if not isinstance(row, dict):
            continue
        rows.append(
            "<tr>"
            f"<td>{html.escape(str(row.get('page_number', '')))}</td>"
            f"<td>{html.escape(str(row.get('info_type', '')))}</td>"
            f"<td>{html.escape(str(row.get('entity_type', '')))}</td>"
            f"<td><code>{html.escape(str(row.get('text', '')))}</code></td>"
            f"<td><code>{html.escape(str(row.get('replacement', '')))}</code></td>" +
            ("<td>Not scored (local match)</td>" if row.get("source") == "local-exact-match" else
             f"<td>{html.escape(str(row.get('likelihood', '')))} ({float(row.get('score') or 0):.2f})</td>") +
            f"<td>{html.escape(str(row.get('source', 'google-sdp')))}</td>"
            f"<td>{html.escape(str(row.get('status', '')))}</td>"
            "</tr>"
        )
    table_rows = "\n".join(rows) or '<tr><td colspan="8">No sensitive data detected.</td></tr>'
    validation = json.dumps(report.get("validation", {}), indent=2)
    pricing = report.get("pricing", {})
    if not isinstance(pricing, dict):
        pricing = {}
    return RESULT_TEMPLATE.format(
        style=STYLE,
        result_id=html.escape(str(report.get("result_id", ""))),
        raw_response_button=(
            '<a class="button secondary" href="/download-sdp-raw?id='
            + html.escape(str(report.get("result_id", "")), quote=True)
            + '">Download Google SDP Raw Response</a>'
        ) if report.get("raw_sdp_response_available") else "",
        filename=html.escape(str(report.get("source_filename", ""))),
        size=html.escape(format_bytes(int(report.get("source_size_bytes") or 0))),
        pages=html.escape(str(report.get("pages_processed") or count_pages(Path(str(report.get("output_pdf", "")))))),
        detected=html.escape(str(report.get("google_sdp_findings", 0))),
        local_matches=html.escape(str(report.get("local_exact_match_findings", 0))),
        min_likelihood=html.escape(str(report.get("min_likelihood", "POSSIBLE"))),
        replaced=html.escape(str(report.get("applied_replacements", 0))),
        current_cost=html.escape(
            format_money(
                float(pricing.get("estimated_current_file_cost_usd") or 0),
                float(pricing.get("estimated_current_file_cost_inr") or 0),
            )
        ),
        billable_bytes=html.escape(format_bytes(int(pricing.get("billable_bytes") or 0))),
        free_remaining=html.escape(format_bytes(int(pricing.get("free_tier_remaining_before") or 0))),
        month_cost=html.escape(
            format_money(
                float(pricing.get("estimated_month_to_date_cost_usd") or 0),
                float(pricing.get("estimated_month_to_date_cost_inr") or 0),
            )
        ),
        usd_inr_rate=html.escape(str(pricing.get("usd_to_inr_rate") or "")),
        cost_basis=html.escape(str(pricing.get("pricing_basis") or "")),
        rows=table_rows,
        validation=html.escape(validation),
    )


def read_multipart(handler: BaseHTTPRequestHandler) -> dict[str, str | bytes]:
    import cgi

    form = cgi.FieldStorage(
        fp=handler.rfile,
        headers=handler.headers,
        environ={"REQUEST_METHOD": "POST", "CONTENT_TYPE": handler.headers.get("Content-Type", "")},
    )
    uploaded = form["file"]
    return {
        "filename": uploaded.filename or "upload.pdf",
        "file": uploaded.file.read(),
        "location": form.getfirst("location", os.environ.get("GOOGLE_CLOUD_LOCATION", "global")),
        "min_likelihood": form.getfirst("min_likelihood", "VERY_UNLIKELY"),
    }


def count_pages(path: Path) -> int:
    try:
        import pymupdf as fitz

        document = fitz.open(path)
        count = len(document)
        document.close()
        return count
    except Exception:
        return 0


def format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def format_usd(value: float) -> str:
    if value == 0:
        return "$0.00"
    if value < 0.01:
        return f"${value:.6f}"
    return f"${value:.2f}"


def format_inr(value: float) -> str:
    if value == 0:
        return "INR 0.00"
    if value < 0.01:
        return f"INR {value:.6f}"
    return f"INR {value:,.2f}"


def format_money(usd: float, inr: float) -> str:
    return f"{format_usd(usd)} / {format_inr(inr)}"


def run(host: str, port: int) -> None:
    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((host, port), UiHandler)
    print(f"BFSI Google SDP UI running at http://{host}:{port}")
    server.serve_forever()


def main() -> int:
    parser = argparse.ArgumentParser(description="Launch the BFSI Google SDP browser UI.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8770)
    args = parser.parse_args()
    run(args.host, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
