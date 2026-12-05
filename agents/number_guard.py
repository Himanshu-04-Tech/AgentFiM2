"""
Numeric hallucination guard for AgentFi specialist agents.

Provides helpers to collect all valid numbers from deterministic tool metrics
and verify that AI-generated explanation text contains no invented numbers.
"""

import logging
import math
import re
from typing import Any, Dict, Iterable, Optional, Set

logger = logging.getLogger(__name__)

_ISO_DATE_PATTERN = re.compile(r"\b\d{4}-\d{1,2}-\d{1,2}\b")
_NUMBER_PATTERN = re.compile(r"(?<![A-Za-z0-9_])-?\d+(?:,\d{3})*(?:\.\d+)?(?![A-Za-z0-9_])")


def collect_valid_numbers(
    metrics: Dict[str, Any],
    extra_allowed: Optional[Iterable[float]] = None,
) -> Set[float]:
    """Recursively collect all numeric values from tool-based metrics."""
    valid_numbers: Set[float] = set()

    def _collect(val: Any) -> None:
        if isinstance(val, bool):
            return
        if isinstance(val, (int, float)):
            valid_numbers.add(float(val))
        elif isinstance(val, dict):
            for v in val.values():
                _collect(v)
        elif isinstance(val, (list, tuple, set)):
            for item in val:
                _collect(item)
        elif isinstance(val, str):
            for match in re.findall(r"\b\d+(?:\.\d+)?\b", val):
                try:
                    valid_numbers.add(float(match))
                except ValueError:
                    pass

    _collect(metrics)
    if extra_allowed is not None:
        for num in extra_allowed:
            if isinstance(num, (int, float)) and not isinstance(num, bool):
                valid_numbers.add(float(num))
    return valid_numbers


def ai_text_numbers_are_valid(
    text: str,
    valid_numbers: Set[float],
    extra_allowed: Optional[Iterable[float]] = None,
) -> bool:
    """
    Check that every number appearing in AI text exists in valid_numbers
    (or extra_allowed), or is part of a date (YYYY-MM-DD) or a 4-digit year (1990-2100).
    """
    allowed = set(valid_numbers)
    if extra_allowed is not None:
        for num in extra_allowed:
            if isinstance(num, (int, float)) and not isinstance(num, bool):
                allowed.add(float(num))

    # Strip ISO dates (e.g. 2026-11-05) so date components are not parsed as numbers
    sanitized_text = _ISO_DATE_PATTERN.sub(" ", text)

    for match in _NUMBER_PATTERN.findall(sanitized_text):
        clean = match.replace(",", "")
        if re.fullmatch(r"\d{4}", clean) and 1990 <= int(clean) <= 2100:
            continue
        try:
            val = float(clean)
        except ValueError:
            continue
        found = any(math.isclose(val, v, rel_tol=1e-5, abs_tol=1e-5) for v in allowed)
        if not found:
            logger.warning(
                "Invented figure found in AI text: %r (parsed: %f).",
                match,
                val,
            )
            return False
    return True
