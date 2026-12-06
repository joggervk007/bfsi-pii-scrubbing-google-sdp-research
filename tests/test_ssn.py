import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from google.cloud import dlp_v2

from bfsi_google_sdp.entities import Finding, SSN
from bfsi_google_sdp.generators import SyntheticValueGenerator
from bfsi_google_sdp.ground_truth import normalize_label
from bfsi_google_sdp.sdp_adapter import GoogleSdpInspector, _dedupe_findings
from bfsi_google_sdp.pdf_scrubber import write_redacted_pdf
from bfsi_google_sdp.extractors import extract_pdf_pages
from bfsi_google_sdp.single_file_run import compare_annotations


class SsnTests(unittest.TestCase):
    def test_request_and_response_support_ssn(self):
        inspector = GoogleSdpInspector.__new__(GoogleSdpInspector)
        inspector.parent = "projects/unit-test/locations/global"
        inspector.timeout_seconds = 10
        inspector.client = Mock()
        inspector.client.inspect_content.return_value = dlp_v2.InspectContentResponse(result={"findings": [
            {"quote": "123-45-6789", "info_type": {"name": "US_SOCIAL_SECURITY_NUMBER"},
             "likelihood": "VERY_LIKELY", "location": {"codepoint_range": {"start": 4, "end": 15}}}
        ]})
        findings = inspector.inspect_text("SSN 123-45-6789")
        request = inspector.client.inspect_content.call_args.kwargs["request"]
        self.assertIn({"name": "US_SOCIAL_SECURITY_NUMBER"}, request["inspect_config"]["info_types"])
        self.assertEqual(findings[0].entity_type, SSN)
        self.assertEqual(findings[0].text, "123-45-6789")

    def test_annotation_labels(self):
        for label in ("SSN", "Social Security Number", "Social Security Number (SSN)", "US_SOCIAL_SECURITY_NUMBER"):
            self.assertEqual(normalize_label(label), SSN)

    def test_generator_preserves_format_and_document_consistency(self):
        for original in ("123-45-6789", "123456789", "123 45 6789"):
            for seed in range(50):
                generator = SyntheticValueGenerator(seed=str(seed))
                result = generator.substitute(SSN, original, max_length=len(original))
                self.assertEqual(re.sub(r"\d", "#", result), re.sub(r"\d", "#", original))
                digits = re.sub(r"\D", "", result)
                self.assertEqual(len(digits), 9)
                self.assertNotIn(digits[:3], ("000", "666"))
                self.assertLess(int(digits[:3]), 900)
                self.assertNotEqual(digits[3:5], "00")
                self.assertNotEqual(digits[5:], "0000")
                self.assertNotEqual(result, original)
                self.assertEqual(result, generator.substitute(SSN, original, max_length=len(original)))

    def test_narrow_pdf_space_does_not_truncate_ssn(self):
        result = SyntheticValueGenerator(seed="narrow").substitute(SSN, "123-45-6789", max_length=5)
        self.assertRegex(result, r"^\d{3}-\d{2}-\d{4}$")

    def test_ssn_wins_equal_confidence_bank_account_overlap(self):
        common = dict(text="123456789", page_number=1, start=0, end=9, likelihood="LIKELY", score=0.75, source="google-sdp")
        findings = [Finding(entity_type="BANK_ACCOUNT_NUMBER", info_type="BANK_ACCOUNT_NUMBER", **common),
                    Finding(entity_type=SSN, info_type="US_SOCIAL_SECURITY_NUMBER", **common)]
        self.assertEqual([item.entity_type for item in _dedupe_findings(findings)], [SSN])

    def test_pdf_replacement_and_ground_truth_scoring(self):
        import pymupdf

        with TemporaryDirectory() as directory:
            source, output = Path(directory) / "source.pdf", Path(directory) / "scrubbed.pdf"
            with pymupdf.open() as pdf:
                pdf.new_page().insert_text((72, 72), "SSN: 123-45-6789")
                pdf.save(source)
            finding = Finding(SSN, "US_SOCIAL_SECURITY_NUMBER", "123-45-6789", 1, 5, 16, "VERY_LIKELY", 0.95, "google-sdp")
            report = write_redacted_pdf(source, output, [finding], seed="pdf-ssn")
            self.assertEqual(len(report["applied"]), 1)
            self.assertRegex(report["applied"][0]["replacement"], r"^\d{3}-\d{2}-\d{4}$")
            pages = extract_pdf_pages(output)
            self.assertNotIn(finding.text, pages[0])
            rows = [{"row_number": 2, "cells": {"B": source.name, "C": 1, "D": "Social Security Number (SSN)", "G": finding.text}}]
            comparison = compare_annotations(rows, source.name, [finding], report, pages)
            self.assertEqual(comparison["found_count"], 1)
            self.assertEqual(comparison["annotation_originals_remaining"], 0)


if __name__ == "__main__":
    unittest.main()
