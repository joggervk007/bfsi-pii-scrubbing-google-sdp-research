from __future__ import annotations

import hashlib
import random
import re
import secrets
import string
from urllib.parse import urlsplit, urlunsplit

from faker import Faker

from .entities import AADHAAR, ADDRESS, BANK_ACCOUNT_NUMBER, CREDIT_CARD, DATE_TIME, EMAIL_ADDRESS, IFSC, ORGANIZATION, PAN, PERSON, PHONE_NUMBER, SSN, UPI_ID, URL
from .validators import verhoeff_checksum


FIRST_NAMES = ["Aarav", "Aditi", "Ananya", "Arjun", "Deepak", "Divya", "Ishaan", "Kavya", "Meera", "Neha", "Pranav", "Rahul", "Riya", "Sanjay", "Shreya", "Vikram"]
LAST_NAMES = ["Agarwal", "Bose", "Desai", "Gupta", "Iyer", "Joshi", "Kapoor", "Mehta", "Nair", "Patel", "Rao", "Sharma", "Singh", "Verma"]
BANKS = ["HDFC Bank", "ICICI Bank", "Axis Bank", "State Bank of India", "Kotak Mahindra Bank", "Federal Bank", "Canara Bank", "IDFC Bank"]
COMPANIES = [
    "Apex Foods, Inc.",
    "Northstar Foods",
    "Riverbend Inc.",
    "Summit Brands",
    "Cobalt Trading",
    "Evergreen Foods",
    "Harbor Brands",
    "Pioneer Mills",
    "Pioneer Foods Worldwide",
    "Harbor Cereal Partners",
    "Northstar Brands Group",
    "Summit Foods Worldwide",
]
IFSC_PREFIXES = ["HDFC", "ICIC", "UTIB", "SBIN", "KKBK"]
UPI_HANDLES = ["hdfc", "icici", "axis", "oksbi", "ybl", "paytm"]
STREETS = ["MG Road", "Park Street", "Linking Road", "Residency Road", "Ring Road", "Civil Lines"]
CITIES = ["Mumbai", "Pune", "Bengaluru", "Chennai", "Hyderabad", "Delhi"]
MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]


class SyntheticValueGenerator:
    def __init__(self, seed: str | None = None) -> None:
        self.seed = seed if seed is not None else secrets.token_hex(32)
        self._identity_map: dict[tuple[str, str, int], str] = {}
        self._faker_cache: dict[str, Faker] = {}

    def substitute(self, entity_type: str, original: str, max_length: int | None = None) -> str:
        key = (entity_type, _canonical_text(original), max_length or 0)
        if key not in self._identity_map:
            value = self._generate(entity_type, original)
            if max_length:
                value = self._fit_to_length(entity_type, original, value, max_length)
            if _canonical_text(value) == _canonical_text(original):
                rng = self._rng(entity_type, original + "|collision")
                faker = self._faker(entity_type, original + "|collision")
                candidates = [
                    candidate for candidate in self._candidate_values(entity_type, original, rng, faker)
                    if _canonical_text(candidate) != _canonical_text(original)
                    and (max_length is None or len(candidate) <= max_length)
                ]
                if candidates:
                    length = max_length or len(original)
                    minimum = _minimum_replacement_length(entity_type, length)
                    best = max(_length_fit_score(candidate, minimum, length) for candidate in candidates)
                    value = rng.choice([
                        candidate for candidate in candidates
                        if _length_fit_score(candidate, minimum, length) == best
                    ])
                else:
                    value = self._pattern_preserving_value(
                        original, max_length or len(original), rng
                    )
                if _canonical_text(value) == _canonical_text(original):
                    raise ValueError(f"Could not generate a distinct replacement for {entity_type}")
            self._identity_map[key] = value
        return self._identity_map[key]

    def _rng(self, entity_type: str, original: str) -> random.Random:
        digest = hashlib.sha256(f"{self.seed}|{entity_type}|{original}".encode("utf-8")).hexdigest()
        return random.Random(int(digest[:16], 16))

    def _faker(self, entity_type: str, original: str) -> Faker:
        key = f"{entity_type}|{_canonical_text(original)}"
        if key not in self._faker_cache:
            faker = Faker("en_IN")
            digest = hashlib.sha256(f"{self.seed}|faker|{key}".encode("utf-8")).hexdigest()
            faker.seed_instance(int(digest[:16], 16))
            self._faker_cache[key] = faker
        return self._faker_cache[key]

    def _generate(self, entity_type: str, original: str) -> str:
        rng = self._rng(entity_type, original)
        faker = self._faker(entity_type, original)
        if entity_type == PERSON:
            return _match_person_format(original, faker, rng)
        if entity_type == ORGANIZATION:
            return _match_organization_format(original, faker, rng)
        if entity_type == EMAIL_ADDRESS:
            return _match_email_format(original, faker, rng)
        if entity_type == PHONE_NUMBER:
            if re.fullmatch(r"\(\d{3}\)\s*\d{3}-\d{4}", original.strip()):
                return f"({rng.randint(200, 999)}) {rng.randint(200, 999)}-{rng.randint(0, 9999):04d}"
            if re.fullmatch(r"\d{3}[-.\s]\d{3}[-.\s]\d{4}", original.strip()):
                separator = re.search(r"\d{3}([-. \t])", original.strip()).group(1)
                digits = "".join(rng.choice(string.digits) for _ in range(10))
                return f"{digits[:3]}{separator}{digits[3:6]}{separator}{digits[6:]}"
            return "+91-9" + "".join(rng.choice(string.digits) for _ in range(9))
        if entity_type == ADDRESS:
            return _match_address_format(original, faker, rng)
        if entity_type == PAN:
            return "".join(rng.choice(string.ascii_uppercase) for _ in range(5)) + "".join(rng.choice(string.digits) for _ in range(4)) + rng.choice(string.ascii_uppercase)
        if entity_type == AADHAAR:
            prefix = str(rng.randint(2, 9)) + "".join(rng.choice(string.digits) for _ in range(10))
            value = prefix + verhoeff_checksum(prefix)
            return f"{value[:4]} {value[4:8]} {value[8:]}"
        if entity_type == IFSC:
            return f"{rng.choice(IFSC_PREFIXES)}0{rng.randint(0, 999999):06d}"
        if entity_type == UPI_ID:
            return f"{rng.choice(FIRST_NAMES).lower()}.{rng.randint(100, 999)}@{rng.choice(UPI_HANDLES)}"
        if entity_type == BANK_ACCOUNT_NUMBER:
            return "".join(rng.choice(string.digits) for _ in range(max(9, min(18, len(re.sub(r'\\D', '', original)) or 12))))
        if entity_type == CREDIT_CARD:
            return "4111 " + " ".join(f"{rng.randint(0, 9999):04d}" for _ in range(3))
        if entity_type == SSN:
            original_digits = re.sub(r"\D", "", original)
            while True:
                area = rng.randint(1, 899)
                if area == 666:
                    continue
                digits = f"{area:03d}{rng.randint(1, 99):02d}{rng.randint(1, 9999):04d}"
                if digits != original_digits:
                    break
            if len(original_digits) == 9:
                replacement_digits = iter(digits)
                return re.sub(r"\d", lambda _: next(replacement_digits), original.strip())
            return f"{digits[:3]}-{digits[3:5]}-{digits[5:]}"
        if entity_type == DATE_TIME:
            return _match_date_format(original, rng)
        if entity_type == URL:
            return _match_url_format(original, rng)
        return f"<{entity_type}>"

    def _fit_to_length(self, entity_type: str, original: str, value: str, max_length: int) -> str:
        max_length = max(1, max_length)
        min_length = _minimum_replacement_length(entity_type, max_length)
        if min_length <= len(value) <= max_length:
            return value
        rng = self._rng(entity_type, f"{original}|fit|{max_length}")
        faker = self._faker(entity_type, f"{original}|fit|{max_length}")
        candidates = [value, *self._candidate_values(entity_type, original, rng, faker)]
        fitting = [candidate for candidate in candidates if len(candidate) <= max_length]
        if fitting:
            best_score = max(_length_fit_score(candidate, min_length, max_length) for candidate in fitting)
            best_candidates = list(dict.fromkeys(
                candidate for candidate in fitting
                if _length_fit_score(candidate, min_length, max_length) == best_score
            ))
            return rng.choice(best_candidates)
        if entity_type == DATE_TIME:
            return _compact_date_fallback(original, rng, max_length)
        if entity_type in {EMAIL_ADDRESS, URL, SSN}:
            # Keep a complete valid value; PDF placement can compress its width.
            return value
        return self._pattern_preserving_value(original, max_length, rng)

    def _candidate_values(self, entity_type: str, original: str, rng: random.Random, faker: Faker) -> list[str]:
        if entity_type == PERSON:
            return [
                f"{first} {last}"
                for first in FIRST_NAMES
                for last in LAST_NAMES
            ] + [f"{first[0]}. {last}" for first in FIRST_NAMES for last in LAST_NAMES] + ["A Rao", "R Iyer"]
        if entity_type == ORGANIZATION:
            candidates = _organization_candidates(original, faker, rng)
            return candidates + ["Apex Inc.", "Cobalt Co.", "Northstar", "Riverbend", "Summit"]
        if entity_type == EMAIL_ADDRESS:
            return [_match_email_format(original, faker, rng) for _ in range(8)]
        if entity_type == PHONE_NUMBER:
            digits = "".join(rng.choice(string.digits) for _ in range(10))
            return [f"({digits[:3]}) {digits[3:6]}-{digits[6:]}", f"{digits[:3]}-{digits[3:6]}-{digits[6:]}", digits]
        if entity_type == ADDRESS:
            return ["12 MG Road", "45 Park St", "7 Ring Rd"]
        if entity_type == DATE_TIME:
            return [_match_date_format(original, rng)]
        if entity_type == URL:
            return [_match_url_format(original, rng) for _ in range(8)]
        if entity_type == UPI_ID:
            return ["rao@ybl", "a@upi"]
        return []

    def _pattern_preserving_value(self, original: str, max_length: int, rng: random.Random) -> str:
        alphabet = string.ascii_uppercase
        output: list[str] = []
        for char in original.strip()[:max_length]:
            if char.isdigit():
                output.append(rng.choice(string.digits))
            elif char.isalpha():
                output.append(rng.choice(alphabet if char.isupper() else string.ascii_lowercase))
            elif char.isspace():
                output.append(" ")
            else:
                output.append(char)
        if not output:
            output = [rng.choice(alphabet)]
        return "".join(output).strip()[:max_length] or output[0]


def _canonical_text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


def _minimum_replacement_length(entity_type: str, max_length: int) -> int:
    if max_length < 8:
        return 1
    ratio = 0.72 if entity_type in {ORGANIZATION, PERSON, ADDRESS, EMAIL_ADDRESS, URL} else 0.55
    return max(1, int(max_length * ratio))


def _length_fit_score(candidate: str, min_length: int, max_length: int) -> tuple[int, int]:
    length = len(candidate)
    meets_minimum = 1 if length >= min_length else 0
    return (meets_minimum, -abs(max_length - length))


def _match_person_format(original: str, faker: Faker, rng: random.Random) -> str:
    stripped = original.strip()
    if re.fullmatch(r"Mr\.\s+[A-Z][a-z]+", stripped):
        return f"Mr. {rng.choice(LAST_NAMES)}"
    if re.fullmatch(r"Ms\.\s+[A-Z][a-z]+", stripped):
        return f"Ms. {rng.choice(LAST_NAMES)}"
    if len(stripped.split()) == 1:
        return rng.choice(FIRST_NAMES if stripped[:1].isupper() else [name.lower() for name in FIRST_NAMES])
    return faker.name()


def _match_organization_format(original: str, faker: Faker, rng: random.Random) -> str:
    stripped = original.strip()
    if re.search(r"\bbank\b", stripped, re.IGNORECASE):
        return rng.choice(BANKS)
    if re.search(r"\b(inc|inc\.|company|corp|corporation|brands|foods|mills|s\.a\.|sarl|snc)\b", stripped, re.IGNORECASE):
        replacement = rng.choice(COMPANIES + [faker.company()])
        if stripped.endswith(".") and not replacement.endswith("."):
            replacement += "."
        return replacement
    if len(stripped) <= 4 and stripped.isupper():
        return "".join(rng.choice(string.ascii_uppercase) for _ in range(len(stripped)))
    if len(stripped.split()) == 1:
        return rng.choice(["Apex", "Cobalt", "Summit", "Pioneer", "Harbor"])
    return rng.choice(_organization_candidates(stripped, faker, rng))


def _organization_candidates(original: str, faker: Faker, rng: random.Random) -> list[str]:
    stripped = original.strip()
    if re.search(r"\bbank\b", stripped, re.IGNORECASE):
        return BANKS
    candidates = list(COMPANIES)
    if re.search(r"\b(cereal|partners|worldwide|global|international)\b", stripped, re.IGNORECASE):
        candidates.extend(
            [
                "Harvest Partners Worldwide",
                "Cobalt Partners Worldwide",
                "Pioneer Cereal Partners",
                "Summit Cereal Worldwide",
                "Northstar Global Foods",
            ]
        )
    for _ in range(12):
        candidates.append(faker.company())
    rng.shuffle(candidates)
    return candidates


def _match_email_format(original: str, faker: Faker, rng: random.Random) -> str:
    stripped = original.strip()
    local, _, domain = stripped.partition("@")
    public_domains = {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com", "aol.com", "live.com"}
    if domain.lower() not in public_domains:
        domain = _synthetic_hostname(domain, rng) if domain and "." in domain else "gmail.com"
    local = re.sub(r"[A-Za-z]+|[0-9]+", lambda m: _similar_token(m.group(), rng, names=True), local or "customer")
    return f"{local}@{domain}"


def _similar_token(template: str, rng: random.Random, names: bool = False) -> str:
    if template.isdigit():
        value = "".join(rng.choice(string.digits) for _ in template)
        return value if value != template else str((int(value) + 1) % (10 ** len(value))).zfill(len(value))
    words = (FIRST_NAMES + LAST_NAMES + [first + last for first in FIRST_NAMES for last in LAST_NAMES]) if names else ["apex", "nova", "axis", "core", "data", "info", "cobalt", "summit", "riverbend", "harbor", "pioneer", "online", "client", "account", "portal", "cards", "loans", "funds", "plans", "login", "users", "services"]
    choices = [word for word in words if len(word) == len(template) and word.casefold() != template.casefold()]
    if choices:
        value = rng.choice(choices)
    else:
        pieces = rng.sample(words, min(3, len(words)))
        value = ("".join(pieces) * (len(template) // len("".join(pieces)) + 1))[:len(template)]
    if value.casefold() == template.casefold():
        value = ("a" if template[0].lower() != "a" else "r") + value[1:]
    return _match_case(template, value)


def _synthetic_hostname(host: str, rng: random.Random) -> str:
    labels = host.split(".")
    if len(labels) < 2:
        labels = [host or "portal", "com"]
    suffix = labels[-1]
    if suffix.lower() in {"test", "invalid", "example", "localhost"}:
        suffix = _match_case(suffix, "com")
    output = [label if label.lower() == "www" else re.sub(r"[A-Za-z]+|[0-9]+", lambda m: _similar_token(m.group(), rng), label) for label in labels[:-1]]
    return ".".join([*output, suffix])


def _match_url_format(original: str, rng: random.Random) -> str:
    value = original.strip()
    has_scheme = "://" in value
    parsed = urlsplit(value if has_scheme else "//" + value)
    hostname = _synthetic_hostname(parsed.hostname or "portal.com", rng)
    if parsed.port:
        hostname += f":{parsed.port}"
    replace_tokens = lambda text: re.sub(r"[A-Za-z]+|[0-9]+", lambda m: _similar_token(m.group(), rng), text)
    output = urlunsplit((parsed.scheme, hostname, replace_tokens(parsed.path), replace_tokens(parsed.query), replace_tokens(parsed.fragment)))
    return output if has_scheme else output.removeprefix("//")


def _match_address_format(original: str, faker: Faker, rng: random.Random) -> str:
    stripped = original.strip()
    if "," in stripped:
        return f"{rng.randint(10, 299)}, {rng.choice(STREETS)}, {faker.city()}"
    if re.search(r"\d", stripped):
        return f"{rng.randint(10, 299)} {rng.choice(STREETS)}"
    return f"{rng.choice(STREETS)}, {faker.city()}"


def _match_date_format(original: str, rng: random.Random) -> str:
    stripped = original.strip()
    month = rng.choice(MONTHS)
    short_month = month[:3]
    day = rng.randint(1, 28)
    year = rng.randint(1990, 2024)
    relative_days = re.fullmatch(r"(?i)(in|within)\s+(\d+)\s+days?", stripped)
    if relative_days:
        return _relative_days_replacement(relative_days, rng)
    ordinal = re.fullmatch(r"(?i)([A-Za-z]+)\s+(\d{1,2})(st|nd|rd|th)\s+(\d{4})", stripped)
    if ordinal:
        month_value = _match_case(ordinal.group(1), _month_that_fits(len(ordinal.group(1)), rng))
        new_day = _different_int(int(ordinal.group(2)), 1, 9 if len(ordinal.group(2)) == 1 else 28, rng)
        suffix = _match_case(ordinal.group(3), _ordinal_suffix(new_day))
        return f"{month_value} {new_day}{suffix} {year}"
    day_ordinal = re.fullmatch(r"(?i)(\d{1,2})(st|nd|rd|th)\s+([A-Za-z]+)\s+(\d{4})", stripped)
    if day_ordinal:
        new_day = _different_int(int(day_ordinal.group(1)), 1 if len(day_ordinal.group(1)) == 1 else 10, 9 if len(day_ordinal.group(1)) == 1 else 28, rng)
        suffix = _match_case(day_ordinal.group(2), _ordinal_suffix(new_day))
        month_value = _match_case(day_ordinal.group(3), _month_that_fits(len(day_ordinal.group(3)), rng))
        return f"{new_day}{suffix} {month_value} {year}"
    numeric_with_suffix = re.fullmatch(r"(\d{1,2})([/-])(\d{1,2})\2(\d{4})(\s*\|)?", stripped)
    if numeric_with_suffix:
        separator = numeric_with_suffix.group(2)
        suffix = numeric_with_suffix.group(5) or ""
        return f"{rng.randint(1, 28):02d}{separator}{rng.randint(1, 12):02d}{separator}{year}{suffix}"
    if re.fullmatch(r"\d{1,2}\s+[A-Za-z]{3},\s+\d{4}", stripped):
        return f"{day:02d} {short_month}, {year}"
    if re.fullmatch(r"\d{1,2}\s+[A-Za-z]+,\s+\d{4}", stripped):
        original_month = re.search(r"\d{1,2}\s+([A-Za-z]+),", stripped).group(1)
        month_value = _month_that_fits(len(original_month), rng)
        return f"{day:02d} {month_value}, {year}"
    if re.fullmatch(r"\d{1,2}\s+[A-Za-z]{3}\s+\d{4}", stripped):
        return f"{day:02d} {short_month} {year}"
    if re.fullmatch(r"\d{1,2}\s+[A-Za-z]+\s+\d{4}", stripped):
        original_month = re.search(r"\d{1,2}\s+([A-Za-z]+)\s+", stripped).group(1)
        month_value = _month_that_fits(len(original_month), rng)
        return f"{day:02d} {month_value} {year}"
    if re.fullmatch(r"[A-Za-z]+\s+\d{4}", stripped):
        original_month = stripped.split()[0]
        month_value = short_month if len(original_month) == 3 else _month_that_fits(len(original_month), rng)
        return f"{month_value} {year}"
    if re.fullmatch(r"[A-Za-z]+\s+\d{1,2},\s+\d{4}", stripped):
        original_month = stripped.split()[0]
        month_value = short_month if len(original_month) == 3 else _month_that_fits(len(original_month), rng)
        return f"{month_value} {day}, {year}"
    if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{2}", stripped):
        return f"{rng.randint(1, 12):02d}/{day:02d}/{year % 100:02d}"
    if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", stripped):
        return f"{rng.randint(1, 12):02d}/{day:02d}/{year}"
    if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", stripped):
        return f"{year}-{rng.randint(1, 12):02d}-{day:02d}"
    if re.fullmatch(r"\d{4}", stripped):
        return str(year)
    return f"{month} {year}"


def _month_that_fits(max_length: int, rng: random.Random) -> str:
    candidates = [month for month in MONTHS if len(month) <= max_length]
    if not candidates:
        return rng.choice(MONTHS)[:max_length]
    longest = max(len(month) for month in candidates)
    return rng.choice([month for month in candidates if len(month) == longest])


def _compact_date_fallback(original: str, rng: random.Random, max_length: int) -> str:
    stripped = original.strip()
    day = rng.randint(1, 28)
    year = rng.randint(1990, 2024)
    if re.search(r"(?i)\b(in|within)\s+\d+\s+days?\b", stripped):
        match = re.search(r"(?i)\b(in|within)\s+(\d+)\s+days?\b", stripped)
        value = _relative_days_replacement(match, rng)
        return value[:max_length]
    if re.search(r"(?i)([A-Za-z]+\s+\d{1,2}(st|nd|rd|th)|\d{1,2}(st|nd|rd|th)\s+[A-Za-z]+)\s+\d{4}", stripped):
        value = _match_date_format(stripped, rng)
        return value[:max_length]
    if re.search(r"\d{1,2}[/-]\d{1,2}[/-]\d{4}", stripped):
        value = _match_date_format(stripped, rng)
        return value[:max_length]
    if max_length >= 12 and re.search(r"\d{1,2}\s+[A-Za-z]{3},\s+\d{4}", stripped):
        return f"{day:02d} {rng.choice(MONTHS)[:3]}, {year}"
    if max_length >= 9 and re.search(r"[A-Za-z]+\s+\d{4}", stripped):
        return f"{_month_that_fits(max_length - 5, rng)} {year}"
    if max_length >= 8:
        return f"{rng.randint(1, 12):02d}/{day:02d}/{year % 100:02d}"
    if max_length >= 4:
        return str(year)
    return str(year)[-max_length:]


def _ordinal_suffix(day: int) -> str:
    if 10 <= day % 100 <= 20:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")


def _match_case(template: str, value: str) -> str:
    if template.isupper():
        return value.upper()
    if template.islower():
        return value.lower()
    return value[:1].upper() + value[1:].lower()


def _relative_days_replacement(match: re.Match[str], rng: random.Random) -> str:
    prefix = _match_case(match.group(1), match.group(1).lower())
    digits = len(match.group(2))
    if digits == 1:
        days = _different_int(int(match.group(2)), 2, 9, rng)
    else:
        lower = 10 ** (digits - 1)
        upper = min((10**digits) - 1, 90)
        days = _different_int(int(match.group(2)), lower, upper, rng)
    suffix = "DAYS" if match.group(0).isupper() else "days"
    return f"{prefix} {days} {suffix}"


def _different_int(original: int, lower: int, upper: int, rng: random.Random) -> int:
    if lower >= upper:
        return lower
    value = rng.randint(lower, upper)
    if value == original:
        value = lower if original != lower else upper
    return value
