import unittest
from unittest.mock import Mock

from google.cloud import dlp_v2
from bfsi_google_sdp.entities import Finding
from bfsi_google_sdp.exact_matches import expand_exact_matches
from bfsi_google_sdp.sdp_adapter import GoogleSdpInspector
from bfsi_google_sdp.web_app import render_result, process_upload


class ExactMatchTests(unittest.TestCase):
    def test_repeat_on_same_and_other_pages_is_local_and_unscored(self):
        text = "TATA STARBUCKS / TATA STARBUCKS"
        finding = Finding("ORGANIZATION", "ORGANIZATION_NAME", "TATA STARBUCKS", 1, 17, 31, "LIKELY", 0.75, "google-sdp")
        findings = expand_exact_matches([finding], [text, "TATA STARBUCKS"])
        self.assertEqual(len(findings), 3)
        self.assertEqual(sum(f.source == "google-sdp" for f in findings), 1)
        local = [f for f in findings if f.source == "local-exact-match"]
        self.assertEqual([(f.page_number, f.start) for f in local], [(1, 0), (2, 0)])
        self.assertTrue(all(f.score == 0 and f.likelihood == "NOT_SCORED" for f in local))
        self.assertEqual(expand_exact_matches(findings, [text, "TATA STARBUCKS"]), findings)
        page = render_result({"pages_processed": 2, "replacement_rows": [local[0].as_dict()]})
        self.assertIn("local-exact-match", page)
        self.assertIn("Not scored (local match)", page)

    def test_whole_values_do_not_match_inside_longer_words(self):
        finding = Finding("PERSON", "PERSON_NAME", "Ann", 1, 0, 3, "LIKELY", 0.75, "google-sdp")
        result = expand_exact_matches([finding], ["Ann Anna Joanne ANN Ann"])
        self.assertEqual([f.start for f in result], [0, 20])

    def test_existing_detection_wins_over_propagated_classification(self):
        findings = [Finding(entity, info, "Acme", 1, start, start + 4, "LIKELY", 0.75, "google-sdp")
                    for entity, info, start in (("ORGANIZATION", "ORGANIZATION_NAME", 0), ("PERSON", "PERSON_NAME", 5))]
        self.assertEqual(expand_exact_matches(findings, ["Acme Acme"]), findings)

    def test_selected_threshold_is_sent_without_modifying_raw_response(self):
        inspector = GoogleSdpInspector.__new__(GoogleSdpInspector)
        inspector.min_likelihood = "VERY_UNLIKELY"
        inspector.parent = "projects/test/locations/global"
        inspector.timeout_seconds = 10
        inspector.client = Mock()
        inspector.client.inspect_content.return_value = dlp_v2.InspectContentResponse()
        raw = []
        self.assertEqual(inspector.inspect_text("text", raw_responses=raw), [])
        config = inspector.client.inspect_content.call_args.kwargs["request"]["inspect_config"]
        self.assertEqual(config["min_likelihood"], dlp_v2.Likelihood.VERY_UNLIKELY)
        self.assertEqual(raw[0]["raw_finding_count"], 0)

    def test_complete_organization_wins_over_short_person_and_expands(self):
        from bfsi_google_sdp.sdp_adapter import _dedupe_findings

        text = "TATA STARBUCKS / TATA STARBUCKS"
        raw = [Finding("PERSON", "PERSON_NAME", "TATA", 1, start, start + 4, "VERY_LIKELY", 0.95, "google-sdp") for start in (0, 17)]
        organization = Finding("ORGANIZATION", "ORGANIZATION_NAME", "TATA STARBUCKS", 1, 17, 31, "POSSIBLE", 0.5, "google-sdp")
        processed = _dedupe_findings(raw + [organization])
        self.assertIn(organization, processed)
        expanded = expand_exact_matches(processed, [text])
        self.assertEqual(len(expanded), 2)
        self.assertTrue(all(f.text == "TATA STARBUCKS" for f in expanded))
        self.assertEqual([f.source for f in expanded], ["local-exact-match", "google-sdp"])

    def test_invalid_threshold_rejected_before_upload(self):
        with self.assertRaises(ValueError):
            process_upload("test.pdf", b"", "global", "INVALID")


if __name__ == "__main__":
    unittest.main()
