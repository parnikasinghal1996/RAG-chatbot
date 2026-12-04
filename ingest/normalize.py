"""Phase 1: turn raw page values into the display strings stored in ``ProcessedDoc.facts``.

Values are kept exactly as the page shows them. Where the page JSON holds a bare number
(``"0.73"``, ``100687.07``) the formatters reproduce the page's own display (``0.73%``,
``₹1,00,687.07 Cr``, Indian digit grouping) so the JSON and the rendered page agree.
"""

from __future__ import annotations

import re
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from bs4 import BeautifulSoup

_INVISIBLE = dict.fromkeys(map(ord, "​‌‍⁠﻿"))
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_BLOCK_TAGS = ["p", "li", "h1", "h2", "h3", "h4", "h5", "h6"]


def clean_text(value: Any) -> str:
    """Collapse all whitespace (incl. CR/LF and NBSP) and drop zero-width characters."""
    if value is None:
        return ""
    text = str(value).translate(_INVISIBLE).replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def indian_grouping(integer: int) -> str:
    """12345678 -> '1,23,45,678' (last three digits, then pairs)."""
    digits = str(abs(integer))
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
        digits = f"{head},{tail}"
    return f"-{digits}" if integer < 0 else digits


def to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def format_inr(value: Any) -> str | None:
    """100 -> '₹100'; 1500.5 -> '₹1,500.50'. Zero, negative or missing -> None."""
    number = to_decimal(value)
    if number is None or number <= 0:
        return None
    rounded = number.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    whole = int(rounded)
    if rounded == whole:
        return f"₹{indian_grouping(whole)}"
    return f"₹{indian_grouping(whole)}.{int((rounded - whole) * 100):02d}"


def format_aum_cr(value: Any) -> str | None:
    """100687.07 -> '₹1,00,687.07 Cr' (two decimals, as the page shows). Zero/missing -> None."""
    number = to_decimal(value)
    if number is None or number <= 0:
        return None
    rounded = number.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    whole = int(rounded)
    return f"₹{indian_grouping(whole)}.{int((rounded - whole) * 100):02d} Cr"


def format_percent(value: Any) -> str | None:
    """'0.73' -> '0.73%'. Keeps the number's own digits (no padding). Non-numeric -> None."""
    text = clean_text(value)
    if text.endswith("%"):
        text = text[:-1].strip()
    return f"{text}%" if to_decimal(text) is not None else None


def format_lock_in(value: Any) -> str | None:
    """{'years': 3, 'months': 0, 'days': 0} -> '3 years'. All empty/zero -> None."""
    if not isinstance(value, dict):
        return None
    parts: list[str] = []
    for key, unit in (("years", "year"), ("months", "month"), ("days", "day")):
        amount = to_decimal(value.get(key))
        if amount is not None and amount > 0:
            count = int(amount)
            parts.append(f"{count} {unit}{'' if count == 1 else 's'}")
    return " ".join(parts) or None


def format_date(value: Any) -> str | None:
    """'1999-12-10T00:00' -> '10 Dec 1999'. Unparseable text is returned cleaned."""
    text = clean_text(value)
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return text
    return f"{parsed.day:02d} {_MONTHS[parsed.month - 1]} {parsed.year}"


def format_names(value: Any) -> str | None:
    """['A', 'B', 'A'] -> 'A, B' (order kept, duplicates dropped). A plain string is cleaned."""
    items = value if isinstance(value, list) else [value]
    names: list[str] = []
    for item in items:
        name = clean_text(item)
        if name and name not in names:
            names.append(name)
    return ", ".join(names) or None


def format_text(value: Any) -> str | None:
    return clean_text(value) or None


def html_to_paragraphs(html: str) -> list[str]:
    """Plain-text paragraphs from an HTML fragment (one per p/li/heading, links kept inline)."""
    if not html or not html.strip():
        return []
    soup = BeautifulSoup(f"<div>{html}</div>", "lxml")
    paragraphs: list[str] = []
    for element in soup.find_all(_BLOCK_TAGS):
        if element.find(_BLOCK_TAGS):  # a container; its children are handled on their own
            continue
        text = clean_text(element.get_text(""))
        if text:
            paragraphs.append(text)
    if not paragraphs:
        text = clean_text(soup.get_text(" "))
        if text:
            paragraphs.append(text)
    return paragraphs
