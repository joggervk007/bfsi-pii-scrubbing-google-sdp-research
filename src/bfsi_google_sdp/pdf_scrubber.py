from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .entities import ADDRESS, Finding
from .extractors import extract_pdf_pages
from .exact_matches import expand_exact_matches
from .generators import SyntheticValueGenerator
from .sdp_adapter import GoogleSdpInspector


def scrub_pdf_with_google_sdp(
    input_pdf: Path,
    output_pdf: Path,
    project_id: str,
    location: str = "global",
    report_json: Path | None = None,
    seed: str | None = None,
) -> dict[str, Any]:
    findings = inspect_pdf_with_google_sdp(input_pdf=input_pdf, project_id=project_id, location=location)
    report = write_redacted_pdf(input_pdf, output_pdf, findings, seed=seed)
    if report_json:
        report_json.parent.mkdir(parents=True, exist_ok=True)
        report_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def inspect_pdf_with_google_sdp(input_pdf: Path, project_id: str, location: str = "global", *, raw_response_json: Path | None = None, min_likelihood: str = "POSSIBLE") -> list[Finding]:
    inspector = GoogleSdpInspector(project_id=project_id, location=location, min_likelihood=min_likelihood)
    pages = extract_pdf_pages(input_pdf)
    findings: list[Finding] = []
    raw_responses: list[dict] = []
    try:
        for page_number, text in enumerate(pages, start=1):
            if text.strip():
                findings.extend(inspector.inspect_text(
                    text, page_number=page_number,
                    raw_responses=raw_responses if raw_response_json else None,
                ))
    finally:
        if raw_response_json:
            raw_response_json.parent.mkdir(parents=True, exist_ok=True)
            raw_response_json.write_text(json.dumps({
                "project_id": project_id,
                "location": location,
                "min_likelihood": min_likelihood,
                "input_pdf": str(input_pdf),
                "total_pages": len(pages),
                "response_count": len(raw_responses),
                "pages": raw_responses,
            }, indent=2, ensure_ascii=False), encoding="utf-8")
    return expand_exact_matches(findings, pages)


def write_redacted_pdf(input_pdf: Path, output_pdf: Path, findings: list[Finding], seed: str | None = None, generator: Any | None = None, *, layout_safe: bool = False) -> dict[str, Any]:
    import pymupdf as fitz

    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    generator = generator or SyntheticValueGenerator(seed=seed)
    document = fitz.open(input_pdf)
    page_texts = extract_pdf_pages(input_pdf)
    applied: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []

    by_page: dict[int, list[Finding]] = {}
    for finding in _dedupe_findings(findings):
        by_page.setdefault(finding.page_number, []).append(finding)

    for page_number, page_findings in by_page.items():
        if page_number < 1 or page_number > len(document):
            unmatched.extend({**finding.as_dict(), "reason": "page number outside document"} for finding in page_findings)
            continue
        page = document[page_number - 1]
        placements: list[tuple[Finding, Any, str, dict[str, Any]]] = []
        page_text = page_texts[page_number - 1] if page_number <= len(page_texts) else ""
        indexed_findings = _assign_occurrence_indices(page_findings, page_text)
        for finding, occurrence_index in sorted(indexed_findings, key=lambda item: len(item[0].text), reverse=True):
            rects = list(page.search_for(finding.text)) if layout_safe else _search_page(page, finding.text, finding.entity_type)
            if not layout_safe:
                rects = _select_occurrence_rects(rects, finding.text, finding.entity_type, occurrence_index)
            if not rects:
                unmatched.append({**finding.as_dict(), "reason": "text not found on page"})
                continue
            for rect in rects:
                source_fragment = page.get_textbox(rect).strip() if layout_safe else finding.text
                source_fragment = source_fragment or finding.text
                if layout_safe and finding.text in source_fragment and source_fragment != finding.text:
                    source_fragment = finding.text
                rect = _pad_rect(rect, page.rect)
                if layout_safe:
                    rect = _protect_field_label(page, rect)
                style = _style_for_rect(page, rect)
                replacement = generator.substitute(finding.entity_type, source_fragment, max_length=len(source_fragment))
                if layout_safe:
                    replacement = _fit_layout_replacement(generator, finding.entity_type, source_fragment, replacement, rect, style)
                    style["source_fragment"] = source_fragment
                style["background_color"] = _background_for_rect(page, rect, style["color"])
                placements.append((finding, rect, replacement, style))

        if not placements:
            continue
        groups = _group_overlapping_placements(placements, strict=layout_safe)
        if layout_safe:
            resolved_groups = []
            for group in groups:
                winner = max(group, key=lambda item: (
                    _text_key(item[0].text) == _text_key(item[3]["source_fragment"]),
                    item[1].get_area(), len(item[3]["source_fragment"]),
                ))
                resolved_groups.append([winner])
                for item in group:
                    if item is not winner:
                        unmatched.append({**item[0].as_dict(), "reason": "overlapping PDF text box covered by another detection"})
            groups = resolved_groups
        for group in groups:
            rect = group[0][1]
            for placement in group[1:]:
                rect = rect | placement[1]
            page.add_redact_annot(rect, fill=group[0][3]["background_color"], cross_out=False)
        # Preserve surrounding artwork; redact the text underneath each placement.
        page.apply_redactions(images=0, graphics=0)
        for group in groups:
            rect = group[0][1]
            for placement in group[1:]:
                rect = rect | placement[1]
            style = group[0][3]
            rendered_text = group[0][2] if layout_safe else " / ".join(dict.fromkeys(item[2] for item in group))
            rendered_text, font_size, horizontal_scale = (
                _fit_layout_text(rendered_text, rect, style["fontname"], style["fontsize"])
                if layout_safe else _fit_text_to_rect(rendered_text, rect, style["fontname"], style["fontsize"])
            )
            baseline_y = _baseline_for_rect(rect, style)
            origin = fitz.Point(rect.x0 + 0.2, baseline_y)
            page.insert_text(origin, rendered_text, fontsize=font_size, fontname=style["fontname"], color=style["color"], morph=(origin, fitz.Matrix(horizontal_scale, 1)))
            for finding, _, replacement, _ in group:
                applied.append(
                    {
                        **finding.as_dict(),
                        "replacement": replacement,
                        "rect": [round(rect.x0, 2), round(rect.y0, 2), round(rect.x1, 2), round(rect.y1, 2)],
                        "background_color": _round_color(style.get("background_color", (1, 1, 1))),
                        "text_color": _round_color(style.get("color", (0, 0, 0))),
                        "fontname": style.get("fontname", ""),
                        "font_flags": style.get("font_flags", []),
                        "rendered_text": rendered_text,
                        "fontsize": round(font_size, 4),
                        "horizontal_scale": round(horizontal_scale, 6),
                        "source_fragment": style.get("source_fragment", finding.text),
                        "source_fontsize": round(style["fontsize"], 4),
                    }
                )

    document.save(output_pdf, garbage=4, deflate=True, clean=True)
    document.close()
    return {
        "input_pdf": str(input_pdf),
        "output_pdf": str(output_pdf),
        "google_sdp_findings": sum(f.source == "google-sdp" for f in findings),
        "local_exact_match_findings": sum(f.source == "local-exact-match" for f in findings),
        "total_findings": len(findings),
        "applied_replacements": len(applied),
        "unmatched_findings": len(unmatched),
        "applied": applied,
        "unmatched": unmatched,
        "validation": validate_scrubbed_pdf(output_pdf, applied),
    }


def validate_scrubbed_pdf(output_pdf: Path, applied: list[dict[str, Any]]) -> dict[str, Any]:
    import pymupdf as fitz

    document = fitz.open(output_pdf)
    text = "\n".join(page.get_text("text") for page in document)
    document.close()
    originals_remaining = sorted({item["text"] for item in applied if item.get("text") and str(item["text"]) in text})
    replacements_present = sorted({item["replacement"] for item in applied if item.get("replacement") and str(item["replacement"]) in text})
    return {
        "originals_remaining_count": len(originals_remaining),
        "originals_remaining": originals_remaining,
        "replacements_present_count": len(replacements_present),
    }


def _dedupe_findings(findings: list[Finding]) -> list[Finding]:
    output: list[Finding] = []
    seen: set[tuple[int, str, str, int | None, int | None]] = set()
    for finding in findings:
        key = (finding.page_number, finding.entity_type, _text_key(finding.text), finding.start, finding.end)
        if key in seen:
            continue
        seen.add(key)
        output.append(finding)
    return output


def _assign_occurrence_indices(findings: list[Finding], page_text: str = "") -> list[tuple[Finding, int]]:
    counters: dict[tuple[str, str], int] = {}
    indexed: list[tuple[Finding, int]] = []
    for finding in sorted(findings, key=lambda item: (item.start is None, item.start or 0, item.end or 0)):
        key = (finding.entity_type, _text_key(finding.text))
        occurrence_index = _occurrence_index_from_offset(page_text, finding.text, finding.start)
        if occurrence_index is None:
            occurrence_index = counters.get(key, 0)
        counters[key] = occurrence_index + 1
        indexed.append((finding, occurrence_index))
    return indexed


def _occurrence_index_from_offset(page_text: str, needle: str, start: int | None) -> int | None:
    if start is None or not page_text or not needle:
        return None
    exact_count = _count_occurrences_before(page_text, needle, start)
    if exact_count is not None:
        return exact_count
    compact_page = re.sub(r"\s+", " ", page_text)
    compact_needle = re.sub(r"\s+", " ", needle).strip()
    if not compact_needle:
        return None
    compact_start = len(re.sub(r"\s+", " ", page_text[:start]))
    return _count_occurrences_before(compact_page, compact_needle, compact_start)


def _count_occurrences_before(text: str, needle: str, start: int) -> int | None:
    first = text.find(needle)
    if first < 0:
        return None
    count = 0
    position = first
    while position >= 0 and position < start:
        count += 1
        position = text.find(needle, position + max(1, len(needle)))
    return count


def _select_occurrence_rects(rects: list[Any], text: str, entity_type: str | None, occurrence_index: int) -> list[Any]:
    if not rects:
        return []
    if entity_type == ADDRESS or "\n" in text:
        return rects
    ordered = sorted(rects, key=lambda rect: (round(rect.y0, 1), round(rect.x0, 1)))
    if occurrence_index < len(ordered):
        return [ordered[occurrence_index]]
    return [ordered[-1]]


def _search_page(page: Any, text: str, entity_type: str | None = None) -> list[Any]:
    rects = page.search_for(text)
    if rects:
        if entity_type == ADDRESS and re.search(r"[,;]", text):
            return _unique_rects([*rects, *_search_fragments(page, text)])
        return list(rects)
    compact = re.sub(r"\s+", " ", text).strip()
    punctuation_light = re.sub(r"[,;:]+", " ", compact)
    punctuation_light = re.sub(r"\s+", " ", punctuation_light).strip()
    if compact != text:
        rects = page.search_for(compact)
        if rects:
            if entity_type == ADDRESS:
                return _unique_rects([*rects, *_search_fragments(page, compact)])
            return list(rects)
    if punctuation_light != compact:
        rects = page.search_for(punctuation_light)
        if rects:
            if entity_type == ADDRESS:
                return _unique_rects([*rects, *_search_fragments(page, compact)])
            return list(rects)
        if entity_type == ADDRESS:
            fragment_rects = _search_fragments(page, compact)
            if fragment_rects:
                return fragment_rects
    return []


def _search_fragments(page: Any, text: str) -> list[Any]:
    fragments = [fragment.strip() for fragment in re.split(r"[,;]", text) if fragment.strip()]
    rects: list[Any] = []
    for fragment in fragments:
        rects.extend(page.search_for(fragment))
        words = fragment.split()
        if len(words) > 2:
            rects.extend(page.search_for(" ".join(words[:3])))
    return _unique_rects(rects)


def _unique_rects(rects: list[Any]) -> list[Any]:
    output = []
    seen: set[tuple[int, int, int, int]] = set()
    for rect in rects:
        key = (round(rect.x0 * 10), round(rect.y0 * 10), round(rect.x1 * 10), round(rect.y1 * 10))
        if key in seen:
            continue
        seen.add(key)
        output.append(rect)
    return output


def _pad_rect(rect: Any, page_rect: Any) -> Any:
    import pymupdf as fitz

    return fitz.Rect(max(page_rect.x0, rect.x0 - 0.1), max(page_rect.y0, rect.y0 - 0.7), min(page_rect.x1, rect.x1 + 0.1), min(page_rect.y1, rect.y1 + 0.7))


def _style_for_rect(page: Any, rect: Any) -> dict[str, Any]:
    style = {
        "fontname": "tiro",
        "fontsize": max(4.0, min(10.0, rect.height * 0.74)),
        "color": (0, 0, 0),
        "baseline_y": rect.y1 - 1.0,
        "font_flags": [],
    }
    best_area = 0.0
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                span_rect = _rect_from_bbox(span.get("bbox"))
                if span_rect is None:
                    continue
                area = _intersection_area(rect, span_rect)
                if area <= best_area:
                    continue
                best_area = area
                style = {
                    "fontname": _pdf_base_font(str(span.get("font") or "")),
                    "fontsize": float(span.get("size") or style["fontsize"]),
                    "color": _rgb_from_pdf_color(span.get("color")),
                    "baseline_y": _span_baseline(span, rect),
                    "font_flags": _font_flags(str(span.get("font") or "")),
                }
    return style


def _background_for_rect(page: Any, rect: Any, text_color: tuple[float, float, float]) -> tuple[float, float, float]:
    sampled_color = _sampled_background_for_rect(page, rect, text_color)
    if sampled_color is not None:
        return sampled_color
    vector_color = _vector_background_for_rect(page, rect)
    if vector_color is not None:
        return vector_color
    return (1, 1, 1)


def _vector_background_for_rect(page: Any, rect: Any) -> tuple[float, float, float] | None:
    import pymupdf as fitz

    best: tuple[float, tuple[float, float, float]] | None = None
    for drawing in page.get_drawings():
        fill = drawing.get("fill")
        if fill is None:
            continue
        drawing_rect = drawing.get("rect")
        if drawing_rect is None:
            continue
        overlap_area = _intersection_area(rect, drawing_rect)
        if overlap_area <= 0:
            continue
        center = fitz.Point((rect.x0 + rect.x1) / 2, (rect.y0 + rect.y1) / 2)
        contains_center = drawing_rect.contains(center)
        score = overlap_area + (rect.get_area() if contains_center else 0)
        color = _normalize_color(fill)
        if best is None or score > best[0]:
            best = (score, color)
    if best is None:
        return None
    return best[1]


def _sampled_background_for_rect(page: Any, rect: Any, text_color: tuple[float, float, float]) -> tuple[float, float, float] | None:
    import pymupdf as fitz

    scale = 2.0
    page_rect = page.rect
    sample_rect = fitz.Rect(
        max(page_rect.x0, rect.x0 - 1.5),
        max(page_rect.y0, rect.y0 - 1.5),
        min(page_rect.x1, rect.x1 + 1.5),
        min(page_rect.y1, rect.y1 + 1.5),
    )
    pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=sample_rect, alpha=False)
    if pixmap.width <= 0 or pixmap.height <= 0:
        return None

    stride = max(1, pixmap.n)
    samples: dict[tuple[int, int, int], list[tuple[int, int, int]]] = {}
    text_rgb = tuple(int(max(0, min(1, channel)) * 255) for channel in text_color)
    for y in range(0, pixmap.height, max(1, pixmap.height // 18)):
        for x in range(0, pixmap.width, max(1, pixmap.width // 32)):
            offset = (y * pixmap.width + x) * stride
            rgb = tuple(pixmap.samples[offset + index] for index in range(3))
            if _color_distance(rgb, text_rgb) < 55:
                continue
            key = tuple((channel // 8) * 8 for channel in rgb)
            samples.setdefault(key, []).append(rgb)
    if not samples:
        return None
    dominant_samples = max(samples.values(), key=len)
    averaged = tuple(sum(pixel[index] for pixel in dominant_samples) / len(dominant_samples) for index in range(3))
    return tuple(channel / 255 for channel in averaged)


def _group_overlapping_placements(placements: list[tuple], *, strict: bool = False) -> list[list[tuple]]:
    groups: list[list[tuple]] = []
    for placement in placements:
        merged = [placement]
        remaining = groups
        while True:
            separate = []
            for group in remaining:
                if any(_same_text_area(item[1], other[1]) if strict else item[1].intersects(other[1])
                       for item in merged for other in group):
                    merged.extend(group)
                else:
                    separate.append(group)
            if len(separate) == len(remaining):
                break
            remaining = separate
        groups = separate + [merged]
    return groups


def _same_text_area(left: Any, right: Any) -> bool:
    overlap = left & right
    if overlap.is_empty:
        return False
    return (overlap.height >= 0.4 * min(left.height, right.height)
            and overlap.get_area() >= 0.2 * min(left.get_area(), right.get_area()))


def _protect_field_label(page: Any, rect: Any) -> Any:
    """Keep a label above a form value out of the value's redaction box."""
    import pymupdf as fitz

    top = rect.y0
    for word in page.get_text("words"):
        word_rect = fitz.Rect(word[:4])
        if (word_rect.y0 < rect.y0 - 3.0 and word_rect.y1 > rect.y0
                and word_rect.x0 < rect.x1 and word_rect.x1 > rect.x0):
            top = max(top, word_rect.y1 + 0.1)
    return fitz.Rect(rect.x0, min(top, rect.y1 - 1.0), rect.x1, rect.y1)


def _fit_text_to_rect(text: str, rect: Any, fontname: str, original_size: float) -> tuple[str, float, float]:
    import pymupdf as fitz

    output = " ".join(text.split())
    width = max(rect.width - 0.4, 0.01)
    size = min(float(original_size or rect.height * 0.74), max(0.1, rect.height * 0.9))
    text_width = fitz.get_text_length(output, fontname=fontname, fontsize=size)
    # Reduce the font moderately, then squeeze horizontally without dropping characters.
    if text_width > width:
        size *= max(0.75, width / text_width)
        text_width = fitz.get_text_length(output, fontname=fontname, fontsize=size)
    horizontal_scale = min(1.0, width / text_width) if text_width else 1.0
    return output, size, horizontal_scale


def _fit_layout_replacement(generator: Any, entity_type: str, original: str, initial: str, rect: Any, style: dict[str, Any]) -> str:
    """Choose a stable dummy value that fits the source box at nearly its source size."""
    import pymupdf as fitz

    width = max(0.1, rect.width - 0.4)
    size = min(style["fontsize"], rect.height * 0.9)
    if initial.startswith("<") and initial.endswith(">"):
        initial = generator._pattern_preserving_value(
            original, len(original), generator._rng(entity_type, original + "|layout")
        )
    candidates = [initial]
    for length in range(len(original) - 1, 0, -1):
        candidates.append(generator.substitute(entity_type, original, max_length=length))
    for candidate in dict.fromkeys(candidates):
        cleaned = " ".join(candidate.split())
        if cleaned.startswith("<") and cleaned.endswith(">"):
            continue
        if cleaned and fitz.get_text_length(cleaned, fontname=style["fontname"], fontsize=size * 0.9) <= width:
            return cleaned
    # Keep a replacement inside the original box even for types with a fixed
    # minimum format (such as a complete email address or URL).
    return _short_layout_fallback(generator, entity_type, original, width, size, style["fontname"])


def _short_layout_fallback(generator: Any, entity_type: str, original: str, width: float, size: float, fontname: str) -> str:
    import pymupdf as fitz

    if entity_type == "EMAIL_ADDRESS":
        choices = ["a@b.co", "a@x.io"]
    elif entity_type == "URL":
        choices = ["https://a.co", "a.co"]
    else:
        choices = []
    choices.append(generator._pattern_preserving_value(original, len(original), generator._rng(entity_type, original + "|layout")))
    for candidate in choices:
        if fitz.get_text_length(candidate, fontname=fontname, fontsize=size * 0.9) <= width:
            return candidate
    candidate = choices[-1]
    while len(candidate) > 1 and fitz.get_text_length(candidate, fontname=fontname, fontsize=size * 0.9) > width:
        candidate = candidate[:-1].rstrip()
    return candidate


def _fit_layout_text(text: str, rect: Any, fontname: str, original_size: float) -> tuple[str, float, float]:
    import pymupdf as fitz

    size = min(float(original_size), rect.height * 0.9)
    width = max(0.1, rect.width - 0.4)
    measured = fitz.get_text_length(text, fontname=fontname, fontsize=size)
    if measured > width:
        size *= max(0.9, width / measured)
        measured = fitz.get_text_length(text, fontname=fontname, fontsize=size)
    scale = min(1.0, width / measured) if measured else 1.0
    return text, size, scale


def _has_dense_inline_neighbors(page: Any, rect: Any, style: dict[str, Any]) -> bool:
    if "bold" in style.get("font_flags", []):
        return False
    left_gap: float | None = None
    right_gap: float | None = None
    for word in page.get_text("words"):
        word_rect = _rect_from_word(word)
        if word_rect is None or word_rect.intersects(rect):
            continue
        if _vertical_overlap_ratio(rect, word_rect) < 0.45:
            continue
        if word_rect.x1 <= rect.x0:
            gap = rect.x0 - word_rect.x1
            left_gap = gap if left_gap is None else min(left_gap, gap)
        elif word_rect.x0 >= rect.x1:
            gap = word_rect.x0 - rect.x1
            right_gap = gap if right_gap is None else min(right_gap, gap)
    return left_gap is not None and right_gap is not None and left_gap < 10.0 and right_gap < 10.0


def _baseline_for_rect(rect: Any, style: dict[str, Any]) -> float:
    baseline = float(style.get("baseline_y") or rect.y1 - 1.0)
    if rect.y0 - 1.0 <= baseline <= rect.y1 + 1.0:
        return baseline
    return rect.y1 - max(0.8, rect.height * 0.18)


def _span_baseline(span: dict[str, Any], rect: Any) -> float:
    origin = span.get("origin")
    if origin and len(origin) == 2:
        return float(origin[1])
    return rect.y1 - 1.0


def _rect_from_bbox(bbox: Any) -> Any | None:
    if not bbox or len(bbox) != 4:
        return None
    import pymupdf as fitz

    return fitz.Rect(float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))


def _rect_from_word(word: Any) -> Any | None:
    if not word or len(word) < 4:
        return None
    import pymupdf as fitz

    return fitz.Rect(float(word[0]), float(word[1]), float(word[2]), float(word[3]))


def _intersection_area(first: Any, second: Any) -> float:
    overlap = first & second
    if overlap.is_empty:
        return 0.0
    return max(0.0, overlap.width) * max(0.0, overlap.height)


def _vertical_overlap_ratio(first: Any, second: Any) -> float:
    overlap = max(0.0, min(first.y1, second.y1) - max(first.y0, second.y0))
    return overlap / max(1.0, min(first.height, second.height))


def _pdf_base_font(font: str) -> str:
    lowered = font.lower()
    is_bold = any(token in lowered for token in ("bold", "black", "heavy", "semibold", "demi"))
    is_italic = any(token in lowered for token in ("italic", "oblique"))
    if any(token in lowered for token in ("courier", "mono", "consola")):
        if is_bold and is_italic:
            return "cobi"
        if is_bold:
            return "cobo"
        if is_italic:
            return "coit"
        return "cour"
    if any(token in lowered for token in ("arial", "helvetica", "calibri", "segoe")):
        if is_bold and is_italic:
            return "hebi"
        if is_bold:
            return "hebo"
        if is_italic:
            return "heit"
        return "helv"
    if is_bold and is_italic:
        return "tibi"
    if is_bold:
        return "tibo"
    if is_italic:
        return "tiit"
    return "tiro"


def _font_flags(font: str) -> list[str]:
    lowered = font.lower()
    flags = []
    if any(token in lowered for token in ("bold", "black", "heavy", "semibold", "demi")):
        flags.append("bold")
    if any(token in lowered for token in ("italic", "oblique")):
        flags.append("italic")
    return flags


def _rgb_from_pdf_color(value: Any) -> tuple[float, float, float]:
    if not isinstance(value, int):
        return (0, 0, 0)
    red = ((value >> 16) & 255) / 255
    green = ((value >> 8) & 255) / 255
    blue = (value & 255) / 255
    return (red, green, blue)


def _normalize_color(value: Any) -> tuple[float, float, float]:
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        return tuple(float(max(0, min(1, channel))) for channel in value[:3])
    return (1, 1, 1)


def _round_color(value: Any) -> list[float]:
    color = _normalize_color(value)
    return [round(channel, 4) for channel in color]


def _color_distance(first: tuple[int, int, int], second: tuple[int, int, int]) -> float:
    return sum((left - right) ** 2 for left, right in zip(first, second)) ** 0.5


def _text_key(text: str) -> str:
    return re.sub(r"\W+", "", text).lower()


