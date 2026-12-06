import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from google.cloud import dlp_v2
from google.protobuf.json_format import MessageToDict

from bfsi_google_sdp.sdp_adapter import GoogleSdpInspector
from bfsi_google_sdp.pdf_scrubber import inspect_pdf_with_google_sdp
from bfsi_google_sdp import web_app


class RawResponseTests(unittest.TestCase):
    def test_raw_response_preserves_findings_removed_by_local_filtering(self):
        response = dlp_v2.InspectContentResponse(result={
            "findings": [
                {"quote": "TATA STARBUCKS", "info_type": {"name": info_type},
                 "likelihood": "LIKELY", "location": {"codepoint_range": {"start": start, "end": start + 14}}}
                for info_type, start in (("ORGANIZATION_NAME", 0), ("ORGANIZATION_NAME", 20), ("PERSON_NAME", 0))
            ],
            "findings_truncated": True,
        })
        inspector = GoogleSdpInspector.__new__(GoogleSdpInspector)
        inspector.client = Mock()
        inspector.client.inspect_content.return_value = response
        inspector.parent = "projects/test/locations/global"
        inspector.timeout_seconds = 10
        raw = []
        processed = inspector.inspect_text("TATA STARBUCKS       TATA STARBUCKS", page_number=3, raw_responses=raw)
        self.assertEqual(len(processed), 2)
        self.assertEqual(raw[0]["page_number"], 3)
        self.assertEqual(raw[0]["raw_finding_count"], 3)
        self.assertEqual(raw[0]["processed_finding_count"], 2)
        self.assertEqual(raw[0]["response"], MessageToDict(dlp_v2.InspectContentResponse.pb(response), preserving_proto_field_name=True))
        self.assertTrue(raw[0]["response"]["result"]["findings_truncated"])

    def test_pdf_capture_keeps_page_numbers_and_empty_response(self):
        def inspect(text, page_number, raw_responses):
            raw_responses.append({"page_number": page_number, "response": {"result": {}}, "raw_finding_count": 0, "processed_finding_count": 0})
            return []

        with TemporaryDirectory() as directory:
            output = Path(directory) / "raw.json"
            with patch("bfsi_google_sdp.pdf_scrubber.extract_pdf_pages", return_value=["one", "", "three"]), patch("bfsi_google_sdp.pdf_scrubber.GoogleSdpInspector") as inspector:
                inspector.return_value.inspect_text.side_effect = inspect
                inspect_pdf_with_google_sdp(Path("source.pdf"), "test", raw_response_json=output)
            captured = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(captured["total_pages"], 3)
            self.assertEqual(captured["response_count"], 2)
            self.assertEqual([page["page_number"] for page in captured["pages"]], [1, 3])

    def test_upload_saves_capture_and_results_offer_download(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.dict("os.environ", {"GOOGLE_CLOUD_PROJECT": "test"}), patch.object(web_app, "RESULT_DIR", root), patch.object(web_app, "save_upload", return_value=root / "source.pdf"), patch.object(web_app, "extract_pdf_pages", return_value=["text"]), patch.object(web_app, "inspect_pdf_with_google_sdp", return_value=[]) as inspect, patch.object(web_app, "write_redacted_pdf", return_value={"applied": [], "unmatched": []}), patch.object(web_app, "PricingStore") as pricing:
                pricing.return_value.estimate_and_record.return_value.as_dict.return_value = {}
                report = web_app.process_upload("source.pdf", b"test", "global")
            result_id = report["result_id"]
            self.assertEqual(inspect.call_args.kwargs["raw_response_json"], root / f"{result_id}.sdp-raw.json")
            page = web_app.render_result({**report, "pages_processed": 1})
            self.assertIn(f'/download-sdp-raw?id={result_id}', page)
            self.assertIn("Download Google SDP Raw Response", page)
            report.pop("raw_sdp_response_available")
            self.assertNotIn("Download Google SDP Raw Response", web_app.render_result(report))


if __name__ == "__main__":
    unittest.main()
