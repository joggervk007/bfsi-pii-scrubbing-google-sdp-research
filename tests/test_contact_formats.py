import unittest
from urllib.parse import urlsplit

from bfsi_google_sdp.generators import SyntheticValueGenerator


class ContactFormatTests(unittest.TestCase):
    def test_email_preserves_case_provider_separators_and_length(self):
        original = "ARJUNSHARM1234@GMAIL.COM"
        values = set()
        for index in range(12):
            generator = SyntheticValueGenerator(f"contact-{index}")
            result = generator.substitute("EMAIL_ADDRESS", original, max_length=len(original))
            self.assertRegex(result, r"^[A-Z]{10}\d{4}@GMAIL\.COM$")
            self.assertEqual(len(result), len(original))
            self.assertNotEqual(result, original)
            self.assertEqual(result, generator.substitute("EMAIL_ADDRESS", original, max_length=len(original)))
            self.assertNotIn("test", result.lower())
            values.add(result)
        self.assertGreater(len(values), 1)

    def test_url_preserves_structure_and_replaces_original_host_and_identifiers(self):
        original = "https://www.hdfc.bank.in/credit-cards"
        for index in range(12):
            result = SyntheticValueGenerator(f"url-{index}").substitute("URL", original, max_length=len(original))
            parsed = urlsplit(result)
            self.assertEqual(parsed.scheme, "https")
            self.assertTrue(parsed.netloc.startswith("www."))
            self.assertTrue(parsed.netloc.endswith(".in"))
            self.assertEqual(len(result), len(original))
            self.assertNotEqual(parsed.netloc, urlsplit(original).netloc)
            self.assertNotEqual(parsed.path, urlsplit(original).path)
            self.assertNotIn("test", result.lower())
            self.assertNotIn("example", result.lower())

    def test_compact_replacements_remain_complete_without_test_domains(self):
        originals = {"EMAIL_ADDRESS": "a.rao@example.test", "URL": "https://example.test/customer-portal"}
        for entity, original in originals.items():
            generator = SyntheticValueGenerator("compact")
            # Even under an impossible length budget, preserve complete values for
            # the PDF's horizontal compression rather than cutting off the domain.
            result = generator.substitute(entity, original, max_length=3)
            self.assertNotIn("test", result.lower())
            self.assertNotIn("example", result.lower())
            if entity == "EMAIL_ADDRESS":
                self.assertRegex(result, r"^[^\s@]+@[^\s@]+\.[A-Za-z]+$")
            else:
                self.assertTrue(urlsplit(result).hostname)
            for candidate in generator._candidate_values(entity, original, generator._rng(entity, original), generator._faker(entity, original)):
                self.assertNotIn("test", candidate.lower())


if __name__ == "__main__":
    unittest.main()
