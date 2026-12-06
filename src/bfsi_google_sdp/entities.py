from __future__ import annotations

from dataclasses import dataclass


AADHAAR = "AADHAAR"
PAN = "PAN"
UPI_ID = "UPI_ID"
IFSC = "IFSC"
BANK_ACCOUNT_NUMBER = "BANK_ACCOUNT_NUMBER"
ADDRESS = "ADDRESS"
ORGANIZATION = "ORGANIZATION"
PERSON = "PERSON"
EMAIL_ADDRESS = "EMAIL_ADDRESS"
PHONE_NUMBER = "PHONE_NUMBER"
DATE_TIME = "DATE_TIME"
CREDIT_CARD = "CREDIT_CARD"
SSN = "SSN"
URL = "URL"


GOOGLE_TO_ENTITY = {
    "PERSON_NAME": PERSON,
    "FIRST_NAME": PERSON,
    "LAST_NAME": PERSON,
    "ORGANIZATION_NAME": ORGANIZATION,
    "STREET_ADDRESS": ADDRESS,
    "LOCATION": ADDRESS,
    "EMAIL_ADDRESS": EMAIL_ADDRESS,
    "PHONE_NUMBER": PHONE_NUMBER,
    "DATE": DATE_TIME,
    "DATE_OF_BIRTH": DATE_TIME,
    "CREDIT_CARD_NUMBER": CREDIT_CARD,
    "US_SOCIAL_SECURITY_NUMBER": SSN,
    "URL": URL,
    "INDIA_PAN": PAN,
    "INDIA_AADHAAR": AADHAAR,
    "INDIA_UPI_ID": UPI_ID,
    "INDIA_IFSC": IFSC,
    "BANK_ACCOUNT_NUMBER": BANK_ACCOUNT_NUMBER,
}


ANNOTATION_LABEL_MAP = {
    "ORGANISATION / COMPANY": ORGANIZATION,
    "ORGANIZATION / COMPANY": ORGANIZATION,
    "PHYSICAL ADDRESS": ADDRESS,
    "PHONE NUMBER": PHONE_NUMBER,
    "PERSON NAME": PERSON,
    "EMAIL ADDRESS": EMAIL_ADDRESS,
    "DATE": DATE_TIME,
    "CREDIT / DEBIT CARD NUMBER": CREDIT_CARD,
    "SOCIAL SECURITY NUMBER (SSN)": SSN,
    "SOCIAL SECURITY NUMBER": SSN,
    "US_SOCIAL_SECURITY_NUMBER": SSN,
    "SSN": SSN,
    "AADHAAR NUMBER": AADHAAR,
    "AADHAAR": AADHAAR,
    "PAN": PAN,
    "UPI ID": UPI_ID,
    "IFSC CODE": IFSC,
    "IFSC": IFSC,
    "BANK ACCOUNT NUMBER": BANK_ACCOUNT_NUMBER,
    "ACCOUNT NUMBER": BANK_ACCOUNT_NUMBER,
}


@dataclass(frozen=True)
class Finding:
    entity_type: str
    info_type: str
    text: str
    page_number: int
    start: int | None
    end: int | None
    likelihood: str
    score: float
    source: str

    def as_dict(self) -> dict[str, object]:
        return {
            "entity_type": self.entity_type,
            "info_type": self.info_type,
            "text": self.text,
            "page_number": self.page_number,
            "start": self.start,
            "end": self.end,
            "likelihood": self.likelihood,
            "score": round(self.score, 4),
            "source": self.source,
        }
