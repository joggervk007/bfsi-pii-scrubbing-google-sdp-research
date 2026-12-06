import unittest
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory

from bfsi_google_sdp.entities import ADDRESS, Finding, ORGANIZATION
from bfsi_google_sdp.generators import SyntheticValueGenerator
from bfsi_google_sdp.ground_truth import normalize_label
from bfsi_google_sdp.pdf_scrubber import _assign_occurrence_indices, _background_for_rect, _fit_text_to_rect, _has_dense_inline_neighbors, _occurrence_index_from_offset, _select_occurrence_rects, _style_for_rect, write_redacted_pdf
from bfsi_google_sdp.pricing import GIB, estimate_content_inspect_cost, estimate_pdf_content_inspect_usage, get_usd_inr_rate
from bfsi_google_sdp.validators import AADHAAR_RE, IFSC_RE, PAN_RE, UPI_RE


class LocalHelperTests(unittest.TestCase):
    def test_custom_regexes_cover_bfsi_identifiers(self):
        self.assertRegex("ABCDE1234F", PAN_RE)
        self.assertRegex("3456 7890 1234", AADHAAR_RE)
        self.assertRegex("rahul@hdfc", UPI_RE)
        self.assertRegex("HDFC0001234", IFSC_RE)

    def test_ground_truth_label_mapping(self):
        self.assertEqual(normalize_label("Organisation / Company"), ORGANIZATION)
        self.assertEqual(normalize_label("Physical Address"), ADDRESS)

    def test_generator_is_consistent(self):
        generator = SyntheticValueGenerator()
        first = generator.substitute("PAN", "ABCDE1234F")
        second = generator.substitute("PAN", "ABCDE1234F")
        self.assertEqual(first, second)

    def test_generator_can_fit_replacement_to_original_length(self):
        generator = SyntheticValueGenerator()
        replacement = generator.substitute("ORGANIZATION", "Dazs", max_length=len("Dazs"))
        self.assertLessEqual(len(replacement), len("Dazs"))

    def test_generator_avoids_original_name_when_faker_collides(self):
        cases = (
            ("00068_pan_card_sample_SYNONBLTH81CED.pdf", "Neha Verma"),
            ("00107_gas_bill_SYNONBA8SPOQ9J.pdf", "Riya Gupta"),
            ("00233_rent_agreement_extract_SYNONB9VIKGTID.pdf", "Riya Singh"),
            ("00300_rent_agreement_extract_SYNBFSIW5K0QVMT.pdf", "Rahul Gupta"),
        )
        for filename, original in cases:
            seed = hashlib.sha256(f"document-parser|{filename}".encode()).hexdigest()
            generator = SyntheticValueGenerator(seed=seed)
            replacement = generator.substitute("PERSON", original, max_length=len(original))
            self.assertNotEqual(replacement.casefold(), original.casefold())
            self.assertLessEqual(len(replacement), len(original))
            self.assertEqual(replacement, generator.substitute("PERSON", original, max_length=len(original)))

    def test_generator_preserves_month_year_date_format(self):
        generator = SyntheticValueGenerator(seed="file-a")
        replacement = generator.substitute("DATE_TIME", "June 2017", max_length=len("June 2017"))
        self.assertRegex(replacement, r"^[A-Z][a-z]+ \d{4}$")
        self.assertLessEqual(len(replacement), len("June 2017"))

    def test_generator_preserves_day_short_month_comma_year_format(self):
        generator = SyntheticValueGenerator(seed="file-a")
        replacement = generator.substitute("DATE_TIME", "15 Jul, 2026", max_length=len("15 Jul, 2026"))
        self.assertRegex(replacement, r"^\d{2} [A-Z][a-z]{2}, \d{4}$")
        self.assertEqual(len(replacement), len("15 Jul, 2026"))

    def test_generator_keeps_repeated_date_consistent(self):
        generator = SyntheticValueGenerator(seed="file-a")
        first = generator.substitute("DATE_TIME", "16 Jun, 2026", max_length=len("16 Jun, 2026"))
        second = generator.substitute("DATE_TIME", "16 Jun, 2026", max_length=len("16 Jun, 2026"))
        self.assertEqual(first, second)
        self.assertRegex(first, r"^\d{2} [A-Z][a-z]{2}, \d{4}$")

    def test_generator_preserves_relative_day_phrase_format(self):
        generator = SyntheticValueGenerator(seed="file-a")
        upper = generator.substitute("DATE_TIME", "IN 60 DAYS", max_length=len("IN 60 DAYS"))
        lower = generator.substitute("DATE_TIME", "within 30 days", max_length=len("within 30 days"))
        self.assertRegex(upper, r"^IN \d{1,2} DAYS$")
        self.assertRegex(lower, r"^within \d{1,2} days$")
        self.assertLessEqual(len(upper), len("IN 60 DAYS"))
        self.assertLessEqual(len(lower), len("within 30 days"))

    def test_generator_preserves_ordinal_month_day_year_format(self):
        generator = SyntheticValueGenerator(seed="file-a")
        replacement = generator.substitute("DATE_TIME", "NOVEMBER 1ST 2025", max_length=len("NOVEMBER 1ST 2025"))
        self.assertRegex(replacement, r"^[A-Z]+ \d{1,2}(ST|ND|RD|TH) \d{4}$")
        self.assertLessEqual(len(replacement), len("NOVEMBER 1ST 2025"))

    def test_generator_preserves_day_ordinal_month_year_format(self):
        generator = SyntheticValueGenerator(seed="file-a")
        replacement = generator.substitute("DATE_TIME", "15th May 2026", max_length=len("15th May 2026"))
        self.assertRegex(replacement, r"^\d{1,2}(st|nd|rd|th) [A-Z][a-z]+ \d{4}$")
        self.assertEqual(len(replacement), len("15th May 2026"))

    def test_generator_preserves_numeric_date_with_pipe_suffix(self):
        generator = SyntheticValueGenerator(seed="file-a")
        replacement = generator.substitute("DATE_TIME", "16/06/2026 |", max_length=len("16/06/2026 |"))
        self.assertRegex(replacement, r"^\d{2}/\d{2}/\d{4} \|$")
        self.assertEqual(len(replacement), len("16/06/2026 |"))

    def test_generator_keeps_same_value_consistent_within_seed(self):
        generator = SyntheticValueGenerator(seed="file-a")
        first = generator.substitute("ORGANIZATION", "General Mills", max_length=len("General Mills"))
        second = generator.substitute("ORGANIZATION", "General Mills", max_length=len("General Mills"))
        self.assertEqual(first, second)

    def test_generator_varies_values_across_file_seeds(self):
        first = SyntheticValueGenerator(seed="file-a").substitute("PERSON", "John Smith")
        second = SyntheticValueGenerator(seed="file-b").substitute("PERSON", "John Smith")
        self.assertNotEqual(first, second)

    def test_person_length_fallback_varies_and_remains_reproducible(self):
        name = "ARJUN KUMAR SHARMA"
        values = []
        for index in range(12):
            seed = f"fallback-{index}"
            first = SyntheticValueGenerator(seed)._fit_to_length("PERSON", name, "Al", len(name))
            second = SyntheticValueGenerator(seed)._fit_to_length("PERSON", name, "Al", len(name))
            self.assertEqual(first, second)
            self.assertLessEqual(len(first), len(name))
            values.append(first)
        self.assertGreater(len(set(values)), 1)

    def test_same_pdf_varies_per_run_but_explicit_seed_is_reproducible(self):
        import pymupdf as fitz

        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.pdf"
            document = fitz.open()
            page = document.new_page()
            page.insert_text((30, 50), "ABCDE1234F")
            page.insert_text((30, 90), "ABCDE1234F")
            document.save(source)
            document.close()
            findings = [
                Finding("PAN", "INDIA_PAN", "ABCDE1234F", 1, start, start + 10, "LIKELY", 0.75, "test")
                for start in (0, 11)
            ]
            values = []
            for index, seed in enumerate((None, None, "repeatable", "repeatable")):
                report = write_redacted_pdf(source, root / f"out-{index}.pdf", findings, seed=seed)
                self.assertEqual(report["applied_replacements"], 2)
                replacements = {item["replacement"] for item in report["applied"]}
                self.assertEqual(len(replacements), 1)
                values.append(replacements.pop())
            self.assertNotEqual(values[0], values[1])
            self.assertEqual(values[2], values[3])

    def test_generator_prefers_proportional_organization_length(self):
        original = "Cereal Partners Worldwide"
        replacement = SyntheticValueGenerator(seed="file-a").substitute(
            "ORGANIZATION",
            original,
            max_length=len(original),
        )
        self.assertLessEqual(len(replacement), len(original))
        self.assertGreaterEqual(len(replacement), int(len(original) * 0.72))
        self.assertNotIn("Bank", replacement)

    def test_content_inspection_cost_applies_free_tier(self):
        self.assertEqual(estimate_content_inspect_cost(0, GIB), 0.0)
        self.assertAlmostEqual(estimate_content_inspect_cost(GIB, GIB * 2), 3.0)

    def test_pdf_usage_has_one_kb_minimum_per_request(self):
        usage = estimate_pdf_content_inspect_usage(["small", "", "also small"])
        self.assertEqual(usage["request_count"], 2)
        self.assertEqual(usage["billable_bytes"], 2048)

    def test_default_usd_inr_rate_is_available(self):
        self.assertGreater(get_usd_inr_rate(), 0)

    def test_pdf_style_detection_preserves_dark_background_and_light_text(self):
        import pymupdf as fitz

        with TemporaryDirectory() as directory:
            path = Path(directory) / "style.pdf"
            document = fitz.open()
            page = document.new_page(width=240, height=120)
            page.draw_rect(fitz.Rect(20, 20, 220, 70), fill=(0.12, 0.08, 0.07), color=None)
            page.insert_text((32, 48), "Alice", fontsize=12, fontname="helv", color=(1, 1, 1))
            document.save(path)
            document.close()

            document = fitz.open(path)
            page = document[0]
            rect = page.search_for("Alice")[0]
            style = _style_for_rect(page, rect)
            background = _background_for_rect(page, rect, style["color"])
            document.close()

        self.assertGreater(style["color"][0], 0.9)
        self.assertLess(background[0], 0.25)
        self.assertLess(background[1], 0.2)
        self.assertLess(background[2], 0.2)

    def test_pdf_style_detection_preserves_bold_text(self):
        import pymupdf as fitz

        with TemporaryDirectory() as directory:
            path = Path(directory) / "bold.pdf"
            document = fitz.open()
            page = document.new_page(width=240, height=120)
            page.insert_text((32, 48), "BoldName", fontsize=12, fontname="hebo", color=(0, 0, 0))
            document.save(path)
            document.close()

            document = fitz.open(path)
            page = document[0]
            rect = page.search_for("BoldName")[0]
            style = _style_for_rect(page, rect)
            document.close()

        self.assertEqual(style["fontname"], "hebo")
        self.assertIn("bold", style["font_flags"])

    def test_pdf_draw_text_is_width_safe(self):
        import pymupdf as fitz

        rect = fitz.Rect(0, 0, 20, 10)
        text, size, scale = _fit_text_to_rect("VeryLongReplacementText", rect, "helv", 10)
        self.assertEqual(text, "VeryLongReplacementText")
        self.assertLessEqual(fitz.get_text_length(text, fontname="helv", fontsize=size) * scale, rect.width)
        self.assertLess(scale, 1)

    def test_pdf_occurrence_selection_does_not_replace_every_match(self):
        import pymupdf as fitz

        with TemporaryDirectory() as directory:
            path = Path(directory) / "occurrences.pdf"
            document = fitz.open()
            page = document.new_page(width=260, height=120)
            page.insert_text((20, 40), "General met General", fontsize=12, fontname="helv")
            document.save(path)
            document.close()

            document = fitz.open(path)
            page = document[0]
            rects = page.search_for("General")
            first = _select_occurrence_rects(rects, "General", ORGANIZATION, 0)
            second = _select_occurrence_rects(rects, "General", ORGANIZATION, 1)
            document.close()

        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        self.assertLess(first[0].x0, second[0].x0)

    def test_pdf_occurrence_indices_keep_repeated_findings(self):
        findings = [
            Finding(ORGANIZATION, "ORGANIZATION_NAME", "General", 1, 0, 7, "LIKELY", 0.75, "test"),
            Finding(ORGANIZATION, "ORGANIZATION_NAME", "General", 1, 20, 27, "LIKELY", 0.75, "test"),
        ]
        indexed = _assign_occurrence_indices(findings)
        self.assertEqual([index for _, index in indexed], [0, 1])

    def test_pdf_occurrence_index_uses_sdp_text_offset(self):
        text = "General text before another General mention"
        start = text.rfind("General")
        self.assertEqual(_occurrence_index_from_offset(text, "General", start), 1)

    def test_pdf_dense_inline_phone_replacement_preserves_neighbors(self):
        import pymupdf as fitz

        with TemporaryDirectory() as directory:
            path = Path(directory) / "inline.pdf"
            document = fitz.open()
            page = document.new_page(width=260, height=120)
            original = "Call 1800 1600 or 1860 2600 for assistance"
            page.insert_text((20, 40), original, fontsize=10, fontname="helv")
            document.save(path)
            document.close()

            document = fitz.open(path)
            page = document[0]
            rect = page.search_for("1800 1600")[0]
            style = _style_for_rect(page, rect)
            is_dense = _has_dense_inline_neighbors(page, rect, style)
            document.close()

            self.assertTrue(is_dense)
            findings = [Finding("PHONE_NUMBER", "PHONE_NUMBER", phone, 1, original.index(phone), original.index(phone) + len(phone), "LIKELY", 0.75, "test") for phone in ("1800 1600", "1860 2600")]
            output = Path(directory) / "replaced.pdf"
            report = write_redacted_pdf(path, output, findings, seed="phone-fit")
            self.assertEqual(report["unmatched_findings"], 0)
            self.assertEqual(report["applied_replacements"], 2)
            with fitz.open(output) as result:
                result_text = result[0].get_text()
                for item in report["applied"]:
                    self.assertNotIn(item["text"], result_text)
                    self.assertIn(item["replacement"], result_text)
                    boxes = result[0].search_for(item["replacement"])
                    self.assertTrue(boxes)
                    self.assertLessEqual(boxes[0].x1, item["rect"][2] + 0.1)
                for word in ("Call", "or", "for", "assistance"):
                    self.assertIn(word, result_text)

    def test_overlapping_pdf_findings_are_replaced_together(self):
        import pymupdf as fitz

        with TemporaryDirectory() as directory:
            source = Path(directory) / "overlap.pdf"
            with fitz.open() as document:
                page = document.new_page()
                page.insert_text((30, 60), "Alice Smith")
                document.save(source)
            findings = [Finding("PERSON", "PERSON_NAME", value, 1, 0, len(value), "LIKELY", 0.75, "test") for value in ("Alice Smith", "Alice")]
            report = write_redacted_pdf(source, Path(directory) / "out.pdf", findings, seed="overlap")
            self.assertEqual(report["unmatched_findings"], 0)
            self.assertEqual(report["applied_replacements"], 2)
            self.assertEqual(report["validation"]["originals_remaining_count"], 0)
            self.assertEqual(len({tuple(item["rect"]) for item in report["applied"]}), 1)

    def test_sdp_keeps_repeated_occurrences_and_unicode_offsets(self):
        from google.cloud import dlp_v2
        from bfsi_google_sdp.sdp_adapter import _codepoint_location, _dedupe_findings

        text = "\u20b9 Alice Alice"
        item = dlp_v2.Finding(location={"byte_range": {"start": 4, "end": 9}})
        self.assertEqual(_codepoint_location(item, text), (2, 7))
        findings = [Finding("PERSON", "PERSON_NAME", "Alice", 1, offset, offset + 5, "LIKELY", 0.75, "test") for offset in (2, 8)]
        self.assertEqual(len(_dedupe_findings(findings)), 2)


if __name__ == "__main__":
    unittest.main()
