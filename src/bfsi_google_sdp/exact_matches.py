from dataclasses import replace
import re

from .entities import Finding


def expand_exact_matches(findings: list[Finding], pages: list[str]) -> list[Finding]:
    """Extend detected values to other exact, whole-value occurrences.

    Added occurrences are local findings, with no Google likelihood or score.
    Existing full-value classifications take precedence; shorter contained findings
    are superseded by a complete known value.
    """
    output = list(findings)
    seeds = {}
    occupied: dict[int, list[tuple[int, int]]] = {}
    for finding in findings:
        if finding.start is not None and finding.end is not None:
            occupied.setdefault(finding.page_number, []).append((finding.start, finding.end))
        if finding.text.strip():
            seeds.setdefault((finding.entity_type, finding.text), finding)
    for (_, value), seed in sorted(seeds.items(), key=lambda item: -len(item[0][1])):
        # Don't propagate short tokens into longer names or identifiers.
        pattern = (r"(?<!\w)" if re.match(r"\w", value[0]) else "") + re.escape(value)
        pattern += r"(?!\w)" if re.match(r"\w", value[-1]) else ""
        for page_number, text in enumerate(pages, 1):
            spans = occupied.setdefault(page_number, [])
            for match in re.finditer(pattern, text):
                start, end = match.span()
                overlaps = [(left, right) for left, right in spans if max(start, left) < min(end, right)]
                if overlaps:
                    # A full known name supersedes a shorter classification inside it,
                    # such as PERSON_NAME "TATA" inside "TATA STARBUCKS".
                    if not all(start <= left and right <= end and (left, right) != (start, end)
                               for left, right in overlaps):
                        continue
                    output = [f for f in output if not (
                        f.page_number == page_number and (f.start, f.end) in overlaps
                    )]
                    spans[:] = [span for span in spans if span not in overlaps]
                # Findings without offsets still represent detections, not local additions.
                if any(f.page_number == page_number and f.text == value and f.start is None for f in findings):
                    continue
                output.append(replace(seed, page_number=page_number, start=start, end=end,
                                      source="local-exact-match", likelihood="NOT_SCORED", score=0.0))
                spans.append((start, end))
    return sorted(output, key=lambda f: (f.page_number, f.start if f.start is not None else -1))
