"""Utilities for normalising the intentionally messy Monday.com board data."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

from dateutil import parser as dateparser

# ── Null-like sentinel values ────────────────────────────────────────
_NULL_STRINGS = frozenset({
    "", "-", "--", "n/a", "na", "N/A", "NA", "null", "NULL", "none", "None",
    "NONE", "undefined", "TBD", "tbd", "#N/A", "#REF!", ".", "...",
})


def is_null(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and value.strip() in _NULL_STRINGS:
        return True
    return False


def clean_null(value: Any) -> Any:
    """Return None for null-like values, otherwise return unchanged."""
    return None if is_null(value) else value


# ── Number / currency parsing ────────────────────────────────────────
_CURRENCY_RE = re.compile(r"[^\d.\-+eE]")
_SUFFIX_MULTIPLIERS = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}


def parse_number(value: Any) -> float | None:
    """Parse a messy numeric / currency string to float.

    Handles: "$1,234.56", "1.2M", "500K", "  $12,000 ", negative values, etc.
    """
    if is_null(value):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None

    s = value.strip().lower()
    if s in _NULL_STRINGS:
        return None

    multiplier = 1
    for suffix, mult in _SUFFIX_MULTIPLIERS.items():
        if s.endswith(suffix):
            multiplier = mult
            s = s[:-1]
            break

    cleaned = _CURRENCY_RE.sub("", s)
    if not cleaned:
        return None
    try:
        return float(cleaned) * multiplier
    except ValueError:
        return None


# ── Date parsing ─────────────────────────────────────────────────────

def parse_date(value: Any) -> datetime | None:
    """Attempt to parse a date from varied formats.

    Handles ISO-8601, US/EU formats, abbreviated month names, timestamps.
    """
    if is_null(value):
        return None
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        return None
    s = value.strip()
    if s.lower() in _NULL_STRINGS:
        return None
    try:
        return dateparser.parse(s, fuzzy=True)
    except (ValueError, OverflowError):
        return None


# ── Status normalization ─────────────────────────────────────────────
_STATUS_MAP: dict[str, str] = {
    "won": "Won",
    "closed won": "Won",
    "closed-won": "Won",
    "lost": "Lost",
    "closed lost": "Lost",
    "closed-lost": "Lost",
    "open": "Open",
    "active": "Open",
    "in progress": "In Progress",
    "in-progress": "In Progress",
    "wip": "In Progress",
    "pending": "Pending",
    "on hold": "On Hold",
    "on-hold": "On Hold",
    "cancelled": "Cancelled",
    "canceled": "Cancelled",
    "new": "New",
    "qualified": "Qualified",
    "proposal": "Proposal",
    "negotiation": "Negotiation",
    "discovery": "Discovery",
    "completed": "Completed",
    "done": "Completed",
    "closed": "Closed",
}


def normalize_status(value: Any) -> str | None:
    if is_null(value):
        return None
    s = str(value).strip().lower()
    return _STATUS_MAP.get(s, value.strip().title())


# ── Sector / industry normalization ──────────────────────────────────
_SECTOR_MAP: dict[str, str] = {
    "energy": "Energy",
    "oil": "Energy",
    "oil & gas": "Energy",
    "oil and gas": "Energy",
    "renewable": "Energy",
    "renewables": "Energy",
    "tech": "Technology",
    "technology": "Technology",
    "it": "Technology",
    "software": "Technology",
    "saas": "Technology",
    "healthcare": "Healthcare",
    "health": "Healthcare",
    "medical": "Healthcare",
    "pharma": "Healthcare",
    "pharmaceutical": "Healthcare",
    "finance": "Finance",
    "financial": "Finance",
    "banking": "Finance",
    "fintech": "Finance",
    "manufacturing": "Manufacturing",
    "industrial": "Manufacturing",
    "retail": "Retail",
    "ecommerce": "Retail",
    "e-commerce": "Retail",
    "education": "Education",
    "edtech": "Education",
    "real estate": "Real Estate",
    "realestate": "Real Estate",
    "property": "Real Estate",
    "construction": "Construction",
    "telecom": "Telecommunications",
    "telecommunications": "Telecommunications",
    "media": "Media",
    "entertainment": "Media",
    "automotive": "Automotive",
    "auto": "Automotive",
    "logistics": "Logistics",
    "supply chain": "Logistics",
    "transportation": "Logistics",
    "government": "Government",
    "public sector": "Government",
    "defense": "Defense",
    "defence": "Defense",
    "agriculture": "Agriculture",
    "agri": "Agriculture",
    "food": "Food & Beverage",
    "food & beverage": "Food & Beverage",
    "food and beverage": "Food & Beverage",
    "hospitality": "Hospitality",
    "travel": "Hospitality",
}


def normalize_sector(value: Any) -> str | None:
    if is_null(value):
        return None
    s = str(value).strip().lower()
    return _SECTOR_MAP.get(s, value.strip().title())


# ── Bulk cleaning for board item data ────────────────────────────────

def clean_item_values(item: dict[str, Any]) -> dict[str, Any]:
    """Best-effort clean of a single board item's column values.

    Applies null cleaning to every field and attempts type-specific
    normalisation for fields whose names suggest dates, amounts, etc.
    """
    cleaned: dict[str, Any] = {}
    for key, val in item.items():
        val = clean_null(val)
        if val is None:
            cleaned[key] = None
            continue

        k = key.lower()
        if any(t in k for t in ("date", "created", "updated", "deadline", "due", "start", "end")):
            parsed = parse_date(val)
            cleaned[key] = parsed.isoformat() if parsed else val
        elif any(t in k for t in ("amount", "price", "revenue", "value", "cost", "budget", "fee", "total", "deal_value")):
            cleaned[key] = parse_number(val) if parse_number(val) is not None else val
        elif any(t in k for t in ("status", "stage", "state")):
            cleaned[key] = normalize_status(val)
        elif any(t in k for t in ("sector", "industry", "vertical")):
            cleaned[key] = normalize_sector(val)
        else:
            cleaned[key] = val
    return cleaned


def clean_board_response(raw_text: str) -> str:
    """Given the raw text returned by an MCP tool, try to parse JSON items
    and clean each one, returning pretty-printed JSON."""
    try:
        data = json.loads(raw_text)
    except (json.JSONDecodeError, TypeError):
        return raw_text

    if isinstance(data, list):
        return json.dumps([clean_item_values(i) if isinstance(i, dict) else i for i in data], indent=2, default=str)
    if isinstance(data, dict):
        if "items" in data and isinstance(data["items"], list):
            data["items"] = [clean_item_values(i) if isinstance(i, dict) else i for i in data["items"]]
        elif "data" in data:
            inner = data["data"]
            if isinstance(inner, list):
                data["data"] = [clean_item_values(i) if isinstance(i, dict) else i for i in inner]
        return json.dumps(data, indent=2, default=str)
    return raw_text


def summarize_data_quality(raw_text: str) -> dict[str, Any]:
    """Produce a quick data-quality summary from raw MCP response text."""
    try:
        data = json.loads(raw_text)
    except (json.JSONDecodeError, TypeError):
        return {}

    items: list[dict] = []
    if isinstance(data, list):
        items = [i for i in data if isinstance(i, dict)]
    elif isinstance(data, dict):
        for key in ("items", "data"):
            if key in data and isinstance(data[key], list):
                items = [i for i in data[key] if isinstance(i, dict)]
                break

    if not items:
        return {"total_rows": 0}

    total = len(items)
    null_counts: dict[str, int] = {}
    for item in items:
        for k, v in item.items():
            if is_null(v):
                null_counts[k] = null_counts.get(k, 0) + 1

    fields_with_nulls = {k: v for k, v in null_counts.items() if v > 0}
    return {
        "total_rows": total,
        "fields_with_missing_data": fields_with_nulls,
        "completeness_pct": round(
            100 * (1 - sum(fields_with_nulls.values()) / (total * max(len(items[0]), 1))), 1
        ) if items and items[0] else 100.0,
    }
