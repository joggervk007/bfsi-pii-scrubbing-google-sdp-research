from __future__ import annotations

from .entities import GOOGLE_TO_ENTITY, Finding


BUILT_IN_INFOTYPES = [
    "PERSON_NAME",
    "ORGANIZATION_NAME",
    "STREET_ADDRESS",
    "LOCATION",
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "DATE",
    "CREDIT_CARD_NUMBER",
    "US_SOCIAL_SECURITY_NUMBER",
    "URL",
]


CUSTOM_INFOTYPES = [
    {"info_type": {"name": "INDIA_PAN"}, "regex": {"pattern": r"\b[A-Z]{5}[0-9]{4}[A-Z]\b"}},
    {"info_type": {"name": "INDIA_AADHAAR"}, "regex": {"pattern": r"\b[2-9][0-9]{3}[ -]?[0-9]{4}[ -]?[0-9]{4}\b"}},
    {"info_type": {"name": "INDIA_UPI_ID"}, "regex": {"pattern": r"\b[\w.-]{2,64}@[a-zA-Z][a-zA-Z0-9]{2,64}\b"}},
    {"info_type": {"name": "INDIA_IFSC"}, "regex": {"pattern": r"\b[A-Z]{4}0[A-Z0-9]{6}\b"}},
    {"info_type": {"name": "BANK_ACCOUNT_NUMBER"}, "regex": {"pattern": r"\b[0-9]{9,18}\b"}},
]


LIKELIHOOD_SCORE = {
    "LIKELIHOOD_UNSPECIFIED": 0.0,
    "VERY_UNLIKELY": 0.1,
    "UNLIKELY": 0.25,
    "POSSIBLE": 0.5,
    "LIKELY": 0.75,
    "VERY_LIKELY": 0.95,
}


class GoogleSdpInspector:
    def __init__(self, project_id: str, location: str = "global", timeout_seconds: float = 30.0, min_likelihood: str = "POSSIBLE") -> None:
        import google.cloud.dlp_v2 as dlp_v2

        if min_likelihood not in LIKELIHOOD_SCORE:
            raise ValueError(f"Unsupported minimum likelihood: {min_likelihood}")
        self.min_likelihood = min_likelihood
        self.project_id = project_id
        self.location = location
        self.timeout_seconds = timeout_seconds
        self.client = dlp_v2.DlpServiceClient()
        self.parent = f"projects/{project_id}/locations/{location}"

    def inspect_text(self, text: str, page_number: int = 1, *, raw_responses: list[dict] | None = None) -> list[Finding]:
        import google.cloud.dlp_v2 as dlp_v2

        inspect_config = {
            "info_types": [{"name": name} for name in BUILT_IN_INFOTYPES],
            "custom_info_types": CUSTOM_INFOTYPES,
            "include_quote": True,
            "min_likelihood": dlp_v2.Likelihood[getattr(self, "min_likelihood", "POSSIBLE")],
            "limits": {"max_findings_per_request": 0},
        }
        response = self.client.inspect_content(
            request={
                "parent": self.parent,
                "inspect_config": inspect_config,
                "item": {"value": text},
            },
            timeout=self.timeout_seconds,
        )
        raw_entry = None
        if raw_responses is not None:
            from google.protobuf.json_format import MessageToDict

            # Capture Google's complete response before mapping or filtering findings.
            raw_entry = {
                "page_number": page_number,
                "response": MessageToDict(
                    dlp_v2.InspectContentResponse.pb(response),
                    preserving_proto_field_name=True,
                ),
                "raw_finding_count": len(response.result.findings),
            }
            raw_responses.append(raw_entry)
        findings: list[Finding] = []
        for item in response.result.findings:
            info_type = item.info_type.name
            location = _codepoint_location(item, text)
            likelihood = item.likelihood.name
            quote = item.quote
            if not quote:
                continue
            findings.append(
                Finding(
                    entity_type=GOOGLE_TO_ENTITY.get(info_type, info_type),
                    info_type=info_type,
                    text=quote,
                    page_number=page_number,
                    start=location[0],
                    end=location[1],
                    likelihood=likelihood,
                    score=LIKELIHOOD_SCORE.get(likelihood, 0.0),
                    source="google-sdp",
                )
            )
        processed = _dedupe_findings(findings)
        if raw_entry is not None:
            raw_entry["processed_finding_count"] = len(processed)
        return processed


def _codepoint_location(finding: object, text: str = "") -> tuple[int | None, int | None]:
    try:
        ranges = finding.location.content_locations[0].record_location.field_id.name
        if ranges:
            return None, None
    except Exception:
        pass
    try:
        codepoint_range = finding.location.codepoint_range
        if codepoint_range.start or codepoint_range.end:
            return int(codepoint_range.start), int(codepoint_range.end)
    except Exception:
        pass
    try:
        byte_range = finding.location.byte_range
        if text and (byte_range.start or byte_range.end):
            encoded = text.encode("utf-8")
            return (len(encoded[:byte_range.start].decode("utf-8")),
                    len(encoded[:byte_range.end].decode("utf-8")))
    except Exception:
        pass
    return None, None


def _dedupe_findings(findings: list[Finding]) -> list[Finding]:
    output: list[Finding] = []
    seen: set[tuple[int, str, str, int | None, int | None]] = set()
    for finding in _remove_overlapping_findings(findings):
        key = (finding.page_number, finding.entity_type, finding.text, finding.start, finding.end)
        if key in seen:
            continue
        seen.add(key)
        output.append(finding)
    return output


def _remove_overlapping_findings(findings: list[Finding]) -> list[Finding]:
    priority = {
        "EMAIL_ADDRESS": 100,
        "PHONE_NUMBER": 95,
        "INDIA_PAN": 95,
        "INDIA_AADHAAR": 95,
        "INDIA_IFSC": 95,
        "INDIA_UPI_ID": 90,
        "CREDIT_CARD_NUMBER": 90,
        "US_SOCIAL_SECURITY_NUMBER": 95,
        "PERSON_NAME": 50,
    }
    selected: list[Finding] = []
    ordered = sorted(
        findings,
        key=lambda item: (
            item.page_number,
            -len(item.text),
            -(item.score * 100 + priority.get(item.info_type, 0)),
        ),
    )
    for finding in ordered:
        if finding.start is None or finding.end is None:
            selected.append(finding)
            continue
        if any(
            existing.page_number == finding.page_number
            and existing.start is not None
            and existing.end is not None
            and max(existing.start, finding.start) < min(existing.end, finding.end)
            for existing in selected
        ):
            continue
        selected.append(finding)
    return sorted(selected, key=lambda item: (item.page_number, item.start or -1, item.end or -1))
