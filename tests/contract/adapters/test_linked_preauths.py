"""DHA's linked inpatient pre-auth workflow (2026-12-23), pinned to the shapes its guide publishes.

The guide is not in the portal spec `test_spec_drift` reads, so its requests and examples are pinned here
instead; see `docs/api/eclaims--linked-preauths.md`. The early-discharge path is the one ambiguity the
guide leaves: it prints both `/claims/` and `/claim/`. The plural is the one its curl example shows on the
base URL every other call uses, and this test is where a correction lands.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from sha_claim.adapters.wire import mappers, requests
from sha_claim.adapters.wire.schemas.claim import ClaimInterventionWire
from sha_claim.adapters.wire.schemas.preauth import EarlyDischargeWire, PreauthorizationWire
from sha_claim.domain.claim import NewClaimLine
from sha_claim.domain.codes import InterventionCode
from sha_claim.domain.enums import PreauthStatus
from sha_claim.domain.identifiers import ConsentToken
from sha_claim.domain.money import Money
from sha_claim.domain.preauth_chain import (
    EarlyDischargeRequest,
    FirstChargeType,
    billable_preauths,
    latest_billable_preauth,
    unbilled_chain_in,
)

TOKEN = ConsentToken("7QYSYB94YP")
PMF = InterventionCode("PMF-07-001")
SURGERY = InterventionCode("SHA-19-080")


def _preauth(
    guid: str, status: str, sequence: int, start: str, code: str = "PMF-07-001"
) -> dict[str, object]:
    return {
        "guid": guid,
        "interventionCode": code,
        "status": status,
        "approvalSequence": sequence,
        "finalApprovedAmount": "4000.00",
        "serviceStart": start,
        "serviceEnd": "2026-11-23T08:00:00+03:00",
    }


def _read(*rows: dict[str, object]):  # type: ignore[no-untyped-def]
    return tuple(mappers.to_preauthorization(PreauthorizationWire.model_validate(r)) for r in rows)


# ── requests ────────────────────────────────────────────────────────────────────────────────────────


def test_a_linked_line_names_its_preauth_and_sends_no_dates() -> None:
    line = NewClaimLine(PMF, Money.kes("8000"), 1, preauth_guid=" 9ffacf4a-ccb0-4b9b-8005-ed7bb10a3992 ")
    r = requests.add_line(TOKEN, line)
    assert r.form is not None
    assert r.form["preauth_guid"] == "9ffacf4a-ccb0-4b9b-8005-ed7bb10a3992"
    assert "charge_date" not in r.form


def test_an_unlinked_line_sends_no_preauth_guid() -> None:
    r = requests.add_line(TOKEN, NewClaimLine(PMF, Money.kes("1"), 1))
    assert r.form is not None and "preauth_guid" not in r.form


def test_a_linked_line_refuses_a_charge_date() -> None:
    with pytest.raises(ValueError, match="takes its dates"):
        NewClaimLine(PMF, Money.kes("8000"), 1, charge_date=date(2026, 11, 20), preauth_guid="g")


def test_a_blank_preauth_guid_is_refused_rather_than_sent() -> None:
    with pytest.raises(ValueError, match="blank"):
        NewClaimLine(PMF, Money.kes("8000"), 1, preauth_guid="  ")


def test_reading_one_chain_uses_dhas_own_query() -> None:
    r = requests.list_preauths(TOKEN, PMF)
    assert r.method == "GET" and r.path == "/preauths"
    assert dict(r.params) == {
        "consent_token": "7QYSYB94YP",
        "intervention_code": "PMF-07-001",
        "ordering": "approval_sequence",
    }
    # Without an intervention it is the listing it always was.
    assert dict(requests.list_preauths(TOKEN).params) == {"consent_token": "7QYSYB94YP"}


def test_cancel_names_the_preauth_when_given() -> None:
    named = requests.cancel_preauth(TOKEN, PMF, "ab3d889c-fedd-49ce-9bc8-2031212be5dc")
    assert named.json == {
        "consent_token": "7QYSYB94YP",
        "intervention_code": "PMF-07-001",
        "preauth_guid": "ab3d889c-fedd-49ce-9bc8-2031212be5dc",
    }
    assert "preauth_guid" not in requests.cancel_preauth(TOKEN, PMF).json


def test_early_discharge_request_matches_the_guide() -> None:
    r = requests.calculate_early_discharge(
        EarlyDischargeRequest(
            "3f2a9c1e-5b7d-4e8a-9c21-7d4e5f6a8b90", date(2026, 11, 6), admission_date=date(2026, 11, 1)
        )
    )
    assert (r.method, r.path) == ("POST", "/claims/early-discharge/calculate")
    assert r.json == {
        "preAuthClaimId": "3f2a9c1e-5b7d-4e8a-9c21-7d4e5f6a8b90",
        "admissionDate": "2026-11-01",
        "actualDischargeDate": "2026-11-06",
    }
    bare = requests.calculate_early_discharge(EarlyDischargeRequest("g", date(2026, 11, 6)))
    assert "admissionDate" not in bare.json


def test_early_discharge_refuses_a_discharge_before_admission() -> None:
    with pytest.raises(ValueError, match="before admission"):
        EarlyDischargeRequest("g", date(2026, 11, 1), admission_date=date(2026, 11, 6))


# ── responses ───────────────────────────────────────────────────────────────────────────────────────


def test_the_visit_says_when_chain_rules_apply() -> None:
    linked = mappers.to_claim_intervention(
        ClaimInterventionWire.model_validate(
            {
                "interventionCode": "PMF-07-001",
                "interventionName": "Management of medical cases",
                "linksApprovedPreauths": True,
            }
        )
    )
    assert linked.links_approved_preauths is True
    plain = mappers.to_claim_intervention(
        ClaimInterventionWire.model_validate({"interventionCode": "SHA-19-080"})
    )
    assert plain.links_approved_preauths is False


def test_a_chain_reads_with_its_sequence_and_a_utilised_link_is_never_billable() -> None:
    admission, extension = _read(
        _preauth("a", "FINALISED_UTILISED", 1, "2026-11-20T08:00:00+03:00"),
        _preauth("b", "FINALISED", 2, "2026-11-20T08:00:00+03:00"),
    )
    assert admission.approval_sequence == 1 and extension.approval_sequence == 2
    assert PreauthStatus(admission.status) is PreauthStatus.FINALISED_UTILISED
    assert PreauthStatus.FINALISED_UTILISED.is_known
    assert admission.is_utilised and not admission.is_approved
    assert extension.is_approved and not extension.is_utilised


def test_the_latest_live_approval_is_the_one_billed() -> None:
    chain = _read(
        _preauth("a", "FINALISED_UTILISED", 1, "2026-11-20T08:00:00+03:00"),
        _preauth("b", "FINALISED", 2, "2026-11-20T08:00:00+03:00"),
        _preauth("c", "ACTIVE", 3, "2026-11-20T08:00:00+03:00"),  # an extension still in review
    )
    best = latest_billable_preauth(chain, PMF)
    assert best is not None and best.guid == "b"


def test_a_stay_interrupted_by_surgery_bills_each_chain_once_in_order() -> None:
    # Example 3 of the guide: chain 1 (20-23 Nov), surgery on the 24th, chain 2 from the 25th.
    rows = _read(
        _preauth("c2", "FINALISED", 1, "2026-11-25T08:00:00+03:00"),
        _preauth("c1-a", "FINALISED_UTILISED", 1, "2026-11-20T08:00:00+03:00"),
        _preauth("c1-b", "FINALISED", 2, "2026-11-20T08:00:00+03:00"),
        _preauth("s", "FINALISED", 1, "2026-11-24T08:00:00+03:00", code="SHA-19-080"),
    )
    assert [p.guid for p in billable_preauths(rows, PMF)] == ["c1-b", "c2"]
    latest = latest_billable_preauth(rows, PMF)
    assert latest is not None and latest.guid == "c2"
    surgery = latest_billable_preauth(rows, SURGERY)
    assert surgery is not None and surgery.guid == "s"


def test_nothing_is_billable_before_an_approval() -> None:
    assert (
        latest_billable_preauth(_read(_preauth("a", "ACTIVE", 1, "2026-11-20T08:00:00+03:00")), PMF) is None
    )


def test_early_discharge_quote_reads_the_guides_example() -> None:
    quote = mappers.to_early_discharge_quote(
        EarlyDischargeWire.model_validate(
            {
                "interventionCode": "SHA-03-001",
                "amountToBill": 75000,
                "originalPreAuthAmount": 100000,
                "originalFirstCharge": 40000,
                "revisedFirstCharge": 15000,
                "firstChargeReduction": 25000,
                "firstChargeType": "THRESHOLD",
                "authorizedPerDiemDays": 7,
                "actualPerDiemDays": 5,
                "authorizedDischargeDate": "2026-11-08",
                "actualDischargeDate": "2026-11-06",
                "civilServant": True,
            }
        )
    )
    assert quote.amount_to_bill == Money(Decimal("75000"), "KES")
    assert quote.original_preauth_amount == Money(Decimal("100000"), "KES")
    assert quote.first_charge_reduction == Money(Decimal("25000"), "KES")
    assert quote.first_charge_type is FirstChargeType.THRESHOLD
    assert (quote.authorized_per_diem_days, quote.actual_per_diem_days) == (7, 5)
    assert quote.authorized_discharge_date == date(2026, 11, 8)
    assert quote.actual_discharge_date == date(2026, 11, 6)
    assert quote.intervention_code == InterventionCode("SHA-03-001")
    assert quote.civil_servant is True


def test_an_unknown_first_charge_type_degrades_rather_than_raising() -> None:
    quote = mappers.to_early_discharge_quote(EarlyDischargeWire.model_validate({"firstChargeType": "TIERED"}))
    assert quote.first_charge_type is not None and not quote.first_charge_type.is_known
    assert quote.amount_to_bill is None


# ── the discharge refusal ───────────────────────────────────────────────────────────────────────────


def test_the_discharge_refusal_names_the_chain_to_bill() -> None:
    message = (
        "failed to discharge patient: Kindly bill Management of medical cases (Public Officers Medical "
        "Service Fund) (PMF-07-001) against its latest approved preauth 435dafd4-f9fe-40f3-9aa0-cbaf9270bed4 "
        "before discharging."
    )
    chain = unbilled_chain_in(message)
    assert chain is not None
    assert chain.intervention_code == PMF
    # The name has its own parentheses; the code is the last group before "against".
    assert chain.intervention_name == "Management of medical cases (Public Officers Medical Service Fund)"
    assert chain.preauth_guid == "435dafd4-f9fe-40f3-9aa0-cbaf9270bed4"


@pytest.mark.parametrize(
    "message",
    [
        "",
        "Kindly note, preview the claim first before submission.",
        "Linked preauth 435dafd4-f9fe-40f3-9aa0-cbaf9270bed4 was not found.",
    ],
)
def test_other_refusals_are_not_read_as_an_unbilled_chain(message: str) -> None:
    assert unbilled_chain_in(message) is None
