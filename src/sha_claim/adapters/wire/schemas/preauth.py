from __future__ import annotations

from typing import Any

from sha_claim.adapters.wire.schemas.common import WireModel

Number = float | int | str | None


class PreauthorizationWire(WireModel):
    id: int | None = None
    guid: str = ""
    token: str = ""
    intervention_code: str = ""
    status: str = ""
    doctor_review_status: str = ""
    needs_doctor_approval: bool = False
    doctor_approved: bool = False
    number_of_preauth_doctors_required: int = 0
    is_request_phase: bool = False
    is_response_phase: bool = False
    total_estimated_amount_for_preauth: Number = None
    total_interim_approved_amount_for_preauth: Number = None
    final_approved_amount: Number = None
    service_start: str = ""
    service_end: str = ""
    provider_notification_email: str = ""
    member_name: str = ""
    description: str = ""
    countdown: int | None = None
    provider_currency: str = ""
    #: Why SHA refused it, or what they want attached. Typed loosely on purpose: the portal types
    #: it as a bare list with no inner schema, no guide shows an example and none has been seen on
    #: UAT, so `_notes_text` in the mapper reads whatever arrives rather than this asserting a shape.
    preauth_notes: Any = None
    #: SHA's own mark that this pre-auth was raised ahead of the visit it is for.
    #:
    #: Read-only. There is no elective *endpoint* and no elective field on the create request — the whole
    #: published surface (48 endpoints) has neither — so SHA decides this, not the facility.
    is_elective: bool = False
    #: Position in a linked pre-auth chain: 1 for the admission, then 2, 3… per extension.
    approval_sequence: int | None = None


class EarlyDischargeWire(WireModel):
    """`POST /claims/early-discharge/calculate` — amounts are KES numbers, dates `yyyy-MM-dd`."""

    intervention_code: str = ""
    amount_to_bill: Number = None
    original_pre_auth_amount: Number = None
    original_first_charge: Number = None
    revised_first_charge: Number = None
    first_charge_reduction: Number = None
    first_charge_type: str = ""
    authorized_per_diem_days: int | None = None
    actual_per_diem_days: int | None = None
    authorized_discharge_date: str = ""
    actual_discharge_date: str = ""
    civil_servant: bool | None = None


class DoctorConsentWire(WireModel):
    message: str = ""
    data: Any = None
