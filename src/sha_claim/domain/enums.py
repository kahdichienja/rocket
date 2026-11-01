"""Closed vocabularies documented by the API (request side) and lenient ones observed in responses."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Self


class LenientStrEnum(StrEnum):
    """StrEnum for *server* vocabularies that are not fully documented.

    Unknown values become pseudo-members instead of raising, so a new server state degrades
    to `is_known == False` rather than crashing a billing run.
    """

    @classmethod
    def _missing_(cls, value: object) -> Any:
        if not isinstance(value, str):
            return None
        member = str.__new__(cls, value)
        member._name_ = f"UNKNOWN_{value}"
        member._value_ = value
        return member

    @property
    def is_known(self) -> bool:
        return self.name in type(self).__members__

    @classmethod
    def parse(cls, raw: str | None) -> Self | None:
        return None if raw is None or raw == "" else cls(raw)


class ServiceType(StrEnum):
    CAPITATION = "CAPITATION"
    OUTPATIENT = "OUTPATIENT"
    INPATIENT = "INPATIENT"
    EMERGENCY = "EMERGENCY"


class IdentificationType(StrEnum):
    """`identification_type` for patients (eligibility, client registry) and practitioners.

    The full set is what the Client Registry documents for `GET /patients`
    (https://afyaconnect.dha.go.ke/hie-api/hieRegistry/client-registry#get-patient-record).
    `CLIENT_REGISTRY_ID` is how a member is looked up by the CR number we already hold, which is the
    only identifier that stays stable when a patient's documents change.

    The eligibility endpoint documents `identification_type` without enumerating its values, so it is
    not known to accept every one of these. A registry lookup is the safe place to use the rarer ones.
    """

    NATIONAL_ID = "National ID"
    CLIENT_REGISTRY_ID = "ClientRegistry ID"
    BIRTH_NOTIFICATION = "Birth Notification"
    BIRTH_CERTIFICATE = "Birth Certificate"
    ALIEN_ID = "Alien ID"
    REFUGEE_ID = "Refugee ID"
    MANDATE_NUMBER = "Mandate Number"
    REGISTRATION_NUMBER = "registration_number"  # practitioners only


class NextOfKinIdType(StrEnum):
    NATIONAL_ID = "National ID"
    CLIENT_REGISTRY_ID = "ClientRegistry ID"
    BIRTH_NOTIFICATION = "Birth Notification"
    BIRTH_CERTIFICATE = "Birth Certificate"
    ALIEN_ID = "Alien ID"
    REFUGEE_ID = "Refugee ID"
    MANDATE_NUMBER = "Mandate Number"
    TEMPORARY_ID = "Temporary ID"


class CancelReason(StrEnum):
    WRONG_PATIENT = "WRONG_PATIENT"
    NO_SERVICE_GIVEN = "NO_SERVICE_GIVEN"
    WRONG_BENEFIT = "WRONG_BENEFIT"
    EXPIRED_VISIT = "EXPIRED_VISIT"
    EXHAUSTED_BENEFIT = "EXHAUSTED_BENEFIT"
    TIME_BARRED = "TIME_BARRED"
    OTHER_REASONS = "OTHER_REASONS"


class DischargeReason(StrEnum):
    RECOVERED = "RECOVERED"
    REFERRED = "REFERRED"
    DECEASED = "DECEASED"
    ABSCONDED = "ABSCONDED"
    OTHER = "OTHER"


class DoctorConsentRequestType(StrEnum):
    PREAUTH_DOCTOR_APPROVAL = "PREAUTH_DOCTOR_APPROVAL_REQUEST"
    EMERGENCY_CLAIM_DOCTOR_APPROVAL = "EMERGENCY_CLAIM_DOCTOR_APPROVAL_REQUEST"
    PRESCRIPTION = "PRESCRIPTION_REQUEST"


class BroughtBy(StrEnum):
    RELATIVE = "RELATIVE"
    UNKNOWN = "UNKNOWN"
    SAMARITAN = "SAMARITAN"
    PARAMEDICS = "PARAMEDICS"


class ModeOfArrival(StrEnum):
    AMBULANCE = "AMBULANCE"
    WALK_IN = "WALK-IN"
    OTHER = "OTHER"


# ── server vocabularies (lenient; extended as UAT recordings reveal values) ──


class EligibilityStatus(LenientStrEnum):
    MEMBER_FOUND = "10"


class AuthorizationStatus(LenientStrEnum):
    """Observed on UAT 2026-09-20."""

    PENDING = "PENDING"  # created by /claims/authorize, awaiting biometric verification; blocks the OTP path
    AUTHORIZED = "AUTHORIZED"  # visit opened
    AUTHORIZED_PENDING_VISIT = "AUTHORIZED_PENDING_VISIT"  # consent verified, visit not yet opened
    SUBMITTED_CLAIM = "SUBMITTED_CLAIM"
    CLOSED = "CLOSED"
    #: Terminal. The capture will not succeed and must not be retried for this patient.
    #:
    #: Missing from this list until 2026-10-29, which is why a rejected capture hung: `LenientStrEnum`
    #: made it a pseudo-member, `is_verified` read False as it should, and the caller — having no way to
    #: tell "not yet" from "never" — went on polling for ever while the beneficiary's own screen said the
    #: capture had succeeded. See `AuthorizationReason` for the remedy that comes with it.
    REJECTED = "REJECTED"


class AuthorizationReason(LenientStrEnum):
    """Why an authorization reached its state. Present on a rejection; usually empty otherwise.

    Lenient because DHA publishes one value and plainly has others: an unknown reason must survive as
    itself rather than crash a check-in, and must **not** read as the one reason that grants a remedy.
    """

    #: eCitizen holds fingerprints for this patient that it cannot use for matching, so no capture can
    #: ever succeed. DHA rejects the authorization and allows an OTP for roughly 24-48 hours, *even at a
    #: facility on enforced biometrics*. Adults only: a minor is rejected without a reason and belongs in
    #: the minors fingerprint flow.
    #:
    #: A rejection carrying no reason is an ordinary biometric failure and grants nothing.
    BIOMETRICS_NOT_FOUND_OTP_ALLOWED = "BIOMETRICS_NOT_FOUND_OTP_ALLOWED"


class ClaimWorkflowState(LenientStrEnum):
    """`workflow_state` of a virtual claim. Observed on UAT 2026-09-20; extended as more appear."""

    DRAFT = "DRAFT"
    SUBMITTED = "SUBMITTED"


class PreauthStatus(LenientStrEnum):
    """Where a pre-authorisation stands, as DHA's *Understanding Preauth Statuses* guide files them.

    Lenient, like the other server vocabularies: an unpublished state must survive as itself rather
    than crash a billing run, and must not read as the one state that unblocks billing.

    Grouped by whose move it is, because that is the distinction the guide draws and the one that
    was being lost — `CLARIFICATION_AFTER_AUTOMATIC_CHECKS` is not a wait on SHA, it is SHA waiting
    on the facility, and a caller that reads it as "pending" waits for ever.
    """

    # Preparation — local. SHA has not seen the request.
    DRAFT = "DRAFT"
    PENDING_SUBMISSION = "PENDING_SUBMISSION"
    CANCELLED = "CANCELLED"
    # Doctor approval loop — only when approval is requested through the Practice360 app.
    DOCTOR_REQUEST_SENT = "DOCTOR_REQUEST_SENT"
    PENDING_DOCTOR_APPROVAL = "PENDING_DOCTOR_APPROVAL"
    DOCTOR_REQUEST_FAILED = "DOCTOR_REQUEST_FAILED"
    #: Submitted and under review. **Not an approval** — DHA says so in as many words.
    ACTIVE = "ACTIVE"
    #: The payer's automatic checks want something: a document, a corrected code. The facility
    #: updates and resubmits, which returns it to `ACTIVE`.
    CLARIFICATION_AFTER_AUTOMATIC_CHECKS = "CLARIFICATION_AFTER_AUTOMATIC_CHECKS"
    #: Approved. The only state in which a line may be billed against it.
    FINALISED = "FINALISED"
    REJECTED = "REJECTED"
    #: Rare: a previously finalised pre-auth revoked on later audit.
    REJECTED_AFTER_APPROVAL = "REJECTED_AFTER_APPROVAL"


class PaymentMechanism(LenientStrEnum):
    CAPITATION = "CAPITATION"
    CASE_BASED = "CASE BASED"
    FEE_FOR_SERVICE = "FEE FOR SERVICE"
    #: A fixed amount for every day of the stay — SHA's bed rebate. Live on ICU, HDU, NICU and the
    #: burns unit (`SHA-03-*`). Undocumented: the spec never names the mechanism, and the fields that
    #: carry the accrual (`accruedPerDiemDays`, `accruedPerDiemAmount`) have empty descriptions.
    PER_DIEM = "PER DIEM"


class CoverageStatus(LenientStrEnum):
    COVERED = "1"
