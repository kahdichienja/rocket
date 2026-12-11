"""Tolerant scalar parsing for server strings. Empty → None, never an exception."""

from __future__ import annotations

from datetime import UTC, date, datetime


def parse_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def parse_datetime(raw: str | None) -> datetime | None:
    """A server timestamp, or None — including when the server wrote its own word for None.

    DHA's unset timestamp is `0001-01-01T00:00:00Z`: a claim line with no billing period carries it,
    and so does an intervention that has not started accruing. It parses perfectly well, which is the
    problem — carried through as a date it reaches a screen as "1 January 1" and a bill as a two
    thousand year stay. `datetime.min.year` is not a date anyone can have been treated on.
    """
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.year <= 1:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
