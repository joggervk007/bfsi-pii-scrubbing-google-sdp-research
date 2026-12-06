from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Any


GIB = 1024**3
TIB = 1024**4
DEFAULT_FREE_TIER_BYTES = GIB
DEFAULT_CONTENT_INSPECT_FIRST_TIER_USD_PER_GIB = 3.00
DEFAULT_CONTENT_INSPECT_SECOND_TIER_USD_PER_GIB = 2.00
MIN_BILLABLE_BYTES_PER_REQUEST = 1024
DEFAULT_USD_INR_RATE = 94.49


@dataclass(frozen=True)
class CostEstimate:
    inspected_bytes: int
    billable_bytes: int
    month: str
    monthly_billable_before: int
    monthly_billable_after: int
    free_tier_bytes: int
    free_tier_remaining_before: int
    estimated_current_file_cost_usd: float
    estimated_current_file_cost_inr: float
    estimated_month_to_date_cost_usd: float
    estimated_month_to_date_cost_inr: float
    usd_to_inr_rate: float
    pricing_basis: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "inspected_bytes": self.inspected_bytes,
            "billable_bytes": self.billable_bytes,
            "month": self.month,
            "monthly_billable_before": self.monthly_billable_before,
            "monthly_billable_after": self.monthly_billable_after,
            "free_tier_bytes": self.free_tier_bytes,
            "free_tier_remaining_before": self.free_tier_remaining_before,
            "estimated_current_file_cost_usd": round(self.estimated_current_file_cost_usd, 8),
            "estimated_current_file_cost_inr": round(self.estimated_current_file_cost_inr, 6),
            "estimated_month_to_date_cost_usd": round(self.estimated_month_to_date_cost_usd, 8),
            "estimated_month_to_date_cost_inr": round(self.estimated_month_to_date_cost_inr, 6),
            "usd_to_inr_rate": self.usd_to_inr_rate,
            "pricing_basis": self.pricing_basis,
        }


class PricingStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def estimate_and_record(
        self,
        *,
        filename: str,
        inspected_bytes: int,
        billable_bytes: int,
        request_count: int,
        finding_count: int,
        replacement_count: int,
    ) -> CostEstimate:
        month = current_month()
        before = self.monthly_billable_bytes(month)
        current_cost = estimate_content_inspect_cost(before, before + billable_bytes)
        after = before + billable_bytes
        month_cost = estimate_content_inspect_cost(0, after)
        usd_to_inr_rate = get_usd_inr_rate()
        estimate = CostEstimate(
            inspected_bytes=inspected_bytes,
            billable_bytes=billable_bytes,
            month=month,
            monthly_billable_before=before,
            monthly_billable_after=after,
            free_tier_bytes=DEFAULT_FREE_TIER_BYTES,
            free_tier_remaining_before=max(0, DEFAULT_FREE_TIER_BYTES - before),
            estimated_current_file_cost_usd=current_cost,
            estimated_current_file_cost_inr=current_cost * usd_to_inr_rate,
            estimated_month_to_date_cost_usd=month_cost,
            estimated_month_to_date_cost_inr=month_cost * usd_to_inr_rate,
            usd_to_inr_rate=usd_to_inr_rate,
            pricing_basis=(
                "Google Sensitive Data Protection content.inspect estimate: first 1 GiB per month free; "
                "$3/GiB from 1 GiB to 1 TiB; $2/GiB above 1 TiB; minimum 1 KB per inspect request. "
                f"INR estimate uses {usd_to_inr_rate} INR per USD. "
                "Local PDF redaction and synthetic replacement are not Google SDP transformations."
            ),
        )
        self.record_usage(
            filename=filename,
            month=month,
            inspected_bytes=inspected_bytes,
            billable_bytes=billable_bytes,
            request_count=request_count,
            finding_count=finding_count,
            replacement_count=replacement_count,
            estimated_cost_usd=current_cost,
            estimated_cost_inr=current_cost * usd_to_inr_rate,
            usd_to_inr_rate=usd_to_inr_rate,
        )
        return estimate

    def monthly_billable_bytes(self, month: str) -> int:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute("select coalesce(sum(billable_bytes), 0) from usage_events where month = ?", (month,)).fetchone()
        return int(row[0] or 0)

    def totals(self) -> dict[str, Any]:
        month = current_month()
        with sqlite3.connect(self.db_path) as conn:
            month_row = conn.execute(
                "select count(*), coalesce(sum(billable_bytes), 0), coalesce(sum(estimated_cost_usd), 0), coalesce(sum(estimated_cost_inr), 0) from usage_events where month = ?",
                (month,),
            ).fetchone()
            all_row = conn.execute(
                "select count(*), coalesce(sum(billable_bytes), 0), coalesce(sum(estimated_cost_usd), 0), coalesce(sum(estimated_cost_inr), 0) from usage_events"
            ).fetchone()
        return {
            "month": month,
            "month_files": int(month_row[0] or 0),
            "month_billable_bytes": int(month_row[1] or 0),
            "month_estimated_cost_usd": round(float(month_row[2] or 0), 8),
            "month_estimated_cost_inr": round(float(month_row[3] or 0), 6),
            "all_files": int(all_row[0] or 0),
            "all_billable_bytes": int(all_row[1] or 0),
            "all_estimated_cost_usd": round(float(all_row[2] or 0), 8),
            "all_estimated_cost_inr": round(float(all_row[3] or 0), 6),
        }

    def record_usage(
        self,
        *,
        filename: str,
        month: str,
        inspected_bytes: int,
        billable_bytes: int,
        request_count: int,
        finding_count: int,
        replacement_count: int,
        estimated_cost_usd: float,
        estimated_cost_inr: float,
        usd_to_inr_rate: float,
    ) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                insert into usage_events (
                    created_at, month, filename, inspected_bytes, billable_bytes,
                    request_count, finding_count, replacement_count, estimated_cost_usd,
                    estimated_cost_inr, usd_to_inr_rate
                )
                values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    datetime.now(timezone.utc).isoformat(),
                    month,
                    filename,
                    inspected_bytes,
                    billable_bytes,
                    request_count,
                    finding_count,
                    replacement_count,
                    estimated_cost_usd,
                    estimated_cost_inr,
                    usd_to_inr_rate,
                ),
            )

    def _init_db(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                create table if not exists usage_events (
                    id integer primary key autoincrement,
                    created_at text not null,
                    month text not null,
                    filename text not null,
                    inspected_bytes integer not null,
                    billable_bytes integer not null,
                    request_count integer not null,
                    finding_count integer not null,
                    replacement_count integer not null,
                    estimated_cost_usd real not null,
                    estimated_cost_inr real not null default 0,
                    usd_to_inr_rate real not null default 94.49
                )
                """
            )
            columns = {row[1] for row in conn.execute("pragma table_info(usage_events)").fetchall()}
            if "estimated_cost_inr" not in columns:
                conn.execute("alter table usage_events add column estimated_cost_inr real not null default 0")
            if "usd_to_inr_rate" not in columns:
                conn.execute("alter table usage_events add column usd_to_inr_rate real not null default 94.49")


def estimate_pdf_content_inspect_usage(pages: list[str]) -> dict[str, int]:
    non_empty_pages = [page for page in pages if page.strip()]
    inspected_bytes = sum(len(page.encode("utf-8")) for page in non_empty_pages)
    billable_bytes = sum(max(MIN_BILLABLE_BYTES_PER_REQUEST, len(page.encode("utf-8"))) for page in non_empty_pages)
    return {
        "request_count": len(non_empty_pages),
        "inspected_bytes": inspected_bytes,
        "billable_bytes": billable_bytes,
    }


def estimate_content_inspect_cost(start_billable_bytes: int, end_billable_bytes: int) -> float:
    if end_billable_bytes <= start_billable_bytes:
        return 0.0
    charged_start = max(start_billable_bytes, DEFAULT_FREE_TIER_BYTES)
    charged_end = max(end_billable_bytes, DEFAULT_FREE_TIER_BYTES)
    if charged_end <= charged_start:
        return 0.0

    first_tier_start = min(charged_start, TIB)
    first_tier_end = min(charged_end, TIB)
    first_tier_cost = max(0, first_tier_end - first_tier_start) / GIB * DEFAULT_CONTENT_INSPECT_FIRST_TIER_USD_PER_GIB
    second_tier_cost = max(0, charged_end - max(charged_start, TIB)) / GIB * DEFAULT_CONTENT_INSPECT_SECOND_TIER_USD_PER_GIB
    return first_tier_cost + second_tier_cost


def current_month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def get_usd_inr_rate() -> float:
    raw = os.environ.get("USD_INR_RATE")
    if raw:
        try:
            return float(raw)
        except ValueError:
            pass
    return DEFAULT_USD_INR_RATE
