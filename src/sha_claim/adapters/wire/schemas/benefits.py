from __future__ import annotations

from typing import Any

from pydantic import AliasChoices, Field

from sha_claim.adapters.wire.schemas.common import WireModel


class BenefitPackageWire(WireModel):
    parent_benefit: str = ""
    parent_benefit_code: str = ""


class SubBenefitWire(WireModel):
    id: int | None = None
    code: str = ""
    name: str = ""
    access_point: str = ""
    fund: str = ""
    parent_benefit: str = ""
    parent_benefit_code: str = ""


class InterventionWire(WireModel):
    id: int | None = None
    code: str = ""
    name: str = ""
    access_point: str = ""
    payment_mechanism: str = ""
    needs_preauth: bool = False
    needs_manual_preauth_approval: bool = False
    needs_doctor_authorization: bool = False
    overall_tariff: str | float | int | None = None  # UAT sends "0", the portal example sends 0
    #: The rate for the **asking facility's** KEPH level, and the one that is usually populated.
    #:
    #: DHA prices most inpatient services per level, not per service, which is why `overallTariff`
    #: comes back "0" on a fee-for-service intervention that plainly has a price — every PMF critical
    #: care code does. Reading only `overallTariff` is how a picker shows "Fee For Service" where it
    #: could show the money.
    #:
    #: DHA spells it `kephLevelTarriff`, with the extra r. Both spellings are accepted so a fix on
    #: their side does not silently empty this field.
    keph_level_tariff: str | float | int | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "kephLevelTarriff", "kephLevelTariff", "keph_level_tarriff", "keph_level_tariff"
        ),
    )
    #: What DHA falls back to when the level-specific rate is absent. Last of the three, never first.
    fallback_overall_tariff: str | float | int | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "fallBackOverallTariff", "fallbackOverallTariff", "fall_back_overall_tariff"
        ),
    )
    #: The whole level 2-6 ladder, published on every intervention. Kept so a screen can show what the
    #: same service pays at another level — a referral decision reads it, and a desk querying its own
    #: rate wants to see the ladder it sits in.
    level2_tariff: str | float | int | None = None
    level3_tariff: str | float | int | None = None
    level4_tariff: str | float | int | None = None
    level5_tariff: str | float | int | None = None
    level6_tariff: str | float | int | None = None
    #: Ambulance only: charged on top per kilometre beyond the included distance.
    tariff_per_additional_kilometer: str | float | int | None = None
    #: DHA **does** publish a global period here, which NaCare's own 24/72-hour table was written
    #: because the catalogue was believed not to carry one. The unit is not documented and every
    #: capture so far reads 0, so this is carried and not yet consumed: see `InterventionCoverage`.
    global_period: str | float | int | None = None
    fund: str = ""
    sub_benefit_code: str = ""
    applicable_schemes: list[str] = Field(default_factory=list)
    number_of_doctors_required: int = 0
    #: What SHA wants attached — stated per intervention, at selection time, before any visit exists.
    applicable_document_types: list[str] = Field(default_factory=list)
    optional_document_types: list[str] = Field(default_factory=list)
    required_preauth_document_types: list[str] = Field(default_factory=list)
    optional_preauth_document_types: list[str] = Field(default_factory=list)
    #: A *different* list, for the claim rather than the pre-auth: `{key, label, anyOf}` entries.
    required_claim_documents: list[dict[str, Any]] = Field(default_factory=list)
    #: Which specialised pre-auth form SHA expects. Stated outright, so nothing has to be inferred.
    #:
    #: **Two spellings are accepted on purpose.** The UAT capture in `tests/fixtures/interventions.json`
    #: says `requiresSurgicalPreauth` / `requiresRadiologyPreauth`, and so do DHA's process pages — but
    #: the AfyaConnect scenario pages tabulate the same flags as `isSurgicalPreauth` / `isImagingPreauth`.
    #: Note that the imaging one differs in the *word* as well as the prefix.
    #:
    #: Picking one and being wrong fails silently and clinically. `WireModel` is `extra="allow"`, so an
    #: unrecognised spelling lands in `extra`, every flag stays `False`, `preauth_kind` answers `NORMAL`,
    #: and a surgeon is handed the normal form — which has no anaesthesia type and no surgery date. The
    #: pre-auth is then refused, or worse accepted, for want of fields nobody was asked for.
    #:
    #: So both are read. If DHA ever settles on one, this keeps working either way.
    requires_surgical_preauth: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "requiresSurgicalPreauth", "isSurgicalPreauth", "requires_surgical_preauth"
        ),
    )
    requires_renal_preauth: bool = Field(
        default=False,
        validation_alias=AliasChoices("requiresRenalPreauth", "isRenalPreauth", "requires_renal_preauth"),
    )
    requires_oncology_preauth: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "requiresOncologyPreauth", "isOncologyPreauth", "requires_oncology_preauth"
        ),
    )
    #: `isImagingPreauth` is not a typo for the alias above it — the scenario page renames radiology
    #: to imaging as well as changing the prefix.
    requires_radiology_preauth: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "requiresRadiologyPreauth", "isImagingPreauth", "isRadiologyPreauth", "requires_radiology_preauth"
        ),
    )
    requires_optical_preauth: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "requiresOpticalPreauth", "isOpticalPreauth", "requires_optical_preauth"
        ),
    )
    is_multisession: bool = False


Number = float | int | str | None


class FundLimitWire(WireModel):
    fund_type: str = ""
    max_amount: Number = None
    utilised_amount: Number = None
    available_amount: Number = None


class UtilizationComputationWire(WireModel):
    eligibility: bool | None = None
    limit_available_amount: Number = None
    next_available_date: str = ""


class UtilizationWire(WireModel):
    code: str = ""
    cr_id: str = ""
    limit_scope: str = ""
    individual_max_limit: Number = None
    individual_utilised_limit: Number = None
    household_max_limit: Number = None
    household_utilised_limit: Number = None
    next_availability: str = ""
    computational_detail: UtilizationComputationWire | None = None
    fund_utilization_limit: list[FundLimitWire] = Field(default_factory=list)


class BedCountsWire(WireModel):
    total_number_of_bed: int = 0
    total_ip_visits: int = 0
    number_of_normal_bed: int = 0
    number_of_icu_bed: int = 0
    number_of_hdu_bed: int = 0
    number_of_dialysis_bed: int = 0
    number_of_baby_cot: int = 0


class BedOccupancyWire(WireModel):
    name: str = ""
    bp_level: str = ""
    bed_occupancy_rate: BedCountsWire = BedCountsWire()
