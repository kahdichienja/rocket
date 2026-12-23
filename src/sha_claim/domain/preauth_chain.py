"""Linked pre-auth chains — DHA's inpatient workflow of 2026-12-23 — and the early-discharge reprice.

An inpatient stay under an intervention SHA flags `links_approved_preauths` (POMSF's `PMF-07-001` first)
is approved as a **chain**: an admission pre-auth for the first few nights, then one extension at a time.
Each approved extension carries the chain's running total (4,000 + 4,000 = 8,000), and the one before it
becomes `FINALISED_UTILISED`. So a chain is billed **once**, as one line, against its latest approved
pre-auth — the line names it with `preauth_guid` and takes its dates from it.

Switching to another intervention (surgery, say) ends the chain; switching back starts a new one at
sequence 1. A stay can therefore hold several chains, each billed once.

DHA refuses a discharge while a chain is unbilled:

    failed to discharge patient: Kindly bill Management of medical cases (Public Officers Medical Service
    Fund) (PMF-07-001) against its latest approved preauth 435dafd4-f9fe-40f3-9aa0-cbaf9270bed4 before
    discharging.

`unbilled_chain_in` reads that sentence back into the two values a caller needs to fix it.

Pure, and stateless: everything here reads a snapshot SHA returned. Nothing is stored or polled.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sha_claim.domain.codes import InterventionCode
from sha_claim.domain.enums import LenientStrEnum
from sha_claim.domain.money import Money
from sha_claim.domain.preauth import Preauthorization

__all__ = [
    "EarlyDischargeQuote",
    "EarlyDischargeRequest",
    "FirstChargeType",
    "UnbilledChain",
    "billable_preauths",
    "latest_billable_preauth",
    "unbilled_chain_in",
]


def _for(preauths: Iterable[Preauthorization], intervention: InterventionCode) -> list[Preauthorization]:
    return [p for p in preauths if p.intervention_code == intervention]


def billable_preauths(
    preauths: Iterable[Preauthorization], intervention: InterventionCode
) -> tuple[Preauthorization, ...]:
    """The pre-auths a line may be billed against for one intervention — one per chain, oldest first.

    Every approval but the latest in a chain is `FINALISED_UTILISED` and excluded by `is_approved`, so
    what is left is one live approval per chain. Ordered by when the stay it covers began, so a caller
    billing a stay interrupted by surgery bills its chains in the order they happened.
    """
    live = [p for p in _for(preauths, intervention) if p.is_approved]
    return tuple(
        sorted(live, key=lambda p: (p.service_start is None, p.service_start, p.approval_sequence or 0))
    )


def latest_billable_preauth(
    preauths: Iterable[Preauthorization], intervention: InterventionCode
) -> Preauthorization | None:
    """The live approval of the most recent chain — what the line for the current stay names.

    Highest `approval_sequence` among the live approvals of the latest chain, which with one live
    approval per chain is simply the last of `billable_preauths`. None until SHA has approved one; a
    line sent before then is refused with "there is no approved preauth for intervention …".
    """
    billable = billable_preauths(preauths, intervention)
    return billable[-1] if billable else None


@dataclass(frozen=True, slots=True)
class UnbilledChain:
    """A chain DHA will not discharge the patient without, read out of its refusal."""

    intervention_code: InterventionCode
    intervention_name: str
    preauth_guid: str


_UNBILLED = re.compile(
    r"Kindly bill\s+(?P<name>.+?)\s+\((?P<code>[A-Z0-9][A-Z0-9-]*)\)\s+against its latest approved preauth\s+"
    r"(?P<guid>[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})",
    re.IGNORECASE,
)


def unbilled_chain_in(message: str) -> UnbilledChain | None:
    """The chain a discharge refusal names, or None when the message is about something else.

    Parsing a sentence is fragile, and that is accepted here because DHA returns nothing structured for
    this refusal — and the remedy depends entirely on the guid it names. A wording change costs the
    caller the shortcut, never a wrong action: None sends them to the raw message, which still says it.
    """
    match = _UNBILLED.search(message or "")
    if not match:
        return None
    return UnbilledChain(
        intervention_code=InterventionCode(match.group("code").upper()),
        intervention_name=match.group("name").strip(),
        preauth_guid=match.group("guid").lower(),
    )


# ── early discharge ─────────────────────────────────────────────────────────────────────────────────


class FirstChargeType(LenientStrEnum):
    """How the stay's first charge was repriced for the shorter stay."""

    #: A threshold first charge, recomputed for the days actually stayed.
    THRESHOLD = "THRESHOLD"
    #: A per-diem first charge, recomputed for the days actually stayed.
    PER_DIEM = "PER_DIEM"
    #: The first charge does not depend on length of stay.
    UNCHANGED = "UNCHANGED"
    #: No first charge on this pre-auth.
    NONE = "NONE"


@dataclass(frozen=True, slots=True)
class EarlyDischargeRequest:
    """`POST /claims/early-discharge/calculate` — reprice an approved stay that ended early.

    Call it after the discharge and before submitting, when the patient left before the pre-auth's
    authorised end date. `admission_date` is optional; when sent it must match SHA's exactly.
    """

    preauth_guid: str
    actual_discharge_date: date
    admission_date: date | None = None

    def __post_init__(self) -> None:
        if not self.preauth_guid.strip():
            raise ValueError("preauth_guid is required")
        if self.admission_date is not None and self.actual_discharge_date < self.admission_date:
            raise ValueError("actual_discharge_date cannot be before admission_date")
        object.__setattr__(self, "preauth_guid", self.preauth_guid.strip())


@dataclass(frozen=True, slots=True)
class EarlyDischargeQuote:
    """What SHA says to bill for a stay that ended before its authorised end date.

    `amount_to_bill = original_preauth_amount - (original_first_charge - revised_first_charge)`. It is the
    figure the line carries — for POMSF the **whole** amount, not a SHIF share. Days exclude the discharge
    day, with a minimum of one.
    """

    amount_to_bill: Money | None
    original_preauth_amount: Money | None
    original_first_charge: Money | None
    revised_first_charge: Money | None
    first_charge_reduction: Money | None
    first_charge_type: FirstChargeType | None
    authorized_per_diem_days: int | None
    actual_per_diem_days: int | None
    authorized_discharge_date: date | None
    actual_discharge_date: date | None
    intervention_code: InterventionCode | None = None
    civil_servant: bool | None = None
    extra: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)
