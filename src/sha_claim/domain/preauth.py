"""Pre-authorisation: the request a facility files for an intervention that needs payer approval, and the record back."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from sha_claim.domain.attachments import Attachment
from sha_claim.domain.codes import Icd11Code, InterventionCode
from sha_claim.domain.enums import DoctorConsentRequestType, ServiceType
from sha_claim.domain.money import Money
from sha_claim.domain.practitioner import PractitionerRef
from sha_claim.domain.preauth_vocabulary import (
    AnaesthesiaType,
    CarcinomaStaging,
    LensPrescription,
    MetastasisSite,
    NewOrReplacement,
    SessionFrequency,
    TreatmentSetting,
)

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass(frozen=True, slots=True)
class PreauthItem:
    """A billed item on the pre-auth request."""

    code: str
    description: str
    quantity: Decimal | int
    unit_price: Money

    def __post_init__(self) -> None:
        if not self.code.strip():
            raise ValueError("item code cannot be empty")
        if Decimal(self.quantity) <= 0:
            raise ValueError("item quantity must be positive")
        if self.unit_price.is_negative:
            raise ValueError("item unit_price cannot be negative")

    @property
    def total(self) -> Money:
        return self.unit_price * Decimal(self.quantity)


# ── the specialised forms ───────────────────────────────────────────────────────────────────────────────
#
# `POST /preauths` is one endpoint for every kind of pre-auth. What changes is the clinical detail SHA asks
# for: a surgeon states the anaesthesia and the findings, a renal unit states the session schedule, an
# oncologist states the staging. Modelled as a detail object hung off the request rather than a subclass per
# type, so the common half — items, diagnoses, doctors, attachments — is written and validated once.


@dataclass(frozen=True, slots=True)
class NoDetails:
    """A normal pre-auth: the common fields and nothing else."""

    def as_payload(self) -> dict[str, Any]:
        return {}


@dataclass(frozen=True, slots=True)
class SurgicalDetails:
    """A planned operation. SHA always routes these to the attending doctor for approval."""

    chief_complaint: str
    vital_signs: str
    history_of_present_illness: str
    physical_examination: str
    investigation_report_details: str
    type_of_anaesthesia: AnaesthesiaType
    surgery_date: datetime
    is_condition_related_to_employment: bool | None = None
    is_condition_related_to_auto_or_other_accident: bool | None = None
    is_co_insured: bool | None = None
    co_insurance_details: str = ""

    def as_payload(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "chief_complaint": self.chief_complaint,
            "vital_signs": self.vital_signs,
            "history_of_present_illness": self.history_of_present_illness,
            "physical_examination": self.physical_examination,
            "investigation_report_details": self.investigation_report_details,
            "type_of_anaesthesia": self.type_of_anaesthesia.value,
            "surgery_date": self.surgery_date.isoformat(),
        }
        _put_optional(body, "is_condition_related_to_employment", self.is_condition_related_to_employment)
        _put_optional(
            body,
            "is_condition_related_to_auto_or_other_accident",
            self.is_condition_related_to_auto_or_other_accident,
        )
        _put_optional(body, "is_co_insured", self.is_co_insured)
        if self.co_insurance_details.strip():
            body["co_insurance_details"] = self.co_insurance_details.strip()
        return body


@dataclass(frozen=True, slots=True)
class RenalDetails:
    """Dialysis: a course of sessions, priced per session rather than per visit."""

    number_of_sessions_required: int
    cost_per_session: Money
    frequency_of_sessions: SessionFrequency
    clinical_indications: str
    start_date: datetime
    is_co_insured: bool | None = None

    def __post_init__(self) -> None:
        if self.number_of_sessions_required <= 0:
            raise ValueError("number_of_sessions_required must be positive")
        if self.cost_per_session.is_negative:
            raise ValueError("cost_per_session cannot be negative")

    def as_payload(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "number_of_sessions_required": str(self.number_of_sessions_required),
            "cost_per_session": self.cost_per_session.as_wire(),
            "frequency_of_sessions": self.frequency_of_sessions.value,
            "clinical_indications": self.clinical_indications,
            "start_date": self.start_date.isoformat(),
        }
        _put_optional(body, "is_co_insured", self.is_co_insured)
        return body


@dataclass(frozen=True, slots=True)
class OncologyDetails:
    """A course of cancer treatment: staging, where it has spread, and how the sessions are given."""

    carcinoma_staging: CarcinomaStaging
    comorbidity: str
    metastases: tuple[MetastasisSite, ...]
    treatment_setting: tuple[TreatmentSetting, ...]
    number_of_sessions_required: int
    cost_per_session: Money
    is_co_insured: bool | None = None
    progress_report: str = ""

    def __post_init__(self) -> None:
        if self.number_of_sessions_required <= 0:
            raise ValueError("number_of_sessions_required must be positive")
        if self.cost_per_session.is_negative:
            raise ValueError("cost_per_session cannot be negative")

    def as_payload(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "carcinoma_staging": self.carcinoma_staging.value,
            "comorbidity": self.comorbidity,
            # Lists, JSON-encoded like every other array on this multipart form.
            "metastases": json.dumps([m.value for m in self.metastases]),
            "treatment_setting": json.dumps([t.value for t in self.treatment_setting]),
            "number_of_sessions_required": str(self.number_of_sessions_required),
            "cost_per_session": self.cost_per_session.as_wire(),
        }
        _put_optional(body, "is_co_insured", self.is_co_insured)
        if self.progress_report.strip():
            body["progress_report"] = self.progress_report.strip()
        return body


@dataclass(frozen=True, slots=True)
class OpticalDetails:
    """Spectacles and eye services, priced in three parts SHA wants stated separately."""

    necessity_of_service: str
    lens_prescription: LensPrescription | None = None
    new_or_replacement: NewOrReplacement | None = None
    lens_amount: Money | None = None
    eye_examination_amount: Money | None = None
    frame_amount: Money | None = None
    clinical_indications: str = ""

    def as_payload(self) -> dict[str, Any]:
        body: dict[str, Any] = {"necessity_of_service": self.necessity_of_service}
        if self.lens_prescription is not None:
            body["lens_prescription"] = self.lens_prescription.value
        if self.new_or_replacement is not None:
            body["new_or_replacement"] = self.new_or_replacement.value
        for name, amount in (
            ("lens_amount", self.lens_amount),
            ("eye_examination_amount", self.eye_examination_amount),
            ("frame_amount", self.frame_amount),
        ):
            if amount is not None:
                body[name] = amount.as_wire()
        if self.clinical_indications.strip():
            body["clinical_indications"] = self.clinical_indications.strip()
        return body


@dataclass(frozen=True, slots=True)
class ImagingDetails:
    """A scan. The lightest of the specialised forms: why it is being asked for."""

    clinical_indications: str

    def as_payload(self) -> dict[str, Any]:
        return {"clinical_indications": self.clinical_indications}


PreauthDetails = (
    NoDetails | SurgicalDetails | RenalDetails | OncologyDetails | OpticalDetails | ImagingDetails
)


def _put_optional(body: dict[str, Any], name: str, value: bool | None) -> None:
    """Booleans go on the form as `true`/`false`; an unanswered one is left off entirely.

    Sending `false` where the facility simply did not answer states something they did not say — and on the
    employment and accident questions that is a claim about liability.
    """
    if value is not None:
        body[name] = "true" if value else "false"


@dataclass(frozen=True, slots=True)
class PreauthRequest:
    """Command for `POST /preauths`. Validates what the server would certainly reject."""

    intervention_code: InterventionCode
    service_start: datetime
    service_end: datetime
    items: tuple[PreauthItem, ...]
    diagnoses: tuple[Icd11Code, ...]
    doctors: tuple[PractitionerRef, ...]
    provider_notification_email: str
    attachments: tuple[Attachment, ...] = ()
    details: PreauthDetails = field(default_factory=NoDetails)
    """The specialised half of the form. `NoDetails` is a normal pre-auth."""

    def __post_init__(self) -> None:
        if self.service_end < self.service_start:
            raise ValueError("service_end must not be before service_start")
        if not _EMAIL.match(self.provider_notification_email.strip()):
            raise ValueError("provider_notification_email is not a valid email address")
        if not self.items:
            raise ValueError("at least one item is required")
        if not self.diagnoses:
            raise ValueError("at least one diagnosis is required")
        if not self.doctors:
            # DHA states it twice: the pre-auth payload "must include doctor information", and the
            # normal-preauth preconditions want "at least one doctor with a valid licence". The
            # server refuses a request without one, so refusing here only moves the same failure to
            # where the caller can still do something about it — before the attachments are read
            # and uploaded. Required for a *normal* pre-auth too, which is the confusing part: no
            # doctor **approves** a non-elective pre-auth, but one must still be named on it.
            raise ValueError("at least one doctor is required")
        object.__setattr__(self, "provider_notification_email", self.provider_notification_email.strip())

    @property
    def estimated_total(self) -> Money:
        total = Money.zero(self.items[0].unit_price.currency)
        for item in self.items:
            total = total + item.total
        return total


@dataclass(frozen=True, slots=True)
class Preauthorization:
    """Snapshot of a pre-authorisation record (camelCase on the wire)."""

    guid: str
    token: str
    intervention_code: InterventionCode | None
    status: str
    """Raw server vocabulary; promoted to a LenientStrEnum once observed on UAT."""
    doctor_review_status: str
    needs_doctor_approval: bool
    doctor_approved: bool
    doctors_required: int
    is_request_phase: bool
    is_response_phase: bool
    total_estimated: Money | None
    interim_approved: Money | None
    final_approved: Money | None
    service_start: datetime | None = None
    service_end: datetime | None = None
    provider_notification_email: str = ""
    member_name: str = ""
    description: str = ""
    countdown: int | None = None
    """SHA's own clock on this pre-auth. **The unit is not published and has not been seen on UAT.**

    Call it a number, not a number of days. The guides give it as a bare integer with no description, no
    Postman request produces one, and the plain readings — days left, hours left, sessions left — differ by
    orders of magnitude. Rendering it as "expires in 5 days" would be an invention that a desk would plan
    an operating list around. `countdown_label()` is the only thing that should put it in front of anyone.
    """
    is_elective: bool = False
    """Raised ahead of the visit it is for, and carried into that visit when the patient returns.

    Read-only: SHA sets it, and there is no elective field on the create request. That does not make the
    flow unavailable — it is the *timing* that makes a pre-auth elective, not a flag we send. File it in
    the pre-visit phase, against the token from `POST /claims/authorize` (`ClaimsResource.before_visit`),
    and SHA marks it elective itself.
    """
    record_id: int | None = None
    approval_sequence: int | None = None
    """Where this sits in a chain of linked pre-auths: 1 for the admission, 2 for its first extension…

    Only interventions SHA flags `links_approved_preauths` chain (DHA's inpatient workflow of
    2026-12-23). A switch away and back starts a new chain at 1 again, so the number orders one chain;
    it does not identify it. None where SHA sent none.
    """
    preauth_notes: str = ""
    """SHA's own words about this pre-auth, flattened to one line.

    DHA's status guide says a refusal "usually gives a reason in `preauthNotes`", and it is the only
    place that reason exists. On a clarification it is not a reason but an *instruction* — which
    document is missing, which code is wrong — so a caller that drops it leaves the facility unable
    to do the one thing that would unblock the claim.

    The wire shape is unpublished (the portal types it as a bare list), so `_notes_text` reads every
    plausible shape and yields `""` where it recognises none. Empty means "SHA said nothing we could
    read", never "SHA said nothing".
    """
    extra: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def is_approved(self) -> bool:
        """Approved outright — the only state in which a line may be billed against this.

        Mirrors `ElectivePreauth.is_approved`, and exists for the same reason: `status` is raw
        server vocabulary, SHA spells approval several ways, and the cost of reading a pending one
        as approved is a claim refused after the service was given.

        **`FINALISED` is one of those spellings** and is the one DHA's fee-for-service scenarios end
        on. It contains no `APPROV`, which is exactly how it once read as unapproved.

        Refusal is tested first, and must stay first: `REJECTED_AFTER_APPROVAL` carries both
        `REJECT` and `APPROVAL`, and reversing the two would make a revoked approval billable.
        """
        status = self.status.strip().upper()
        if any(word in status for word in ("REJECT", "DECLIN", "CANCEL", "EXPIR")):
            return False
        # `FINALISED_UTILISED` is an approval a later one in the same chain has replaced. It carries
        # `FINALIS`, and reading it as approved would bill a chain twice — or against a spent pre-auth.
        if self.is_utilised:
            return False
        granted = any(word in status for word in ("APPROV", "FINALIS", "FINALIZ"))
        return granted and not any(w in status for w in ("PENDING", "AWAIT", "REQUEST"))

    @property
    def is_utilised(self) -> bool:
        """Approved, then superseded by a later approval in its chain (`FINALISED_UTILISED`).

        The extension that replaced it carries its amount forward, so billing this one as well asks SHA
        for the same nights twice.
        """
        status = self.status.strip().upper()
        return "UTILISED" in status or "UTILIZED" in status

    @property
    def needs_clarification(self) -> bool:
        """SHA's checks are waiting on **us**, not the other way round.

        `CLARIFICATION_AFTER_AUTOMATIC_CHECKS` contains none of `PENDING`, `AWAIT`, `REQUEST` or
        `REVIEW`, so every reasonable "is it still pending?" test reads it as an ordinary wait. It
        is not: nothing moves until the facility attaches what was asked for and resubmits. Polling
        this state for ever is the failure it exists to name.
        """
        return "CLARIFICATION" in self.status.strip().upper()

    @property
    def has_reached_payer(self) -> bool:
        """Whether the payer has this request at all.

        Named for the payer rather than called `is_submitted`, because "submitted" invites the
        reading that cost this property its first version: everything that is not a draft. DHA's
        status guide draws the line further along than that, and **two whole groups sit before it**:

        * *Preparation*, which is `DRAFT`, `PENDING_SUBMISSION` — and `CANCELLED`, which the guide
          defines as "the provider stopped the request **before submission**". A cancellation is
          terminal, which is not the same as having been seen.
        * *The doctor approval loop* — `DOCTOR_REQUEST_SENT`, `PENDING_DOCTOR_APPROVAL`,
          `DOCTOR_REQUEST_FAILED`. The guide places these before "Submission and Active Phase" and
          describes `ACTIVE` as the state that is "submitted to the Payer". A pre-auth waiting on a
          doctor's signature has not been sent anywhere.

        So the payer first holds it at `ACTIVE`, and from there through clarification to one of the
        final outcomes. Anything unrecognised is assumed to have reached the payer: a state we have
        never seen is far likelier to be a new payer-side one than a new local one, and this
        property gates nothing — unlike `is_approved`, where the unknown case must stay conservative.
        """
        status = self.status.strip().upper()
        if not status:
            return False
        if "DRAFT" in status or "PENDING_SUBMISSION" in status or "CANCEL" in status:
            return False
        # The doctor loop, in all three of its spellings.
        return not ("DOCTOR" in status and any(w in status for w in ("REQUEST", "PENDING", "APPROVAL")))

    @property
    def doctor_request_failed(self) -> bool:
        """The approval request never reached the doctor; it needs resending, not waiting out."""
        status = self.status.strip().upper()
        return "DOCTOR" in status and ("FAIL" in status or "ERROR" in status)

    def countdown_label(self) -> str:
        """`countdown` phrased so it cannot be mistaken for a deadline nobody verified.

        SHA sends a bare integer and says nothing about what it counts. Until UAT settles it, this reports
        the number and names it as SHA's, which is true, instead of dressing it as days remaining — a desk
        that schedules an operating list around an invented expiry is worse off than one that asks.
        """
        if self.countdown is None:
            return ""
        return f"SHA countdown: {self.countdown}"

    @property
    def awaiting_doctor(self) -> bool:
        return self.needs_doctor_approval and not self.doctor_approved

    @property
    def decided(self) -> bool:
        return self.is_response_phase and not self.is_request_phase


@dataclass(frozen=True, slots=True)
class DoctorConsentRequest:
    """Command for `POST /claims/doctor-consent`."""

    intervention_code: InterventionCode
    request_type: DoctorConsentRequestType
    practitioner: PractitionerRef
    service_type: ServiceType | None = None
    emergency_claim_id: str | None = None
