import unittest

from bfsi_google_sdp.entities import CREDIT_CARD, ORGANIZATION, SSN
from bfsi_google_sdp.ground_truth import normalize_label


class MendeleyLabelsTests(unittest.TestCase):
    def test_slash_spacing_does_not_change_entity_type(self):
        for label in ("Organisation/Company", "Organisation / Company", "Organization/Company"):
            self.assertEqual(normalize_label(label), ORGANIZATION)
        for label in ("Credit/Debit Card Number", "Credit / Debit Card Number", "Credit/ Debit Card Number"):
            self.assertEqual(normalize_label(label), CREDIT_CARD)
        self.assertEqual(normalize_label("SSN"), SSN)
