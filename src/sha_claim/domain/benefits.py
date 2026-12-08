"""What SHA will pay for, for a given beneficiary: packages → sub-benefits → interventions."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from sha_claim.domain.codes import InterventionCode
from sha_claim.domain.enums import PaymentMechanism, ServiceType
from sha_claim.domain.money import Money


@dataclass(frozen=True, slots=True)
class BenefitPackage:
    code: str  # e.g. SHA-12
    name: str


@dataclass(frozen=True, slots=True)
class SubBenefit:
    code: str  # e.g. SHA-12-SC-01
    name: str
    parent_code: str
    access_point: str  # "OP", "IP", "OP and IP"


@dataclass(frozen=True, slots=True)
class RequiredClaimDocument:
    """One document a claim for this intervention must carry. `any_of` lists the types that satisfy it."""

    key: str
    label: str
    any_of: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class InterventionCoverage:
    code: InterventionCode
    name: str
    payment_mechanism: PaymentMechanism | None
    needs_preauth: bool
    needs_doctor_authorization: bool
    access_point: str
    overall_tariff: Money | None
    applicable_schemes: tuple[str, ...]
    fund: str = ""
    sub_benefit_code: str = ""
    needs_manual_preauth_approval: bool = False
    """SHA's own mark that this intervention's pre-auth is the **elective** kind.

    Sits here, among the defaulted fields, rather than beside `needs_preauth` where it belongs:
    every existing caller constructs this positionally and moving the boundary would break them.

    `needs_preauth` is deliberately the *union* of this and SHA's `needsPreauth` — "does anything
    need approving" is the question a billing screen asks, and answering it wrongly lets a line be
    sent that SHA will refuse. But the union alone cannot answer the *other* question, and this
    field was being parsed and then dropped, so nothing downstream could:

    * `needsPreauth: true, needsManualPreauthApproval: false` — DHA's scenarios 2 and 5. The pre-auth
      is raised inside the visit and processed directly. **There is no doctor approval step.**
    * `needsManualPreauthApproval: true` — scenarios 3 and 4. The pre-auth is raised ahead of the
      visit and passes through `PENDING_DOCTOR_APPROVAL`; a doctor must sign before SHA will look
      at it.

    Both doc copies name this as *the* field that tells those apart, at the moment the service is
    chosen. Without it a desk discovers which flow it is on only after filing — which is to say,
    after it is too late to tell the clinician their signature will be wanted.
    """
    applicable_document_types: tuple[str, ...] = ()
    """Every type SHA will accept on a claim for this intervention.

    Wider than the required list and narrower than the whole vocabulary: a type outside it is refused
    by name. DHA repeats entries (`CLAIM_FORM` twice on SHA-06-022), so read it as a set.
    """
    optional_document_types: tuple[str, ...] = ()
    """Claim documents SHA will look at but does not insist on. Kept apart from the required list —
    shown together, five documents look mandatory when two are not."""
    required_preauth_document_types: tuple[str, ...] = ()
    optional_preauth_document_types: tuple[str, ...] = ()
    """What SHA will also look at, as distinct from what it refuses the pre-auth without.

    Published beside the required list and worth keeping apart from it: a screen that shows them as one
    list makes five documents look mandatory when two are not, and a desk chases paper it never needed.
    """
    """What SHA wants attached to the pre-auth — known at selection time, before a visit exists.

    Worth surfacing where the service is chosen rather than where the pre-auth is filed: the documents are
    gathered by the ward, and a desk that learns of them at submission is a desk that submits without them.
    """
    required_claim_documents: tuple[RequiredClaimDocument, ...] = ()
    """A different list, for the claim itself. Varies by intervention — an inpatient one wants a discharge
    summary, an outpatient one wants the prescription."""
    requires_surgical_preauth: bool = False
    requires_renal_preauth: bool = False
    requires_oncology_preauth: bool = False
    requires_radiology_preauth: bool = False
    requires_optical_preauth: bool = False
    is_multisession: bool = False
    """Renal and oncology courses: priced per session rather than per visit."""
    keph_level_tariff: Money | None = None
    """What this service pays at the asking facility's KEPH level.

    The figure a desk actually wants, and for most inpatient services the only one populated:
    DHA prices per level, so `overall_tariff` reads 0 on fee-for-service interventions that
    certainly have a price. Every PMF critical care code is like this, which is why a picker
    reading `overall_tariff` alone shows a mechanism name where it could show money.
    """
    fallback_tariff: Money | None = None
    """DHA's own fallback when the level rate is absent. Read last, never first."""
    level_tariffs: Mapping[str, Money] = field(default_factory=dict, compare=False)
    """The 2-6 ladder, keyed by level as a string. Only levels DHA priced above zero appear.

    Kept whole rather than reduced to our own level: the same service at another level is what a
    referral is weighed against, and the ladder is published whether or not anything reads it.
    """
    tariff_per_additional_kilometer: Money | None = None
    """Ambulance only: charged per kilometre past the included distance."""
    global_period: int | None = None
    """DHA's own global period for this intervention — **carried, not yet used.**

    Worth stating plainly, because `sha/globalPeriod.ts` in NaCare says the catalogue publishes no
    duration and keeps a configured 24/72-hour table instead. That was read off the claim payload,
    which indeed has no such field; this one does. The unit is undocumented and every capture to
    date reads 0, so nothing consumes it: a wrong unit here would silently move the window a
    maternity bill is judged against. Confirm against a live delivery code (24/72 means hours, 1/3
    means days) before anything reads it.
    """
    extra: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def is_elective_preauth(self) -> bool:
        """Whether a pre-auth for this intervention goes through a doctor before SHA sees it.

        Named rather than left as a bare flag because the question is asked in those words — *will
        this one need the surgeon to sign?* — and because reading `needs_preauth` for it gives the
        wrong answer on every ordinary fee-for-service intervention.
        """
        return self.needs_manual_preauth_approval

    @property
    def preauth_kind(self) -> str:
        """Which specialised form SHA expects: SURGICAL | RENAL | ONCOLOGY | OPTICAL | IMAGING | NORMAL.

        Read from SHA's own flags rather than inferred from the code family. A guess off `SHA-19-…` is right
        often enough to be dangerous — it would put a surgeon in front of the wrong form on the day.
        """
        for flag, kind in (
            (self.requires_surgical_preauth, "SURGICAL"),
            (self.requires_renal_preauth, "RENAL"),
            (self.requires_oncology_preauth, "ONCOLOGY"),
            (self.requires_optical_preauth, "OPTICAL"),
            (self.requires_radiology_preauth, "IMAGING"),
        ):
            if flag:
                return kind
        return "NORMAL"

    @property
    def is_emergency(self) -> bool:
        """Payable from the Emergency, Chronic and Critical Illness Fund — the only interventions
        `POST /claims/emergency` accepts (UAT: Consultation "is not supported for service type EMERGENCY")."""
        return "ECCIF" in self.fund.upper()

    @property
    def service_type_for_authorization(self) -> ServiceType:
        """UAT rejects CAPITATION interventions under OUTPATIENT; they must be authorised as CAPITATION."""
        if self.payment_mechanism == PaymentMechanism.CAPITATION:
            return ServiceType.CAPITATION
        return ServiceType.INPATIENT if self.access_point.strip().upper() == "IP" else ServiceType.OUTPATIENT


@dataclass(frozen=True, slots=True)
class FundLimit:
    fund_type: str
    max_amount: Money | None
    utilised_amount: Money | None
    available_amount: Money | None


@dataclass(frozen=True, slots=True)
class UtilizationBalance:
    """`GET /patients/benefits/utilization` — how much of a benefit the member (and household) has left."""

    intervention_code: InterventionCode | None
    patient_id: str
    limit_scope: str
    individual_max: Money | None
    individual_utilised: Money | None
    household_max: Money | None
    household_utilised: Money | None
    available_amount: Money | None
    eligible: bool | None
    next_availability: str = ""
    funds: tuple[FundLimit, ...] = ()
    extra: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def individual_remaining(self) -> Money | None:
        if self.individual_max is None or self.individual_utilised is None:
            return self.available_amount
        return self.individual_max - self.individual_utilised


@dataclass(frozen=True, slots=True)
class BedOccupancy:
    facility_name: str
    level: str
    total_beds: int
    total_inpatient_visits: int
    normal_beds: int = 0
    icu_beds: int = 0
    hdu_beds: int = 0
    dialysis_beds: int = 0
    baby_cots: int = 0
    extra: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def occupancy_rate(self) -> float | None:
        return None if self.total_beds == 0 else self.total_inpatient_visits / self.total_beds
