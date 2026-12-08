from datetime import datetime

from sha_claim.adapters.wire import mappers
from sha_claim.adapters.wire.schemas.authorization import AuthorizationWire
from sha_claim.adapters.wire.schemas.benefits import BenefitPackageWire, InterventionWire, SubBenefitWire
from sha_claim.adapters.wire.schemas.claim import VirtualClaimWire
from sha_claim.adapters.wire.schemas.common import Page
from sha_claim.domain.codes import InterventionCode
from sha_claim.domain.enums import AuthorizationStatus, PaymentMechanism, ServiceType
from sha_claim.domain.identifiers import PatientId
from sha_claim.domain.money import Money
from tests.conftest import load_fixture


def test_benefits_page() -> None:
    page = Page[BenefitPackageWire].model_validate(load_fixture("benefits.json"))
    packages = [mappers.to_benefit_package(b) for b in page.results]
    assert page.count == 2
    assert {p.code for p in packages} == {"SHA-08", "SHA-12"}


def test_sub_benefits_page() -> None:
    page = Page[SubBenefitWire].model_validate(load_fixture("sub_benefits.json"))
    subs = [mappers.to_sub_benefit(s) for s in page.results]
    op = next(s for s in subs if s.code == "SHA-12-SC-01")
    assert op.parent_code == "SHA-12"
    assert op.access_point == "OP"


def test_interventions_page_and_service_type_rule() -> None:
    page = Page[InterventionWire].model_validate(load_fixture("interventions.json"))
    coverage = [mappers.to_intervention_coverage(i) for i in page.results]
    consultation = next(c for c in coverage if c.code == InterventionCode("SHA-12-001"))
    assert consultation.payment_mechanism is PaymentMechanism.CAPITATION
    assert consultation.needs_preauth is False
    assert consultation.overall_tariff == Money.kes(0)
    assert consultation.applicable_schemes == ("UHC",)
    # Observed on UAT: CAPITATION interventions are refused under OUTPATIENT.
    assert consultation.service_type_for_authorization is ServiceType.CAPITATION


def test_every_published_price_is_read_not_just_the_overall_one() -> None:
    """DHA prices inpatient care per KEPH level, so `overallTariff` is 0 where the money really is.

    The capture this is built from is a PHC sub-benefit whose every figure is 0, so the row below is
    the same payload re-priced the way UAT returns a PMF critical care code: nothing overall, the
    real rate under `kephLevelTarriff` (DHA's spelling, with the extra r), and the level ladder
    beside it. Before these fields were parsed the picker could only say "Fee For Service".
    """
    page = Page[InterventionWire].model_validate(load_fixture("interventions.json"))
    raw = page.results[0].model_dump(by_alias=True)
    priced = mappers.to_intervention_coverage(
        InterventionWire.model_validate(
            {
                **raw,
                "code": "PMF-03-001",
                "paymentMechanism": "FEE FOR SERVICE",
                "overallTariff": "0",
                "kephLevelTarriff": "28000",
                "fallBackOverallTariff": "25000",
                "level4Tariff": "22400",
                "level5Tariff": "28000",
                "level6Tariff": "33600",
                "globalPeriod": "0",
            }
        )
    )
    assert priced.overall_tariff == Money.kes(0)
    assert priced.keph_level_tariff == Money.kes(28000)
    assert priced.fallback_tariff == Money.kes(25000)
    # Zero rungs are dropped: a 0 is DHA saying "not offered at that level", not a price of nothing.
    assert priced.level_tariffs == {"4": Money.kes(22400), "5": Money.kes(28000), "6": Money.kes(33600)}
    assert priced.global_period == 0


def test_the_spelling_fix_would_not_empty_the_level_tariff() -> None:
    """`kephLevelTarriff` is misspelt on the wire. Both spellings read, so a fix stays silent."""
    fixed = mappers.to_intervention_coverage(
        InterventionWire.model_validate({"code": "X", "kephLevelTariff": "1500"})
    )
    assert fixed.keph_level_tariff == Money.kes(1500)


def test_absent_prices_are_none_rather_than_zero() -> None:
    """Nothing published must not read as a price of nothing — the UI decides to stay silent on it."""
    bare = mappers.to_intervention_coverage(InterventionWire.model_validate({"code": "X"}))
    assert bare.keph_level_tariff is None
    assert bare.fallback_tariff is None
    assert bare.level_tariffs == {}
    assert bare.global_period is None


def test_pending_authorization_maps() -> None:
    a = mappers.to_authorization(AuthorizationWire.model_validate(load_fixture("authorization_pending.json")))
    assert a.status is AuthorizationStatus.PENDING
    assert a.is_pending and a.is_open
    assert a.label == "UNAUTHORIZED"
    assert a.beneficiary == PatientId("CR0000000000000-0")
    assert a.token == "TESTTOKEN0"
    assert a.guid
    assert a.interventions[0].code == InterventionCode("SHA-12-001")
    assert not a.needs_preauth
    assert isinstance(a.expiry, datetime) and a.expiry.tzinfo is not None
    assert a.as_biometric_proof().value == a.guid


def test_virtual_claim_maps_from_documented_snake_case_shape() -> None:
    wire = VirtualClaimWire.model_validate(
        {
            "id": "guid-1",
            "claim_id": 77,
            "authorization_code": "CR1-ABCDEFGH",
            "workflow_state": "DRAFT",
            "claim_auth_status": "AUTHORIZED",
            "service_type": "CAPITATION",
            "patient_name": "T",
            "currency": "KES",
            "total_claim_amount": 1500.5,
            "total_claim_net_amount": "1400.00",
            "invoice_number": "",
            "visit_start": "2026-09-20T10:00:00+03:00",
            "unknown_future_field": 1,
        }
    )
    claim = mappers.to_virtual_claim(wire)
    assert claim.consent_token.value == "CR1-ABCDEFGH"
    assert claim.guid is not None and claim.guid.value == "guid-1"
    assert claim.workflow_state == "DRAFT"
    assert claim.service_type is ServiceType.CAPITATION
    assert claim.total_amount == Money.kes("1500.50")
    assert claim.net_amount == Money.kes("1400.00")
    assert claim.invoice_number is None
    assert claim.visit_start is not None
    assert "unknown_future_field" in claim.extra
