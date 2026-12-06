import unittest
from unittest.mock import Mock

from google.cloud import dlp_v2

from bfsi_google_sdp.entities import ADDRESS
from bfsi_google_sdp.sdp_adapter import GoogleSdpInspector


class LocationTests(unittest.TestCase):
    def test_request_enables_both_address_detectors_and_maps_location(self):
        inspector = GoogleSdpInspector.__new__(GoogleSdpInspector)
        inspector.parent = "projects/unit-test/locations/global"
        inspector.timeout_seconds = 10
        inspector.client = Mock()
        inspector.client.inspect_content.return_value = dlp_v2.InspectContentResponse(result={"findings": [
            {"quote": "Memphis", "info_type": {"name": "LOCATION"}, "likelihood": "LIKELY",
             "location": {"codepoint_range": {"start": 0, "end": 7}}}
        ]})
        findings = inspector.inspect_text("Memphis")
        enabled = inspector.client.inspect_content.call_args.kwargs["request"]["inspect_config"]["info_types"]
        self.assertIn({"name": "STREET_ADDRESS"}, enabled)
        self.assertIn({"name": "LOCATION"}, enabled)
        self.assertEqual(findings[0].entity_type, ADDRESS)
        self.assertEqual(findings[0].info_type, "LOCATION")


if __name__ == "__main__":
    unittest.main()
