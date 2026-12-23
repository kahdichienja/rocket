"""Domain → WireRequest. The only place that knows field names and payload shapes."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

from sha_claim.adapters.wire.transport import TimeoutKind, WireRequest
from sha_claim.domain.attachments import Attachment
from sha_claim.domain.biometrics import (
    ANY_FINGER,
    CaptureStation,
    MatchRequestId,
    finger_position,
)
from sha_claim.domain.callbacks import (
    CallbackEndpointUpdate,
    CallbackOperationUpdate,
    NewCallbackEndpoint,
    NewCallbackOperation,
)
from sha_claim.domain.claim import CoverageSelection, Discharge, LineEdit, NewClaimLine, NextOfKin, Submission
from sha_claim.domain.codes import Icd11Code, InterventionCode
from sha_claim.domain.consent import (
    BiometricContext,
    BiometricGuid,
    ConsentProof,
    MatchId,
    Otp,
    OtpWhitelistRequest,
)
from sha_claim.domain.emergency import EmergencyCase, EmtClaim, ProtocolLine
from sha_claim.domain.enums import CancelReason, IdentificationType, ServiceType
from sha_claim.domain.facility import FacilityIdentifierType
from sha_claim.domain.identifiers import (
    AttachmentId,
    ClaimGuid,
    ConsentToken,
    FacilityCode,
    FileId,
    LineGuid,
    PatientId,
)
from sha_claim.domain.practitioner import PractitionerRef
from sha_claim.domain.preauth import DoctorConsentRequest, PreauthRequest
from sha_claim.domain.preauth_chain import EarlyDischargeRequest
from sha_claim.domain.prescription import DispenseRequest, MedicationOrder, PrescriptionRequest
from sha_claim.domain.shr import ShrConsentRequest, ShrConsentTokenValue, ShrReferralQuery
from sha_claim.errors import RequestValidationError, Violation


def eligibility_check(identification_number: str, identification_type: IdentificationType) -> WireRequest:
    return WireRequest(
        "GET",
        "/patients/eligibility",
        params={
            "identification_number": identification_number,
            "identification_type": identification_type.value,
        },
    )


def find_patient(identification_number: str, identification_type: IdentificationType) -> WireRequest:
    """`GET /patients` — Client Registry lookup: an identity document in, a CR number out."""
    return WireRequest(
        "GET",
        "/patients",
        params={
            "identification_number": identification_number,
            "identification_type": identification_type.value,
        },
        retry_safe=True,
    )


def patient_contacts(patient: PatientId) -> WireRequest:
    """`GET /patients/contacts` — the phones SHA can send an OTP to; empty means the OTP path is closed."""
    return WireRequest("GET", "/patients/contacts", params={"patient_id": patient.value}, retry_safe=True)


def benefits(patient: PatientId) -> WireRequest:
    return WireRequest("GET", "/patients/benefits", params={"patient_id": patient.value})


def sub_benefits(patient: PatientId) -> WireRequest:
    return WireRequest("GET", "/patients/sub-benefits", params={"patient_id": patient.value})


def interventions(patient: PatientId, sub_benefit_code: str = "", *, code: str = "") -> WireRequest:
    """`GET /patients/benefits/interventions`.

    Both filters are optional in the API, and `code` is what makes a single intervention's coverage
    reachable on its own. That matters because the coverage record is the only place DHA publishes
    `requiredPreauthDocumentTypes`, and a caller holding one intervention code — from a claim, say —
    does not necessarily know which sub-benefit it sits under. Empty filters are omitted rather than
    sent blank, which the API reads as "match nothing".
    """
    params = {"patient_id": patient.value}
    if sub_benefit_code:
        params["sub_benefit_code"] = sub_benefit_code
    if code:
        params["code"] = code
    return WireRequest("GET", "/patients/benefits/interventions", params=params)


def authorize(
    patient: PatientId,
    service_type: ServiceType,
    codes: Sequence[InterventionCode],
    otp: Otp | None,
    biometrics: BiometricContext | None = None,
) -> WireRequest:
    """`POST /claims/authorize` — the one endpoint behind both consent paths.

    With neither `otp` nor `biometrics` the body is the three fields it has always been, so the OTP path is
    byte-for-byte unchanged. `biometrics` adds the fields the eKYC flow needs; SHA answers with a PENDING
    authorization carrying a `shaVerificationRequest` to send the beneficiary to.
    """
    body: dict[str, object] = {
        "patient_id": patient.value,
        "service_type": service_type.value,
        "interventions": [c.value for c in codes],
    }
    if otp is not None:
        body["otp"] = otp.code
    if biometrics is not None:
        body.update(biometrics.as_payload())
    return WireRequest("POST", "/claims/authorize", json=body)


def send_visit_otp(patient: PatientId, codes: Sequence[InterventionCode]) -> WireRequest:
    """`POST /claims/otp` — not on the eclaims portal pages, but live on UAT and used by NaCare's earlier adapter."""
    return WireRequest(
        "POST",
        "/claims/otp",
        json={"patient_id": patient.value, "intervention_codes": [c.value for c in codes]},
    )


def get_authorization(token: str, guid: str, beneficiary: PatientId | None) -> WireRequest:
    """`GET /claims/authorizations` — **either** `token` or `guid` identifies the record.

    Both were sent unconditionally, including as empty strings when a caller held only one. UAT answers
    either one alone (2026-12-03), and an empty parameter reads to the server as no parameter at all —
    which is the refusal `list` now meets. Empties are dropped so holding one identifier is enough.
    """
    params = {k: v for k, v in (("token", token), ("guid", guid)) if v and v.strip()}
    if beneficiary is not None:
        params["beneficiary_code"] = beneficiary.value
    return WireRequest("GET", "/claims/authorizations", params=params)


def list_authorizations(beneficiary: PatientId) -> WireRequest:
    """`GET /claims/authorizations` with only `beneficiary_code` — **DHA no longer answers this.**

    It was undocumented and live; as of UAT 2026-12-03 it is refused with *missing required fields:
    kindly provide guid or token to fetch an authorization*, and `beneficiary_code` with a `status`
    filter is refused the same way. Either identifier alone still works, so what is gone is the
    beneficiary-wide *listing*, not the lookup.

    The request is still built and still sent, rather than short-circuited here, so that the day DHA
    restores it the capability comes back without a release. `ConsentResource.list` explains the
    refusal and names what to do instead.
    """
    return WireRequest("GET", "/claims/authorizations", params={"beneficiary_code": beneficiary.value})


def reject_authorization(token: str) -> WireRequest:
    return WireRequest("POST", f"/claims/authorizations/{token}/reject")


def open_visit(
    patient: PatientId, service_type: ServiceType, codes: Sequence[InterventionCode], proof: ConsentProof
) -> WireRequest:
    body: dict[str, object] = {
        "patient_id": patient.value,
        "service_type": service_type.value,
        "intervention_codes": [c.value for c in codes],
    }
    match proof:
        case Otp(code=code):
            body["otp"] = code
        case BiometricGuid(value=guid):
            body["auth_guid"] = guid
        case MatchId(value=match_id):
            body["match_id"] = match_id
        case _:  # the server says so verbatim: "one of otp, auth_guid or match_id is required"
            raise RequestValidationError(
                [Violation("proof", f"expected Otp, BiometricGuid or MatchId, got {type(proof).__name__}")]
            )
    return WireRequest("POST", "/claims/visit", json=body)


# ── virtual claim mutations (all keyed by consent_token) ──


def add_intervention(token: ConsentToken, code: InterventionCode) -> WireRequest:
    return WireRequest(
        "POST", "/claims/interventions", json={"consent_token": token.value, "intervention_code": code.value}
    )


def retire_intervention(token: ConsentToken, code: InterventionCode) -> WireRequest:
    return WireRequest(
        "POST",
        "/claims/interventions/retire",
        json={"consent_token": token.value, "intervention_code": code.value},
    )


def restore_intervention(token: ConsentToken, code: InterventionCode) -> WireRequest:
    return WireRequest(
        "POST",
        "/claims/interventions/restore",
        json={"consent_token": token.value, "intervention_code": code.value},
    )


def switch_intervention(
    token: ConsentToken,
    existing: InterventionCode,
    new: InterventionCode,
    retain_bill_items: bool,
    bill_from: datetime | None,
    bill_to: datetime | None,
) -> WireRequest:
    body: dict[str, object] = {
        "consent_token": token.value,
        "existing_intervention_code": existing.value,
        "new_intervention_code": new.value,
        "retain_bill_items": retain_bill_items,
    }
    if bill_from is not None:
        body["bill_from"] = bill_from.isoformat()
    if bill_to is not None:
        body["bill_to"] = bill_to.isoformat()
    return WireRequest("POST", "/claims/interventions/switch", json=body)


def add_diagnosis(token: ConsentToken, icd: Icd11Code, intervention: InterventionCode) -> WireRequest:
    return WireRequest("POST", "/claims/diagnoses", json=_diagnosis_body(token, icd, intervention))


def remove_diagnosis(token: ConsentToken, icd: Icd11Code, intervention: InterventionCode) -> WireRequest:
    return WireRequest("PATCH", "/claims/diagnoses", json=_diagnosis_body(token, icd, intervention))


def add_line(token: ConsentToken, line: NewClaimLine) -> WireRequest:
    form: dict[str, str] = {
        "consent_token": token.value,
        "intervention_code": line.intervention_code.value,
        "unit_price": line.unit_price.as_wire(),
        "quantity": str(Decimal(line.quantity)),
    }
    if line.scheme_code is not None:
        form["scheme_code"] = line.scheme_code.value
    if line.charge_date is not None:
        form["charge_date"] = line.charge_date.isoformat()
    if line.diagnoses:
        form["diagnoses"] = json.dumps(
            [d.value for d in line.diagnoses]
        )  # spec: "JSON array of ICD diagnosis codes"
    if line.service_name:
        form["service_name"] = line.service_name
    if line.service_identifier:
        form["service_identifier"] = line.service_identifier
    # "PHC Dispensing", live 2026-12-04. Sent only when set: the changelog calls both fields optional
    # for non-PHC claims and the API reference does not carry them at all yet, so an unset field is
    # left off the form rather than defaulted — a guessed NOT_ISSUED would be a reported stock-out.
    if line.prescription_status is not None:
        form["prescription_status"] = line.prescription_status.value
    if line.dispense_status is not None:
        form["dispense_status"] = line.dispense_status.value
    # Linked pre-auth chains: the line names the approval it bills, and carries no dates of its own.
    if line.preauth_guid is not None:
        form["preauth_guid"] = line.preauth_guid
    if line.practitioner is not None:
        form["practitioner_identification_type"] = line.practitioner.identification_type.value
        form["practitioner_identification_number"] = line.practitioner.identification_number
        form["practitioner_regulation_body"] = line.practitioner.regulation_body.value
    files: dict[str, tuple[str, bytes, str]] = {}
    if line.attachments:
        # "Add Combined Billing Details": metadata objects name the binary part that carries each file.
        meta = []
        for n, item in enumerate(line.attachments):
            field_name = f"attachment_{n}"
            meta.append(
                {
                    "document_title": item.document_title,
                    "document_type": item.attachment.wire_document_type,
                    "file_field_name": field_name,
                }
            )
            files[field_name] = (
                item.attachment.filename,
                item.attachment.content,
                item.attachment.content_type,
            )
        form["attachments"] = json.dumps(meta)
    return WireRequest(
        "POST",
        "/claims/lines",
        form=form,
        files=files or None,
        multipart=True,
        timeout=TimeoutKind.UPLOAD if files else TimeoutKind.DEFAULT,
    )


def set_coverage(token: ConsentToken, selection: CoverageSelection) -> WireRequest:
    """`POST /authorizations/covers` — on the DHA process pages only, not the eclaims portal."""
    return WireRequest(
        "POST",
        "/authorizations/covers",
        json={
            "principal_cr_id": selection.principal.value,
            "consent_token": token.value,
            "policy_number": selection.policy_number,
        },
    )


def remove_line(token: ConsentToken, line: LineGuid) -> WireRequest:
    return WireRequest("PATCH", "/claims/lines", json={"consent_token": token.value, "line_guid": line.value})


def edit_line(token: ConsentToken, edit: LineEdit) -> WireRequest:
    """`PATCH /claims/lines/edit`.

    Carries the consent token like every other write on a claim. It was sent without one, and DHA
    answers that with *"invalid request: consent token is missing"* — seen 2026-12-11 trying to
    bring a per-diem line down from four days to one, which is the only way that line can be
    corrected (`add_line` under the same intervention is refused: "Only one line per diem is
    allowed"). The field name is DHA's own, the same one `add_line` and `add_attachment` use.
    """
    body: dict[str, object] = {"consent_token": token.value, "line_id": edit.line.value}
    if edit.quantity is not None:
        body["quantity"] = edit.quantity
    if edit.unit_price is not None:
        body["unit_price"] = edit.unit_price.as_wire()
    if edit.scheme_code is not None:
        body["scheme_code"] = edit.scheme_code.value
    return WireRequest("PATCH", "/claims/lines/edit", json=body)


def add_attachment(
    token: ConsentToken, attachment: Attachment, intervention: InterventionCode
) -> WireRequest:
    return WireRequest(
        "POST",
        "/claims/attachments",
        form={
            "consent_token": token.value,
            "document_type": attachment.wire_document_type,
            "intervention_code": intervention.value,
        },
        files={"file_blob": (attachment.filename, attachment.content, attachment.content_type)},
        multipart=True,
        timeout=TimeoutKind.UPLOAD,
    )


def remove_attachment(
    token: ConsentToken, attachment: AttachmentId, intervention: InterventionCode
) -> WireRequest:
    return WireRequest(
        "PATCH",
        "/claims/attachments",
        json={
            "consent_token": token.value,
            "attachment_id": attachment.value,
            "intervention_code": intervention.value,
        },
    )


def preview(token: ConsentToken) -> WireRequest:
    # A read despite the verb: safe to retry.
    return WireRequest("POST", "/claims/preview", json={"consent_token": token.value}, retry_safe=True)


def submit(token: ConsentToken, submission: Submission) -> WireRequest:
    body: dict[str, object] = {"consent_token": token.value}
    if submission.invoice_number is not None:
        body["invoice_number"] = submission.invoice_number.value
    if submission.discharge_reason is not None:
        body["discharge_reason"] = submission.discharge_reason.value  # undocumented; required on UAT
    if submission.discharge_auth_guid.strip():
        # Biometric discharge: the guid goes in place of the OTP, never beside it. The field table for
        # this endpoint names it `discharge_auth_guid` — `auth_guid` belongs to `/claims/visit` and is
        # read here as no proof at all.
        body["discharge_auth_guid"] = submission.discharge_auth_guid.strip()
    elif submission.otp is not None:
        body["otp"] = submission.otp.code  # undocumented; the discharge OTP, required on UAT
    if submission.reason_for_unknown_patient:
        body["reason_for_unknown_patient"] = submission.reason_for_unknown_patient
    return WireRequest("POST", "/claims/submit", json=body)


def close(token: ConsentToken, reason: CancelReason, text: str) -> WireRequest:
    return WireRequest(
        "POST",
        "/claims/close",
        json={"consent_token": token.value, "cancel_reason_type": reason.value, "cancel_reason_text": text},
    )


def payer_status(claim: ClaimGuid | None, provider_claim_no: str) -> WireRequest:
    """`GET /claims/preview/payer`. **The guid is omitted by default, and that is load-bearing.**

    The `guid` this endpoint filters on is the *payer claim's* guid, which is a different value from the
    provider-side claim guid every other endpoint uses — and the only place it appears is in this
    endpoint's own response. Sending the provider's guid matches nothing, and the endpoint answers
    `200 {"results": []}` rather than an error. Verified on UAT against a live submitted claim:

        provider_claim_no only          → 1 result, workflowState DRAFT_PROVIDER
        guid + provider_claim_no        → 0 results
        guid only                       → 0 results

    An empty list is indistinguishable from "the payer has not opened a row yet", so a poller built on
    the guid reports *awaiting adjudication* forever and never fails. DHA's own Postman request has the
    `guid` parameter present but **disabled**, which now reads as a warning rather than an accident.
    """
    params = {"provider_claim_no": provider_claim_no}
    if claim is not None:
        params["guid"] = claim.value
    return WireRequest("GET", "/claims/preview/payer", params=params)


def _diagnosis_body(token: ConsentToken, icd: Icd11Code, intervention: InterventionCode) -> dict[str, str]:
    return {"consent_token": token.value, "icd_code": icd.value, "intervention_code": intervention.value}


# ── pre-authorisation ──


def create_preauth(token: ConsentToken, request: PreauthRequest) -> WireRequest:
    """`POST /preauths` — multipart, with the arrays JSON-encoded into form fields.

    The shape is taken from the published Postman collection rather than the portal reference, which does not
    publish the inner schema of `items`, `diagnoses`, `doctors` or `attachments`. Four things were wrong when
    it was guessed, and the attachment one silently lost every file:

    * an attachment entry names its own form part through **`file_field_name`**, and that part must exist —
      `attachments_0_file_blob`, not `attachment_0`;
    * its title field is **`document_title`**, not `title`;
    * each diagnosis repeats the **`consent_token`** alongside its `icd_code`;
    * an item carries **`unit_price`** and nothing else.

    A file SHA cannot resolve from `file_field_name` is dropped without complaint, and attachments are the
    whole substance of a pre-auth — so this is the part to break the build over if it ever drifts again.
    """
    files: dict[str, tuple[str, bytes, str]] = {}
    attachment_meta: list[dict[str, str]] = []
    for index, attachment in enumerate(request.attachments):
        part = f"attachments_{index}_file_blob"
        files[part] = (attachment.filename, attachment.content, attachment.content_type)
        attachment_meta.append(
            {
                "document_title": attachment.filename,
                "document_type": attachment.wire_document_type,
                "file_field_name": part,
            }
        )
    form = {
        "consent_token": token.value,
        "intervention_code": request.intervention_code.value,
        "service_start": request.service_start.isoformat(),
        "service_end": request.service_end.isoformat(),
        "items": json.dumps([{"unit_price": i.unit_price.as_wire()} for i in request.items]),
        "diagnoses": json.dumps(
            [{"consent_token": token.value, "icd_code": d.value} for d in request.diagnoses]
        ),
        "doctors": json.dumps(
            [
                {
                    **_practitioner_fields(d),
                    "intervention_code": request.intervention_code.value,
                    "is_primary": d.is_primary if d.is_primary is not None else (index == 0),
                }
                for index, d in enumerate(request.doctors)
            ]
        ),
        "attachments": json.dumps(attachment_meta),
        "provider_notification_email": request.provider_notification_email,
        # Surgical, renal, oncology, optical or imaging extras; empty for a normal pre-auth.
        **request.details.as_payload(),
    }
    return WireRequest(
        "POST", "/preauths", form=form, files=files or None, multipart=True, timeout=TimeoutKind.UPLOAD
    )


def list_preauths(token: ConsentToken, intervention: InterventionCode | None = None) -> WireRequest:
    """`GET /preauths` — every pre-auth on the claim, or one intervention's chain in approval order.

    `ordering=approval_sequence` is DHA's own query for reading a chain (inpatient workflow, 2026-12-23);
    it only means something within one intervention, so it is sent only with `intervention_code`.
    """
    params = {"consent_token": token.value}
    if intervention is not None:
        params["intervention_code"] = intervention.value
        params["ordering"] = "approval_sequence"
    return WireRequest("GET", "/preauths", params=params)


def remove_preauth_diagnosis(
    token: ConsentToken, icd: Icd11Code, intervention: InterventionCode
) -> WireRequest:
    return WireRequest(
        "DELETE", f"/preauths/diagnoses/{icd.value}", json=_diagnosis_body(token, icd, intervention)
    )


def remove_preauth_doctor(
    token: ConsentToken, intervention: InterventionCode, registration_number: str
) -> WireRequest:
    return WireRequest(
        "DELETE",
        "/preauths/doctors",
        json={
            "consent_token": token.value,
            "intervention_code": intervention.value,
            "practitioner_registration_number": registration_number,
        },
    )


def cancel_preauth(
    token: ConsentToken, intervention: InterventionCode, preauth_guid: str | None = None
) -> WireRequest:
    """`POST /preauths/cancel`. Without `preauth_guid` DHA cancels the *first cancellable* pre-auth for
    the intervention — in a chain, not necessarily the one meant. Name it whenever it is known."""
    body = {"consent_token": token.value, "intervention_code": intervention.value}
    if preauth_guid:
        body["preauth_guid"] = preauth_guid
    return WireRequest("POST", "/preauths/cancel", json=body)


def calculate_early_discharge(request: EarlyDischargeRequest) -> WireRequest:
    """`POST /claims/early-discharge/calculate` — camelCase body, unlike the rest of eClaims.

    The path is DHA's curl example on the UAT middleware. Their guide also prints a singular
    `/claim/early-discharge/calculate` "on the claims-engine host"; the plural is the one shown against
    the same base URL every other call here uses. Pinned by a contract test so a correction is one line.
    """
    body: dict[str, str] = {
        "preAuthClaimId": request.preauth_guid,
        "actualDischargeDate": request.actual_discharge_date.isoformat(),
    }
    if request.admission_date is not None:
        body["admissionDate"] = request.admission_date.isoformat()
    return WireRequest("POST", "/claims/early-discharge/calculate", json=body)


def doctor_consent(token: ConsentToken, request: DoctorConsentRequest) -> WireRequest:
    body: dict[str, object] = {
        "consent_token": token.value,
        "intervention_code": request.intervention_code.value,
        "request_type": request.request_type.value,
        **_practitioner_fields(request.practitioner),
    }
    if request.service_type is not None:
        body["service_type"] = request.service_type.value
    if request.emergency_claim_id:
        body["emergency_claim_id"] = request.emergency_claim_id
    return WireRequest("POST", "/claims/doctor-consent", json=body)


def _practitioner_fields(p: PractitionerRef) -> dict[str, str]:
    fields = {
        "identification_type": p.identification_type.value,
        "identification_number": p.identification_number,
        "regulation_body": p.regulation_body.value,
    }
    if p.identification_type is IdentificationType.REGISTRATION_NUMBER:
        fields["practitioner_registration_number"] = p.identification_number
    return fields


# ── inpatient discharge, next of kin, resubmission ──


def send_discharge_otp(token: ConsentToken, patient: PatientId) -> WireRequest:
    return WireRequest(
        "POST", "/claims/otp/discharge", json={"consent_token": token.value, "patient_id": patient.value}
    )


def discharge(token: ConsentToken, d: Discharge) -> WireRequest:
    body: dict[str, object] = {
        "consent_token": token.value,
        "discharge_date": d.discharged_at.isoformat(timespec="seconds"),
        "discharge_reason": d.reason.value,
        "invoice_number": d.invoice_number.value,
    }
    # One proof or the other, never both — `Discharge` refuses to be built any other way, so the
    # `elif` cannot fall through. Written as a narrowing rather than an assertion so the invariant is
    # stated in one place (the command) and simply read here.
    if d.discharge_auth_guid.strip():
        body["discharge_auth_guid"] = d.discharge_auth_guid.strip()
    elif d.otp is not None:
        body["otp"] = d.otp.code
    return WireRequest("POST", "/claims/discharge", json=body)


def add_next_of_kin(token: ConsentToken, n: NextOfKin) -> WireRequest:
    return WireRequest(
        "POST",
        "/patients/next-of-kin/contacts",
        json={
            "consent_token": token.value,
            "next_of_kin_full_name": n.full_name,
            "next_of_kin_id_number": n.id_number,
            "next_of_kin_id_number_type": n.id_type.value,
            "contact_value": n.contact_value,
        },
    )


def resubmit_lines(token: ConsentToken) -> WireRequest:
    return WireRequest("POST", "/claims/lines/resubmit", json={"consent_token": token.value})


# ── ePrescriptions ──


def create_prescription(token: ConsentToken, request: PrescriptionRequest) -> WireRequest:
    body: dict[str, object] = {
        "consent_token": token.value,
        "intervention_code": request.intervention_code.value,
        "items": [_medication_order(item) for item in request.items],
    }
    if request.prescriber is not None:
        body.update(
            identification_number=request.prescriber.identification_number,
            identification_type=request.prescriber.identification_type.value,
            regulation_body=request.prescriber.regulation_body.value,
        )
    return WireRequest("POST", "/prescriptions", json=body)


def get_prescription(token: ConsentToken) -> WireRequest:
    return WireRequest("GET", "/prescriptions", params={"consent_token": token.value})


def create_dispense(token: ConsentToken, request: DispenseRequest) -> WireRequest:
    return WireRequest(
        "POST",
        # Singular. The portal documents `/prescriptions/dispenses`, which 404s on UAT (2026-09-24).
        "/prescriptions/dispense",
        json={
            "consent_token": token.value,
            "intervention_code": request.intervention_code.value,
            "actual_products": [
                {
                    "actual_product_code": p.product_code,
                    "total_quantity": _number(p.quantity),
                    "medication_price": _number(p.price.amount),
                }
                for p in request.products
            ],
            # This endpoint takes an identity document for the dispenser, not a practitioner registration:
            # UAT refuses `registration_number` here ("is not a valid choice") and accepts `National ID`,
            # unlike every other practitioner field in the API.
            #
            # It used to be rewritten silently — `registration_number` in, `National ID` out — so a
            # dispense went through with a practitioner's licence number filed as their national ID, and
            # nothing said so. The caller's choice is now sent as given: if DHA still refuses it, it says
            # so, and a refusal naming the field beats a record that is quietly wrong about who dispensed.
            "doctors": [
                {
                    "identification_number": d.identification_number,
                    "identification_type": d.identification_type.value,
                }
                for d in request.dispensers
            ],
        },
    )


def remove_prescription_doctor(
    token: ConsentToken, intervention: InterventionCode, registration_number: str
) -> WireRequest:
    return WireRequest(
        "DELETE",
        "/prescriptions/doctors",
        json={
            "consent_token": token.value,
            "intervention_code": intervention.value,
            "practitioner_registration_number": registration_number,
        },
    )


def _medication_order(item: MedicationOrder) -> dict[str, object]:
    body: dict[str, object] = {
        "generic_concept_code": item.generic_concept_code,
        "dose_quantity": _number(item.dose_quantity),
        "dose_unit": item.dose_unit,
        "frequency": item.frequency,
        "period_unit": item.period_unit,
        "duration": item.duration,
        "duration_unit": item.duration_unit,
        "start_date": item.start_date.isoformat(),
        "needs_refill": item.needs_refill,
        "refill_count": item.refill_count,
    }
    if item.end_date is not None:
        body["end_date"] = item.end_date.isoformat()
    if item.patient_instruction:
        body["patient_instruction"] = item.patient_instruction
    if item.additional_instruction:
        body["additional_instruction"] = item.additional_instruction
    return body


def _number(value: Decimal | int) -> int | float:
    """JSON number for `number`-typed fields: ints stay ints, decimals become floats (exact for 2dp money)."""
    d = Decimal(value)
    return int(d) if d == d.to_integral_value() else float(d)


# ── emergency ──


def open_emergency_case(case: EmergencyCase) -> WireRequest:
    body: dict[str, object] = {
        "identification_number": case.attending.identification_number,
        "identification_type": case.attending.identification_type.value,
        "regulation_body": case.attending.regulation_body.value,
        "reference_number": case.reference_number,
        "brought_by": case.brought_by.value,
        "mode_of_arrival": case.mode_of_arrival.value,
        "interventions": [c.value for c in case.interventions],
    }
    if case.beneficiary is not None:
        body["beneficiary_cr_id"] = case.beneficiary.value
    if case.otp is not None:
        body["otp"] = case.otp.code
    body["notes"] = case.notes  # mandatory on UAT despite the portal marking it optional
    if case.consent_token is not None:
        # Naming a casualty who was admitted unidentified: the same endpoint, the original payload, and
        # this token — which is what makes it an update of that claim rather than a second one.
        body["consent_token"] = case.consent_token.value
    return WireRequest("POST", "/claims/emergency", json=body)


def emergency_protocols(intervention: InterventionCode, active: bool) -> WireRequest:
    return WireRequest(
        "GET",
        "/claims/emergency/protocols",
        params={"intervention_code": intervention.value, "active": "true" if active else "false"},
    )


def add_emergency_protocol(token: ConsentToken, line: ProtocolLine) -> WireRequest:
    form = {
        "consent_token": token.value,
        "protocol_code": line.protocol_code.value,
        "intervention_code": line.intervention_code.value,
        "unit_price": line.unit_price.as_wire(),
        "quantity": str(line.quantity),
    }
    if line.diagnoses:
        form["diagnoses"] = ",".join(
            d.value for d in line.diagnoses
        )  # spec: comma-separated here, JSON on /claims/lines
    return WireRequest("POST", "/claims/emergency/protocols", form=form, multipart=True)


def add_emergency_doctor(token: ConsentToken, doctor: PractitionerRef) -> WireRequest:
    return WireRequest(
        "POST",
        "/claims/doctors",
        json={
            "consent_token": token.value,
            "identification_number": doctor.identification_number,
            "identification_type": doctor.identification_type.value,
            "regulation_body": doctor.regulation_body.value,
        },
    )


def remove_emergency_doctor(token: ConsentToken) -> WireRequest:
    return WireRequest("DELETE", "/claims/doctors", json={"consent_token": token.value})


def open_emt_claim(token: ConsentToken, claim: EmtClaim) -> WireRequest:
    files: dict[str, tuple[str, bytes, str]] = {}
    meta: list[dict[str, str]] = []
    for index, attachment in enumerate(claim.attachments):
        part = f"attachment_{index}"
        files[part] = (attachment.filename, attachment.content, attachment.content_type)
        meta.append(
            {"field": part, "document_type": attachment.wire_document_type, "title": attachment.filename}
        )
    form = {
        "consent_token": token.value,
        "protocol_code": claim.protocol_code.value,
        "case_number": claim.case_number,
        "practitioner_reg_number": claim.practitioner_registration_number,
        "provider_registration_number": claim.provider_registration_number,
        "beneficiary_cr_id": claim.beneficiary.value,
        "otp": claim.otp.code,
        "diagnoses": json.dumps([d.value for d in claim.diagnoses]),
        "interventions": json.dumps([c.value for c in claim.interventions]),
    }
    if meta:
        form["attachments"] = json.dumps(meta)
    return WireRequest(
        "POST", "/claims/emt", form=form, files=files or None, multipart=True, timeout=TimeoutKind.UPLOAD
    )


# ── balances, occupancy, files ──


def utilization(patient: PatientId, intervention: InterventionCode) -> WireRequest:
    return WireRequest(
        "GET",
        "/patients/benefits/utilization",
        params={"patient_id": patient.value, "intervention_code": intervention.value},
    )


def pomsf_balances(patient: PatientId, policy_year: str, principal_member_number: str | None) -> WireRequest:
    params = {"patient_id": patient.value, "policy_year": policy_year}
    if principal_member_number:
        params["principal_member_number"] = principal_member_number
    return WireRequest("GET", "/patients/pomsf-balances", params=params)


def bed_occupancy(facility: FacilityCode) -> WireRequest:
    # Spec says public; UAT requires a bearer token. Authenticated is the safe default.
    return WireRequest("GET", f"/facilities/{facility.value}/beds/occupancy")


def upload(filename: str, content: bytes, content_type: str) -> WireRequest:
    return WireRequest(
        "POST",
        "/uploads",
        files={"file": (filename, content, content_type)},
        multipart=True,
        timeout=TimeoutKind.UPLOAD,
    )


def download_link(file_id: FileId) -> WireRequest:
    return WireRequest("GET", f"/uploads/{file_id.value}")


# ── Shared Health Record ──
#
# Its own consent, separate from the visit's. Reading and writing both carry the per-visit token in
# `X-Consent-Token`; the consent calls that obtain that token do not, because they are what issues it.


def request_shr_consent(request: ShrConsentRequest) -> WireRequest:
    """`POST /shr/consents` — asks DHA to text the patient a code for record access."""
    return WireRequest("POST", "/shr/consents", json=request.as_payload())


def verify_shr_consent(consent_id: str, otp: str, otp_record: str) -> WireRequest:
    """`POST /shr/consents/{id}/verify` — the code plus the record it was issued against.

    `otp_record` is not decorative: a resend issues a fresh one, and verifying with the value from the
    original request fails after a resend.
    """
    return WireRequest(
        "POST",
        f"/shr/consents/{consent_id}/verify",
        json={"otp": otp, "otp_record": otp_record},
    )


def shr_consent_status(consent_id: str) -> WireRequest:
    """`GET /shr/consents/{id}/status` — poll while the patient works through the OTP."""
    return WireRequest("GET", f"/shr/consents/{consent_id}/status")


def resend_shr_otp(consent_id: str) -> WireRequest:
    """`POST /shr/consents/{id}/resend-otp` — answers with a **new** `otp_record`."""
    return WireRequest("POST", f"/shr/consents/{consent_id}/resend-otp")


def shr_open_visits(cr_id: str, facility_id: str) -> WireRequest:
    """`GET /shr/open-visits` — visits this facility already holds consent for.

    Worth calling before asking for consent: a patient with an open visit cannot start another, and
    refreshing its token costs the patient no second OTP.
    """
    return WireRequest(
        "GET",
        "/shr/open-visits",
        params={"patient_id": cr_id, "facility_id": facility_id},
    )


def refresh_shr_consent(visit_id: str) -> WireRequest:
    """`POST /shr/visits/{id}/refresh` — a fresh token while the visit is still open."""
    return WireRequest("POST", f"/shr/visits/{visit_id}/refresh")


def close_shr_visit(visit_id: str) -> WireRequest:
    """`POST /shr/visits/{id}/close` — after this the token can no longer be refreshed."""
    return WireRequest("POST", f"/shr/visits/{visit_id}/close")


def fetch_shr_records(
    token: ShrConsentTokenValue,
    cr_id: str,
    practitioner_id: str,
    resources: Sequence[str] = (),
    *,
    resource_id: str = "",
    page_token: str = "",
    search: Mapping[str, str] | None = None,
) -> WireRequest:
    """`GET /shr/patient-records` — the patient's history from every facility that has treated them.

    `practitioner_id` is a **Health Worker Registry** id, not the KMPDC registration number a claim uses;
    they are different identifiers for the same person and DHA wants the HWR one here.

    Any further FHIR search parameters are forwarded upstream unchanged, so `search` is passed through
    rather than validated — this SDK does not re-implement FHIR search.
    """
    params: dict[str, str] = {"cr_id": cr_id, "practitioner_id": practitioner_id}
    if resources:
        params["resources"] = ",".join(resources)
    if resource_id:
        params["_id"] = resource_id
    if page_token:
        params["page_token"] = page_token
    params.update(search or {})
    return WireRequest(
        "GET",
        "/shr/patient-records",
        params=params,
        headers={"X-Consent-Token": token.value},
    )


def submit_shr_bundle(
    token: ShrConsentTokenValue,
    bundle: Mapping[str, Any],
    *,
    callback_url: str = "",
) -> WireRequest:
    """`POST /shr/bundles` — push our own encounter into the SHR.

    DHA enforces only that the body is a FHIR `Bundle`; everything inside is validated upstream and
    asynchronously, so a 200 means the envelope was accepted, not that the resources were stored. The
    Encounter must reference the visit's EpisodeOfCare and every clinical resource must reference that
    Encounter — a rule DHA states but does not check here, so a malformed bundle fails silently later.
    """
    headers = {"X-Consent-Token": token.value}
    if callback_url:
        headers["X-HIE-Callback"] = callback_url
    return WireRequest("POST", "/shr/bundles", json=dict(bundle), headers=headers)


def shr_resource_labels(resource_name: str = "", code: str = "") -> WireRequest:
    """`GET /shr/resource-labels` — what a consent grants access to. One of the two is required."""
    params: dict[str, str] = {}
    if resource_name:
        params["resource_name"] = resource_name
    if code:
        params["code"] = code
    return WireRequest("GET", "/shr/resource-labels", params=params)


def query_shr_referrals(query: ShrReferralQuery) -> WireRequest:
    """`GET /shr/ServiceRequest` — referrals addressed to, or raised by, an organisation.

    **No `X-Consent-Token`, and that is not an omission.** DHA scopes this query by organisation rather
    than by patient: it answers "which referrals point at this facility", which is a question about our own
    workload, not a read of somebody's record. Sending a consent token here would be meaningless, and — more
    to the point — *requiring* one would make an inbox impossible, since a referral has to be visible before
    the patient it concerns has arrived to consent to anything.

    The parameter names carry FHIR's `:Organization` reference-type modifier; `ShrReferralQuery.as_params`
    owns that spelling.
    """
    return WireRequest("GET", "/shr/ServiceRequest", params=query.as_params())


def query_shr_observations(
    token: ShrConsentTokenValue,
    subject: str,
    practitioner_uid: str,
    *,
    page_token: str = "",
) -> WireRequest:
    """`GET /shr/Observation` — a patient's observations as a FHIR `searchset`.

    Two headers, not one: `X-Consent-Token` as everywhere else in the SHR, **and** `X-PUID`, the
    practitioner's unique identifier. `X-PUID` is required on this endpoint and on no other in this SDK —
    elsewhere the reading clinician travels as the `practitioner_id` *query* parameter (see
    `fetch_shr_records`). Same fact, different place, and DHA rejects the request if it is in the wrong one.

    Largely covered by `/shr/patient-records?resources=Observation`; it exists because DHA publishes it and
    because paging a single resource type is cheaper than paging the lot.
    """
    params: dict[str, str] = {"subject": subject}
    if page_token:
        params["page_token"] = page_token
    return WireRequest(
        "GET",
        "/shr/Observation",
        params=params,
        headers={"X-Consent-Token": token.value, "X-PUID": practitioner_uid},
    )


def shr_security_labels() -> WireRequest:
    """`GET /shr/security-labels` — the whole catalogue of confidentiality and sensitivity labels.

    Takes no parameters and changes rarely, so a caller is expected to fetch it once and keep it. Distinct
    from `shr_resource_labels`, which answers *which labels apply to a given resource type*; this answers
    *what the codes mean*.
    """
    return WireRequest("GET", "/shr/security-labels")


def search_facilities(
    identifier: str = "",
    identifier_type: FacilityIdentifierType = FacilityIdentifierType.FR_CODE,
    name: str = "",
) -> WireRequest:
    """`GET /facilities/search` — the Facility Registry, by identifier or by name.

    The query key is **`identifier-type`**, hyphenated, unlike every snake_case parameter elsewhere in this
    API. `identifier_type` is only sent alongside an `identifier`; on a name search DHA has nothing to apply
    it to.
    """
    params: dict[str, str] = {}
    if identifier:
        params["identifier"] = identifier
        params["identifier-type"] = identifier_type.value
    if name:
        params["name"] = name
    if not params:
        raise RequestValidationError(
            [Violation("facility", "a facility search needs an identifier or a name")]
        )
    return WireRequest("GET", "/facilities/search", params=params)


def find_health_worker(
    identification_number: str,
    identification_type: IdentificationType = IdentificationType.REGISTRATION_NUMBER,
    regulator: str = "",
) -> WireRequest:
    """`GET /api/v1/professionals` — the Health Worker Registry.

    Two uses. It resolves a regulator's registration number to the registry id the Shared Health Record
    wants as `practitioner_id`, and it checks a registration number belongs to somebody real before a
    pre-auth is filed against it — which is otherwise found out by a rejection days later.

    **`regulator` is required, and UPPER-case — not the spelling DHA's own error prints.** Its rejection
    reads `invalid practitioner regulator: kmpdc valid choices are [kmpdc coc ppb nck]`, which lists the
    choices in lower case and refuses them in lower case. Tested one spelling at a time on UAT, 2026-09-27:

        kmpdc  → rejected        KMPDC → accepted
        Kmpdc  → rejected        PPB   → accepted
        ppb    → rejected

    So the message is describing a case-insensitive set it does not implement. Sent upper-case, which is
    also how every other part of this API spells a regulator.

    Note `ppb` — the Pharmacy and Poisons Board — which `RegulationBody` does not carry, because a claim
    never names one.
    """
    if not regulator.strip():
        raise ValueError("the health worker registry requires a regulator: KMPDC, COC, PPB or NCK")
    params = {
        "identification_number": identification_number,
        "identification_type": identification_type.value,
        "regulator": regulator.strip().upper(),
    }
    return WireRequest("GET", "/professionals", params=params)


# ── status callbacks ───────────────────────────────────────────────────────────────────────────────
#
# The management API for DHA's push channel. Note the two shapes of path: endpoints are addressed under
# a tenant when they are created or listed, and *without* one once they have an id. That asymmetry is
# DHA's, not a transcription error.


def list_callback_endpoints(tenant: str, entity_type: str = "") -> WireRequest:
    params = {"entity_type": entity_type} if entity_type else {}
    return WireRequest("GET", f"/tenants/{tenant}/endpoints", params=params)


def register_callback_endpoint(tenant: str, endpoint: NewCallbackEndpoint) -> WireRequest:
    body: dict[str, object] = {
        "name": endpoint.name.strip(),
        "base_url": endpoint.base_url.strip(),
        "entity_type": endpoint.entity_type.value,
        "environment": endpoint.environment.value,
        "auth_type": endpoint.auth_type.value,
    }
    if endpoint.secret_ref.strip():
        body["secret_ref"] = endpoint.secret_ref.strip()
    if endpoint.facility_fr_code.strip():
        body["facility_fr_code"] = endpoint.facility_fr_code.strip()
    if endpoint.tenant_code.strip():
        body["tenant_code"] = endpoint.tenant_code.strip()
    if endpoint.timeout_ms is not None:
        body["timeout_ms"] = endpoint.timeout_ms
    if endpoint.headers:
        body["headers"] = dict(endpoint.headers)
    return WireRequest("POST", f"/tenants/{tenant}/endpoints", json=body)


def update_callback_endpoint(endpoint_id: str, changes: CallbackEndpointUpdate) -> WireRequest:
    body: dict[str, object] = {}
    if changes.name is not None:
        body["name"] = changes.name
    if changes.base_url is not None:
        body["base_url"] = changes.base_url
    if changes.entity_type is not None:
        body["entity_type"] = changes.entity_type.value
    if changes.environment is not None:
        body["environment"] = changes.environment.value
    if changes.auth_type is not None:
        body["auth_type"] = changes.auth_type.value
    if changes.secret_ref is not None:
        body["secret_ref"] = changes.secret_ref
    if changes.tenant_code is not None:
        body["tenant_code"] = changes.tenant_code
    if changes.timeout_ms is not None:
        body["timeout_ms"] = changes.timeout_ms
    if changes.headers is not None:
        body["headers"] = dict(changes.headers)
    if changes.is_active is not None:
        body["is_active"] = changes.is_active
    return WireRequest("PATCH", f"/tenants/endpoints/{endpoint_id}", json=body)


def delete_callback_endpoint(endpoint_id: str) -> WireRequest:
    """Takes the endpoint and **every operation under it**. Delivery stops at once."""
    return WireRequest("DELETE", f"/tenants/endpoints/{endpoint_id}")


def list_callback_operations(tenant: str, endpoint_id: str, action: str = "") -> WireRequest:
    params = {"action": action} if action else {}
    return WireRequest("GET", f"/tenants/{tenant}/endpoints/{endpoint_id}/operations", params=params)


def register_callback_operation(
    tenant: str, endpoint_id: str, operation: NewCallbackOperation
) -> WireRequest:
    """`tenant` here is **not** a tenant lookup: DHA uses it to backfill the endpoint's
    `facility_fr_code` when that is empty, so pass the FR code."""
    body: dict[str, object] = {
        "name": operation.name.strip(),
        "action": operation.action,
        "method": operation.method.strip().upper(),
        "request_content_type": operation.request_content_type,
    }
    if operation.path.strip():
        body["path"] = operation.path.strip()
    if operation.path_url_override.strip():
        body["path_url_override"] = operation.path_url_override.strip()
    if operation.timeout_ms is not None:
        body["timeout_ms"] = operation.timeout_ms
    if operation.headers:
        body["headers"] = dict(operation.headers)
    return WireRequest("POST", f"/tenants/{tenant}/endpoints/{endpoint_id}/operations", json=body)


def read_callback_operation(operation_id: str) -> WireRequest:
    """Returns inactive operations too — the only way to tell "paused" from "deleted"."""
    return WireRequest("GET", f"/tenants/endpoints/operations/{operation_id}")


def update_callback_operation(operation_id: str, changes: CallbackOperationUpdate) -> WireRequest:
    body: dict[str, object] = {}
    if changes.name is not None:
        body["name"] = changes.name
    if changes.action is not None:
        body["action"] = changes.action
    if changes.method is not None:
        body["method"] = changes.method.strip().upper()
    if changes.path is not None:
        body["path"] = changes.path
    if changes.path_url_override is not None:
        body["path_url_override"] = changes.path_url_override
    if changes.request_content_type is not None:
        body["request_content_type"] = changes.request_content_type
    if changes.timeout_ms is not None:
        body["timeout_ms"] = changes.timeout_ms
    if changes.headers is not None:
        body["headers"] = dict(changes.headers)
    if changes.is_active is not None:
        body["is_active"] = changes.is_active
    return WireRequest("PATCH", f"/tenants/endpoints/operations/{operation_id}", json=body)


def delete_callback_operation(operation_id: str) -> WireRequest:
    """Leaves the endpoint standing; only this operation's deliveries stop."""
    return WireRequest("DELETE", f"/tenants/endpoints/operations/{operation_id}")


# ── OTP whitelisting ────────────────────────────────────────────────────────────────────────────────


def create_otp_whitelist(w: OtpWhitelistRequest) -> WireRequest:
    """`POST /patients/otp-whitelists` — ask SHA to accept an OTP for a member it will not OTP.

    SHA's own remedy when biometrics cannot match a beneficiary: an officer reviews the request and,
    if granted, the OTP path opens for that member. Multipart, because the evidence travels with it —
    and `attachments` is a **JSON string inside a form field**, not a JSON body, naming the form field
    each file arrives under. That indirection is DHA's, and it is why this cannot be a plain POST.
    """
    attachments = [
        {
            "document_title": a.filename,
            "document_type": a.wire_document_type,
            "file_field_name": f"attachments_file_blob_{i}" if i else "attachments_file_blob",
        }
        for i, a in enumerate(w.attachments)
    ]
    form = {
        "reason_type": w.reason_type,
        "reason": w.reason,
        "beneficiary_cr_id": w.beneficiary.value,
        "biometric_attempts": str(w.biometric_attempts),
        "attachments": json.dumps(attachments),
    }
    if w.facility_fr_code:
        form["facility_fr_code"] = w.facility_fr_code
    files = {
        entry["file_field_name"]: (a.filename, a.content, a.content_type)
        for entry, a in zip(attachments, w.attachments, strict=True)
    }
    return WireRequest(
        "POST",
        "/patients/otp-whitelists",
        form=form,
        files=files or None,
        multipart=True,
        timeout=TimeoutKind.UPLOAD,
    )


def get_otp_whitelist(beneficiary: PatientId, facility_fr_code: str) -> WireRequest:
    """`GET /patients/otp-whitelists/callback` — what SHA has decided about this member's requests.

    The path says `callback`, which it is not: DHA names the read after the callback that delivers the
    same verdict. Kept verbatim because the server is the authority on its own routes.
    """
    params = {"beneficiary_cr_id": beneficiary.value}
    if facility_fr_code:
        params["facility_fr_code"] = facility_fr_code
    return WireRequest("GET", "/patients/otp-whitelists/callback", params=params)


# ── minors fingerprint consent ──
#
# A minor has no national ID, so eKYC cannot verify one: SHA forwards the member's national ID as
# `subject_id_number` and there is nothing to forward. These five endpoints are the only consent route a
# child has. Three of them are asynchronous — `202` and a callback, with no verdict in the response.
#
# `workstation_id` here, against eKYC's `work_station_id`. DHA spells the same concept two ways on two
# endpoints, which is why `CaptureStation` exists beside `BiometricContext` instead of replacing it.


def enrol_minor_fingerprint(
    beneficiary: PatientId, position: int, station: CaptureStation, deadline_seconds: int | None = None
) -> WireRequest:
    """`POST /biometrics/enrollments` — first capture at one finger position.

    The print is stored but **not** usable for consent until `verify_minor_fingerprint` confirms it.
    Enrolment is per finger, so this is sent once per position the child needs.
    """
    body: dict[str, object] = {
        "beneficiary_code": beneficiary.value,
        "position": finger_position(position),
        **station.as_payload(),
    }
    if deadline_seconds is not None:
        body["deadline_seconds"] = deadline_seconds
    return WireRequest("POST", "/biometrics/enrollments", json=body)


def verify_minor_fingerprint(
    beneficiary: PatientId, position: int, station: CaptureStation, deadline_seconds: int | None = None
) -> WireRequest:
    """`POST /biometrics/enrollments/verify` — second capture, matched against the print already enrolled.

    `position` must be one already enrolled. A finger has a small number of verification attempts within a
    short window; once spent it is retired and must be enrolled again.
    """
    body: dict[str, object] = {
        "beneficiary_code": beneficiary.value,
        "position": finger_position(position),
        **station.as_payload(),
    }
    if deadline_seconds is not None:
        body["deadline_seconds"] = deadline_seconds
    return WireRequest("POST", "/biometrics/enrollments/verify", json=body)


def minor_enrollment_status(beneficiary: PatientId) -> WireRequest:
    """`GET /biometrics/enrollment-status` — the only synchronous call here, and it touches no hardware."""
    return WireRequest("GET", "/biometrics/enrollment-status", params={"beneficiary_code": beneficiary.value})


def match_minor_fingerprint(
    beneficiary: PatientId,
    station: CaptureStation,
    position: int = ANY_FINGER,
    deadline_seconds: int | None = None,
) -> WireRequest:
    """`POST /biometrics/matches` — dispatch a match to the workstation. `202` and a `match_id`.

    `health_id` is the child's own CR code, dependant suffix included, and **must equal the `patient_id`
    sent later** to `/claims/visit` or `/claims/authorize`: authorization compares the two and refuses a
    mismatch. Dependants differ from their principal by one trailing character, so this is sent as the
    child's own code and never derived from the principal's.
    """
    body: dict[str, object] = {
        "health_id": beneficiary.value,
        "position": finger_position(position, allow_any=True),
        **station.as_payload(),
    }
    if deadline_seconds is not None:
        body["deadline_seconds"] = deadline_seconds
    return WireRequest("POST", "/biometrics/matches", json=body)


def minor_match_status(match_id: MatchRequestId) -> WireRequest:
    """`GET /biometrics/matches/{match_id}` — the reconciliation read, for a caller that missed its callback.

    DHA: "It should not be called in a loop." Used once, on a callback or on a lapsed deadline, it is what
    the endpoint is for.
    """
    return WireRequest("GET", f"/biometrics/matches/{match_id.value}")
