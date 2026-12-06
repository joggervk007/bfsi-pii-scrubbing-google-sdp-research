import unittest

from bfsi_google_sdp.entities import Finding
from bfsi_google_sdp.single_file_run import compare_annotations


class SingleFileComparisonTests(unittest.TestCase):
    def test_full_match_partial_and_other_documents_remain_distinct(self):
        rows = [
            {"row_number": 2, "cells": {"B": "one.pdf", "C": "1", "D": "Organisation / Company", "G": "Acme"}},
            {"row_number": 3, "cells": {"B": "one.pdf", "C": "1", "D": "Person Name", "G": "Alice Smith"}},
            {"row_number": 4, "cells": {"B": "other.pdf", "C": "1", "D": "Person Name", "G": "Alice Smith"}},
        ]
        findings = [Finding("ORGANIZATION", "ORGANIZATION_NAME", "Acme Company", 1, 0, 12, "LIKELY", 0.75, "google-sdp"),
                    Finding("PERSON", "PERSON_NAME", "Alice", 1, 13, 18, "NOT_SCORED", 0, "local-exact-match")]
        report = {"applied": [{**f.as_dict(), "replacement": r} for f, r in zip(findings, ["Summit Foods", "Neha"])], "unmatched": []}
        result = compare_annotations(rows, "one.pdf", findings, report, ["Summit Foods Neha Smith"])
        self.assertEqual([row["row_number"] for row in result["updates"]], [2, 3])
        self.assertEqual(result["found_count"], 2)
        self.assertEqual(result["partial_only_count"], 1)
        self.assertEqual(result["full_match_count"], 1)
        self.assertEqual(result["not_found_count"], 0)
        self.assertEqual(result["extra_detections"], [])
        self.assertTrue(result["updates"][0]["values"][1])
        self.assertTrue(result["updates"][1]["values"][1])
        self.assertIn("Partial match counted as Found", result["updates"][1]["values"][9])
        self.assertEqual(result["updates"][1]["values"][5], "Not scored (local match)")

    def test_detection_does_not_imply_original_removed(self):
        finding = Finding("PERSON", "PERSON_NAME", "Alice", 1, 0, 5, "LIKELY", 0.75, "google-sdp")
        rows = [{"row_number": 2, "cells": {"B": "one.pdf", "C": "1", "D": "Person Name", "G": "Alice"}}]
        report = {"applied": [{**finding.as_dict(), "replacement": "Neha"}], "unmatched": []}
        result = compare_annotations(rows, "one.pdf", [finding], report, ["Alice Neha"])
        self.assertEqual(result["found_count"], 1)
        self.assertEqual(result["annotation_originals_remaining"], 1)

    def test_partial_match_still_requires_same_page_and_type(self):
        rows = [{"row_number": 2, "cells": {"B": "one.pdf", "C": "1", "D": "Person Name", "G": "Alice Smith"}}]
        wrong_type = Finding("ORGANIZATION", "ORGANIZATION_NAME", "Alice", 1, 0, 5, "LIKELY", 0.75, "google-sdp")
        wrong_page = Finding("PERSON", "PERSON_NAME", "Alice", 2, 0, 5, "LIKELY", 0.75, "google-sdp")
        result = compare_annotations(rows, "one.pdf", [wrong_type, wrong_page], {"applied": [], "unmatched": []}, ["Alice Smith", "Alice"])
        self.assertEqual(result["found_count"], 0)
        self.assertEqual(result["not_found_count"], 1)


if __name__ == "__main__":
    unittest.main()
