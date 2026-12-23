"""Wire models → domain read models. The only place that knows both vocabularies."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from sha_claim.adapters.wire.parsing import parse_date, parse_datetime
from sha_claim.adapters.wire.schemas.authorization import (
    AuthorizationWire,
    AuthorizedInterventionWire,
    ElectivePreauthWire,
    VerificationRequestWire,
)
from sha_claim.adapters.wire.schemas.benefits import (
    BedOccupancyWire,
    BenefitPackageWire,
    FundLimitWire,
    InterventionWire,
    SubBenefitWire,
    UtilizationWire,
)
from sha_claim.adapters.wire.schemas.biometrics import (
    CaptureJobWire,
    EnrollmentStatusWire,
    MatchAttemptWire,
    MatchResultWire,
)
from sha_claim.adapters.wire.schemas.callbacks import CallbackEndpointWire, CallbackOperationWire
from sha_claim.adapters.wire.schemas.claim import (
    ClaimAttachmentWire,
    ClaimDiagnosisWire,
    ClaimInterventionWire,
    ClaimLineWire,
    InvoiceWire,
    LineResubmissionWire,
    NextOfKinContactWire,
    PayerClaimWire,
    VirtualClaimWire,
)
from sha_claim.adapters.wire.schemas.eligibility import CoverageWire, EligibilityWire, SchemeWire
from sha_claim.adapters.wire.schemas.emergency import EmergencyProtocolWire
from sha_claim.adapters.wire.schemas.facility import FacilityRecordWire
from sha_claim.adapters.wire.schemas.files import DownloadLinkWire, StoredFileWire
from sha_claim.adapters.wire.schemas.preauth import EarlyDischargeWire, PreauthorizationWire
from sha_claim.adapters.wire.schemas.prescription import DispenseWire, DosageWire, PrescriptionWire
from sha_claim.adapters.wire.schemas.registry import HealthWorkerWire, PatientContactWire, PatientRecordWire
from sha_claim.adapters.wire.schemas.shr import (
    ShrBundleReceiptWire,
    ShrConsentStatusWire,
    ShrConsentWire,
    ShrOpenVisitsWire,
    ShrSecurityLabelWire,
    ShrVerificationWire,
    ShrVisitClosedWire,
)
from sha_claim.domain.benefits import (
    BedOccupancy,
    BenefitPackage,
    FundLimit,
    InterventionCoverage,
    RequiredClaimDocument,
    SubBenefit,
    UtilizationBalance,
)
from sha_claim.domain.biometrics import (
    CaptureJob,
    EnrollmentStatus,
    JobId,
    MatchAttempt,
    MatchRequestId,
    MatchResult,
    MatchStatus,
)
from sha_claim.domain.callbacks import (
    CallbackAuthType,
    CallbackEndpoint,
    CallbackEntityType,
    CallbackEnvironment,
    CallbackOperation,
)
from sha_claim.domain.claim import (
    ClaimAttachment,
    ClaimDiagnosis,
    ClaimIntervention,
    ClaimLine,
    Invoice,
    LineResubmission,
    NextOfKinContact,
    PayerClaimRecord,
    VirtualClaim,
)
from sha_claim.domain.codes import Icd11Code, InterventionCode, ProtocolCode
from sha_claim.domain.consent import (
    Authorization,
    AuthorizedIntervention,
    ElectivePreauth,
    VerificationRequest,
)
from sha_claim.domain.eligibility import Coverage, DateRange, Eligibility, Scheme
from sha_claim.domain.emergency import EmergencyProtocol
from sha_claim.domain.enums import (
    AuthorizationReason,
    AuthorizationStatus,
    ClaimWorkflowState,
    CoverageStatus,
    EligibilityStatus,
    PaymentMechanism,
    ServiceType,
)
from sha_claim.domain.facility import FacilityAddress, FacilityBeds, FacilityRecord
from sha_claim.domain.files import DownloadLink, StoredFile
from sha_claim.domain.identifiers import (
    AttachmentId,
    ClaimGuid,
    ConsentToken,
    FileId,
    InvoiceNumber,
    LineGuid,
    PatientId,
)
from sha_claim.domain.money import Money
from sha_claim.domain.practitioner import HealthWorker
from sha_claim.domain.preauth import Preauthorization
from sha_claim.domain.preauth_chain import EarlyDischargeQuote, FirstChargeType
from sha_claim.domain.prescription import Dispense, Dosage, Prescription
from sha_claim.domain.registry import Dependant, OtherIdentification, PatientContact, PatientRecord
from sha_claim.domain.shr import (
    ShrBundleReceipt,
    ShrConsent,
    ShrConsentState,
    ShrConsentTokenValue,
    ShrSecurityLabel,
    ShrVerification,
    ShrVisitClosed,
    label_kind_for,
)


def to_eligibility(w: EligibilityWire) -> Eligibility:
    return Eligibility(
        patient_id=_patient(w.member_cr_number),
        full_name=w.full_name,
        status=EligibilityStatus.parse(w.status_code),
        status_description=w.status_desc,
        schemes=tuple(_to_scheme(s) for s in w.schemes),
        date_of_birth=parse_date(w.date_of_birth),
        gender=w.gender,
        age=w.age,
        is_alive=w.is_alive,
        whitelisted_for_otp=w.whitelisted_for_otp,
        facility_biometrics_enforced=w.facility_biometrics_enforced,
        facility_contracts=tuple(w.facility_contracts or ()),
        extra=w.unmodelled(),
    )


def to_benefit_package(w: BenefitPackageWire) -> BenefitPackage:
    return BenefitPackage(code=w.parent_benefit_code, name=w.parent_benefit)


def to_sub_benefit(w: SubBenefitWire) -> SubBenefit:
    return SubBenefit(
        code=w.code, name=w.name, parent_code=w.parent_benefit_code, access_point=w.access_point
    )


def to_intervention_coverage(w: InterventionWire) -> InterventionCoverage:
    return InterventionCoverage(
        code=InterventionCode(w.code),
        name=w.name,
        payment_mechanism=PaymentMechanism.parse(w.payment_mechanism),
        # The union stays: "does anything need approving" is what a billing screen asks, and
        # reading "no" when one is wanted lets a line be sent that SHA will refuse.
        needs_preauth=w.needs_preauth or w.needs_manual_preauth_approval,
        # ...and the flag itself is carried too, because the union cannot say which *kind* of
        # pre-auth this is, and it was previously parsed and discarded here. Being a declared
        # field on the wire model, it did not even survive in `extra`.
        needs_manual_preauth_approval=w.needs_manual_preauth_approval,
        needs_doctor_authorization=w.needs_doctor_authorization,
        access_point=w.access_point,
        overall_tariff=_money(w.overall_tariff),
        # The three prices DHA publishes, each kept as sent. Which one a screen shows is a display
        # decision and is made once, in the UI's tariff helper — not here, where it would be made
        # twice and differently.
        keph_level_tariff=_money(w.keph_level_tariff),
        fallback_tariff=_money(w.fallback_overall_tariff),
        level_tariffs=_level_tariffs(w),
        tariff_per_additional_kilometer=_money(w.tariff_per_additional_kilometer),
        global_period=_whole_number(w.global_period),
        applicable_schemes=tuple(w.applicable_schemes),
        fund=w.fund,
        sub_benefit_code=w.sub_benefit_code,
        required_preauth_document_types=tuple(w.required_preauth_document_types),
        optional_preauth_document_types=tuple(w.optional_preauth_document_types),
        # Deduplicated, order kept: DHA repeats entries in this one.
        applicable_document_types=tuple(dict.fromkeys(w.applicable_document_types)),
        optional_document_types=tuple(dict.fromkeys(w.optional_document_types)),
        required_claim_documents=tuple(
            RequiredClaimDocument(
                key=str(d.get("key", "")),
                label=str(d.get("label", "")),
                any_of=tuple(str(x) for x in (d.get("anyOf") or d.get("any_of") or ())),
            )
            for d in w.required_claim_documents
            if isinstance(d, dict)
        ),
        requires_surgical_preauth=w.requires_surgical_preauth,
        requires_renal_preauth=w.requires_renal_preauth,
        requires_oncology_preauth=w.requires_oncology_preauth,
        requires_radiology_preauth=w.requires_radiology_preauth,
        requires_optical_preauth=w.requires_optical_preauth,
        is_multisession=w.is_multisession,
        extra=w.unmodelled(),
    )


def to_authorization(w: AuthorizationWire) -> Authorization:
    return Authorization(
        guid=w.guid,
        token=w.token,
        auth_code=w.auth_code,
        status=AuthorizationStatus.parse(w.status),
        reason=AuthorizationReason.parse(w.authorization_reason),
        notes=w.notes,
        label=w.label,
        is_open=w.is_open,
        benefit_type=w.benefit_type,
        beneficiary=_patient(w.beneficiary_code),
        beneficiary_name=w.beneficiary_name,
        provider_fid=w.provider_fid,
        interventions=tuple(_to_authorized_intervention(i) for i in w.interventions),
        expiry=parse_datetime(w.expiry),
        overall_preauth_finalised=w.overall_preauth_finalised,
        record_id=w.id,
        ekyc_token=w.ekyc_token,
        verification=_to_verification_request(w.sha_verification_request),
        is_elective=w.is_elective,
        server_needs_preauth=w.needs_preauth,
        elective_preauth=_to_elective_preauth(w.elective_preauth),
        extra=w.unmodelled(),
    )


def _to_elective_preauth(w: ElectivePreauthWire | None) -> ElectivePreauth | None:
    if w is None:
        return None
    return ElectivePreauth(
        is_elective=w.is_elective,
        status=w.status,
        doctor_review_status=w.doctor_review_status,
        preauth_type=w.preauth_type,
        member_name=w.member_name,
        service_start=parse_datetime(w.service_start),
        service_end=parse_datetime(w.service_end),
    )


def _to_verification_request(w: VerificationRequestWire | None) -> VerificationRequest | None:
    """None on the OTP path — only a biometric authorization carries a capture URL."""
    if w is None:
        return None
    return VerificationRequest(
        request_url=w.request_url,
        embed_expiry=w.embed_expiry,
        embeded_token=w.embeded_token,
        request_id=w.request_id,
    )


def to_virtual_claim(w: VirtualClaimWire) -> VirtualClaim:
    return VirtualClaim(
        consent_token=ConsentToken(w.authorization_code),
        guid=ClaimGuid(w.id) if w.id.strip() else None,
        claim_id=w.claim_id,
        workflow_state=ClaimWorkflowState(w.workflow_state or "UNKNOWN"),
        claim_auth_status=w.claim_auth_status,
        service_type=_service_type(w.service_type),
        patient_name=w.patient_name,
        member_number=w.member_number,
        payer_name=w.payer_name,
        scheme_name=w.scheme_name,
        currency=w.currency or "KES",
        total_amount=_money(w.total_claim_amount, w.currency),
        net_amount=_money(w.total_claim_net_amount, w.currency),
        total_copay=_money(w.total_claim_copay, w.currency),
        total_discount=_money(w.total_claim_discount, w.currency),
        invoice_number=InvoiceNumber(w.invoice_number) if w.invoice_number.strip() else None,
        visit_number=w.visit_number,
        visit_start=parse_datetime(w.visit_start),
        visit_end=parse_datetime(w.visit_end),
        interventions=tuple(to_claim_intervention(i) for i in w.interventions),
        diagnoses=tuple(to_claim_diagnosis(d) for d in w.claim_diagnoses),
        attachments=tuple(to_claim_attachment(a) for a in w.claim_attachments),
        invoices=tuple(to_invoice(i, w.currency) for i in w.invoices),
        is_negative=w.is_negative,
        is_zero=w.is_zero,
        extra=w.unmodelled(),
    )


def to_claim_intervention(w: ClaimInterventionWire) -> ClaimIntervention:
    return ClaimIntervention(
        code=InterventionCode(w.intervention_code),
        name=w.intervention_name,
        payment_mechanism=PaymentMechanism.parse(w.intervention_payment_mechanism),
        needs_preauth=w.needs_preauth,
        preauth_exists=w.preauth_exist,
        workflow_state=w.workflow_state,
        sub_benefit_code=w.sub_benefit_code,
        fund=w.intervention_fund,
        overall_tariff=_money(w.intervention_overall_tariff),
        applicable_document_types=tuple(w.applicable_document_types),
        required_preauth_document_types=tuple(w.required_preauth_document_types),
        bill_from=parse_datetime(w.bill_from),
        bill_to=parse_datetime(w.bill_to),
        accrued_per_diem_days=w.accrued_per_diem_days or 0,
        accrued_per_diem=_money(w.accrued_per_diem_amount),
        keph_level_tariff=_money(w.keph_level_tarrif),
        links_approved_preauths=w.links_approved_preauths,
        extra=w.unmodelled(),
    )


def to_claim_diagnosis(w: ClaimDiagnosisWire) -> ClaimDiagnosis:
    return ClaimDiagnosis(
        code=_icd(w.diagnosis_code),
        name=w.diagnosis_name,
        intervention_code=_intervention(w.intervention_code),
        record_id=w.claim_diagnosis_id,
        is_flagged=w.is_flagged_diagnosis,
        recorded_on=parse_datetime(w.recorded_on),
        extra=w.unmodelled(),
    )


def to_claim_line(w: ClaimLineWire) -> ClaimLine:
    return ClaimLine(
        guid=LineGuid(w.id) if w.id.strip() else None,
        intervention_code=_intervention(w.intervention_code),
        item_code=w.item_code,
        item_name=w.item_name,
        quantity=_decimal(w.quantity),
        unit_price=_money(w.unit_price),
        total_amount=_money(w.line_total_amount),
        net_amount=_money(w.line_net_amount),
        copay=_money(w.line_copay),
        scheme_code=w.scheme_code,
        charge_date=parse_date(w.charge_date),
        bill_from=parse_datetime(w.bill_from),
        bill_to=parse_datetime(w.bill_to),
        is_active=w.is_active,
        doctor_name=w.doctor_name,
        rebate_amount=_money(w.nhif_rebate_amount),
        sponsor_net=_money(w.sponsor_net_price),
        patient_net=_money(w.patient_net_price),
        benefit_exceeded=w.uhc_exceeded,
        extra=w.unmodelled(),
    )


def to_claim_attachment(w: ClaimAttachmentWire) -> ClaimAttachment:
    return ClaimAttachment(
        attachment_id=AttachmentId(w.id) if w.id.strip() else None,
        title=w.title,
        attachment_type=w.attachment_type,
        intervention_code=_intervention(w.intervention_code),
        description=w.description,
        extra=w.unmodelled(),
    )


def _notes_text(raw: object) -> str:
    """`preauthNotes` flattened to one line, whatever shape DHA sent it in.

    The field carries SHA's reason for a refusal and its instruction on a clarification, and it is
    the only place either exists — but the portal publishes no inner schema for it, no guide shows
    an example and none has been seen on UAT. So every plausible shape is read and anything
    unrecognised yields `""`. Saying nothing is correct here; inventing a sentence would be putting
    words in SHA's mouth on a clinical refusal.

    De-duplicated because SHA repeats a note when a request is clarified more than once, and the
    same sentence three times reads as three separate problems.
    """

    def one(entry: object) -> str:
        if isinstance(entry, str):
            return entry.strip()
        if isinstance(entry, (int, float)) and not isinstance(entry, bool):
            return str(entry)
        if isinstance(entry, Mapping):
            for key in ("note", "notes", "text", "message", "reason", "comment", "description"):
                value = entry.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
        return ""

    if raw in (None, "", [], {}):
        return ""
    entries = raw if isinstance(raw, (list, tuple)) else [raw]
    seen: dict[str, None] = {}
    for entry in entries:
        text = one(entry)
        if text:
            seen.setdefault(text, None)
    return " · ".join(seen)


def to_preauthorization(w: PreauthorizationWire) -> Preauthorization:
    currency = w.provider_currency or "KES"
    return Preauthorization(
        guid=w.guid,
        token=w.token,
        intervention_code=_intervention(w.intervention_code),
        status=w.status,
        doctor_review_status=w.doctor_review_status,
        needs_doctor_approval=w.needs_doctor_approval,
        doctor_approved=w.doctor_approved,
        doctors_required=w.number_of_preauth_doctors_required,
        is_request_phase=w.is_request_phase,
        is_response_phase=w.is_response_phase,
        total_estimated=_money(w.total_estimated_amount_for_preauth, currency),
        interim_approved=_money(w.total_interim_approved_amount_for_preauth, currency),
        final_approved=_money(w.final_approved_amount, currency),
        service_start=parse_datetime(w.service_start),
        service_end=parse_datetime(w.service_end),
        provider_notification_email=w.provider_notification_email,
        member_name=w.member_name,
        description=w.description,
        countdown=w.countdown,
        is_elective=w.is_elective,
        record_id=w.id,
        approval_sequence=w.approval_sequence,
        preauth_notes=_notes_text(w.preauth_notes),
        extra=w.unmodelled(),
    )


def to_early_discharge_quote(w: EarlyDischargeWire) -> EarlyDischargeQuote:
    return EarlyDischargeQuote(
        amount_to_bill=_money(w.amount_to_bill),
        original_preauth_amount=_money(w.original_pre_auth_amount),
        original_first_charge=_money(w.original_first_charge),
        revised_first_charge=_money(w.revised_first_charge),
        first_charge_reduction=_money(w.first_charge_reduction),
        first_charge_type=FirstChargeType.parse(w.first_charge_type),
        authorized_per_diem_days=w.authorized_per_diem_days,
        actual_per_diem_days=w.actual_per_diem_days,
        authorized_discharge_date=parse_date(w.authorized_discharge_date),
        actual_discharge_date=parse_date(w.actual_discharge_date),
        intervention_code=_intervention(w.intervention_code),
        civil_servant=w.civil_servant,
        extra=w.unmodelled(),
    )


def to_invoice(w: InvoiceWire, currency: str) -> Invoice:
    return Invoice(
        invoice_id=w.id,
        invoice_number=InvoiceNumber(w.invoice_number) if w.invoice_number.strip() else None,
        invoice_type=w.invoice_type,
        workflow_state=w.workflow_state,
        dispatch_status=w.dispatch_status,
        total_amount=_money(w.total_inv_amount, currency),
        net_amount=_money(w.total_inv_net_amount, currency),
        copay=_money(w.total_inv_copay, currency),
        discount=_money(w.total_inv_discount, currency),
        lines=tuple(to_claim_line(line) for line in w.lines),
        invoice_date=parse_date(w.invoice_date),
        extra=w.unmodelled(),
    )


def to_next_of_kin_contact(w: NextOfKinContactWire) -> NextOfKinContact:
    return NextOfKinContact(
        guid=w.guid,
        full_name=w.next_of_kin_full_name,
        id_number=w.next_of_kin_id_number,
        contact_value=w.contact_value,
        contact_type=w.contact_type,
        is_verified=w.is_verified,
        is_confirmed=w.is_confirmed,
        is_main_contact=w.is_main_contact,
        owner_type=w.owner_type,
        extra=w.unmodelled(),
    )


def to_line_resubmission(w: LineResubmissionWire) -> LineResubmission:
    return LineResubmission(
        line=LineGuid(w.line_id) if w.line_id.strip() else None,
        status=w.status,
        message=w.message,
        resubmitted_at=parse_datetime(w.resubmitted_at),
        # The server has answered this one with all four fields empty. Without the rest of the payload
        # there is nothing to tell a reopen that happened from one that did not.
        extra=w.unmodelled(),
    )


def to_prescription(w: PrescriptionWire) -> Prescription:
    return Prescription(
        guid=w.guid,
        code=w.code,
        status=w.status,
        doctor_review_status=w.doctor_review_status,
        intervention_code=_intervention(w.intervention.code) if w.intervention else None,
        dosage=tuple(to_dosage(d) for d in w.dosage),
        record_id=w.id,
        extra=w.unmodelled(),
    )


def to_dispense(w: DispenseWire) -> Dispense:
    return Dispense(
        record_id=w.id,
        status=w.status,
        dosages=tuple(to_dosage(d) for d in w.dispense_dosages),
        extra=w.unmodelled(),
    )


def to_dosage(w: DosageWire) -> Dosage:
    return Dosage(
        medication=w.medication,
        medication_identifier=w.medication_identifier,
        dose_quantity=_optional_decimal(w.dose_quantity),
        dose_unit=w.dose_unit,
        frequency=_optional_int(w.frequency),
        period_unit=w.period_unit,
        duration=str(w.duration) if w.duration not in (None, "") else "",
        duration_unit=w.duration_unit,
        route=w.route,
        start_date=parse_date(w.start_date),
        end_date=parse_date(w.end_date),
        price=_money(w.medication_price),
        status=w.status,
        extra=w.unmodelled(),
    )


def to_emergency_protocol(w: EmergencyProtocolWire) -> EmergencyProtocol:
    return EmergencyProtocol(
        code=ProtocolCode(w.protocol_code or "UNKNOWN"),
        name=w.name,
        protocol_type=w.protocol_type,
        classification=w.protocol_classification_type,
        status=w.status,
        tariff=_money(w.applicable_tariff),
        guid=w.guid,
        extra=w.unmodelled(),
    )


def to_utilization(w: UtilizationWire) -> UtilizationBalance:
    detail = w.computational_detail
    return UtilizationBalance(
        intervention_code=_intervention(w.code),
        patient_id=w.cr_id,
        limit_scope=w.limit_scope,
        individual_max=_money(w.individual_max_limit),
        individual_utilised=_money(w.individual_utilised_limit),
        household_max=_money(w.household_max_limit),
        household_utilised=_money(w.household_utilised_limit),
        available_amount=_money(detail.limit_available_amount) if detail else None,
        eligible=detail.eligibility if detail else None,
        next_availability=w.next_availability or (detail.next_available_date if detail else ""),
        funds=tuple(_to_fund_limit(f) for f in w.fund_utilization_limit),
        extra=w.unmodelled(),
    )


def _to_fund_limit(w: FundLimitWire) -> FundLimit:
    return FundLimit(w.fund_type, _money(w.max_amount), _money(w.utilised_amount), _money(w.available_amount))


def to_bed_occupancy(w: BedOccupancyWire) -> BedOccupancy:
    b = w.bed_occupancy_rate
    return BedOccupancy(
        facility_name=w.name,
        level=w.bp_level,
        total_beds=b.total_number_of_bed,
        total_inpatient_visits=b.total_ip_visits,
        normal_beds=b.number_of_normal_bed,
        icu_beds=b.number_of_icu_bed,
        hdu_beds=b.number_of_hdu_bed,
        dialysis_beds=b.number_of_dialysis_bed,
        baby_cots=b.number_of_baby_cot,
        extra=w.unmodelled(),
    )


def to_stored_file(w: StoredFileWire) -> StoredFile:
    raw_id = w.file_id or w.id
    return StoredFile(FileId(raw_id) if raw_id.strip() else None, w.path or w.url, extra=w.unmodelled())


def to_download_link(w: DownloadLinkWire) -> DownloadLink:
    data = w.data if isinstance(w.data, dict) else {}
    url = str(
        data.get("url") or data.get("download_url") or (w.data if isinstance(w.data, str) else "") or ""
    )
    return DownloadLink(url=url, message=w.message, extra=data)


def to_payer_record(w: PayerClaimWire) -> PayerClaimRecord:
    return PayerClaimRecord(
        guid=w.guid,
        provider_claim_no=w.provider_claim_no,
        tracking_number=w.tracking_number,
        workflow_state=w.workflow_state,
        workflow_display_name=w.workflow_display_name,
        claim_type=w.claim_type,
        is_inpatient=w.is_inpatient,
        proposed_value=_money(w.proposed_value),
        proposed_value_less_copays=_money(w.proposed_value_less_copays),
        total_copay=_money(w.total_copay_value),
        member_name=w.member_name,
        member_number=w.member_number,
        scheme_name=w.scheme_name,
        created=parse_datetime(w.created),
        extra=w.unmodelled(),
    )


# ── helpers ──


def _to_scheme(s: SchemeWire) -> Scheme:
    return Scheme(
        name=s.scheme_name,
        scheme_id=s.scheme_id,
        member_type=s.member_type,
        policy_number=s.policy.number,
        policy_period=DateRange(parse_date(s.policy.start_date), parse_date(s.policy.end_date)),
        coverage=_to_coverage(s.coverage),
    )


def _to_coverage(c: CoverageWire) -> Coverage:
    return Coverage(
        status=CoverageStatus.parse(c.status),
        message=c.message,
        reason=c.reason,
        period=DateRange(parse_date(c.start_date), parse_date(c.end_date)),
    )


def _to_authorized_intervention(i: AuthorizedInterventionWire) -> AuthorizedIntervention:
    return AuthorizedIntervention(
        code=InterventionCode(i.code),
        name=i.name,
        needs_preauth=i.needs_preauth,
        payment_mechanism=PaymentMechanism.parse(i.payment_mechanism),
        sub_benefit_code=i.sub_benefit_code,
    )


def _patient(cr_number: str) -> PatientId | None:
    """Responses may carry non-CR values (DHA stores whatever an integrator sent); those map to None, never raise."""
    try:
        return PatientId(cr_number) if cr_number.strip() else None
    except ValueError:
        return None


def _level_tariffs(w: InterventionWire) -> dict[str, Money]:
    """The KEPH 2-6 ladder, zeroes dropped.

    A zero here is not a price of nothing: it is DHA saying this service is not offered, or not
    priced, at that level. Keeping it would put "KES 0" on a screen beside real figures, so the
    level simply does not appear.
    """
    ladder = {
        "2": w.level2_tariff,
        "3": w.level3_tariff,
        "4": w.level4_tariff,
        "5": w.level5_tariff,
        "6": w.level6_tariff,
    }
    priced = ((level, _money(raw)) for level, raw in ladder.items())
    return {level: money for level, money in priced if money is not None and money.amount > 0}


def _whole_number(raw: str | float | int | None) -> int | None:
    """DHA sends numbers as strings as often as not; `None` where there is no usable figure."""
    if raw is None or raw == "":
        return None
    try:
        return int(Decimal(str(raw)))
    except (InvalidOperation, ValueError):
        return None


def _money(raw: str | float | int | None, currency: str = "KES") -> Money | None:
    if raw is None or raw == "":
        return None
    try:
        return Money(Decimal(str(raw)), currency or "KES")
    except (InvalidOperation, ValueError):
        return None


def _service_type(raw: str) -> ServiceType | None:
    try:
        return ServiceType(raw) if raw else None
    except ValueError:
        return None


def _decimal(raw: str | float | int | None) -> Decimal:
    try:
        return Decimal(str(raw)) if raw not in (None, "") else Decimal(0)
    except InvalidOperation:
        return Decimal(0)


def _icd(raw: str) -> Icd11Code | None:
    try:
        return Icd11Code(raw) if raw.strip() else None
    except ValueError:
        return None


def _intervention(raw: str) -> InterventionCode | None:
    return InterventionCode(raw) if raw.strip() else None


def _optional_decimal(raw: str | float | int | None) -> Decimal | None:
    try:
        return Decimal(str(raw)) if raw not in (None, "") else None
    except InvalidOperation:
        return None


def _optional_int(raw: str | float | int | None) -> int | None:
    try:
        return int(Decimal(str(raw))) if raw not in (None, "") else None
    except (InvalidOperation, ValueError):
        return None


_DEPENDANT_MODELLED_KEYS = frozenset(
    {"id", "first_name", "middle_name", "last_name", "gender", "date_of_birth"}
)


def _to_dependant(relationship: str, row: Mapping[str, Any]) -> Dependant | None:
    """One row of a dependants group.

    Only `id` is documented, so every other field is optional and whatever is not modelled is kept
    in `extra` — that is how the next environment's extra column reaches a caller instead of being
    silently dropped.
    """
    patient_id = _patient(str(row.get("id", "")))
    if patient_id is None:
        return None
    return Dependant(
        patient_id=patient_id,
        relationship=relationship,
        first_name=str(row.get("first_name") or ""),
        middle_name=str(row.get("middle_name") or ""),
        last_name=str(row.get("last_name") or ""),
        gender=str(row.get("gender") or ""),
        date_of_birth=parse_date(str(row["date_of_birth"])) if row.get("date_of_birth") else None,
        extra={k: v for k, v in row.items() if k not in _DEPENDANT_MODELLED_KEYS},
    )


def to_patient_record(w: PatientRecordWire) -> PatientRecord:
    dependant_records: list[Dependant] = []
    for group in w.dependants:
        for row in group.result:
            dependant = _to_dependant(group.relationship, row)
            if dependant is not None:
                dependant_records.append(dependant)
    dependants: list[PatientId] = [d.patient_id for d in dependant_records if d.patient_id is not None]
    return PatientRecord(
        patient_id=_patient(w.id),
        first_name=w.first_name,
        middle_name=w.middle_name,
        last_name=w.last_name,
        gender=w.gender,
        date_of_birth=parse_date(w.date_of_birth),
        identification_type=w.identification_type,
        identification_number=w.identification_number,
        phone=w.phone,
        citizenship=w.citizenship,
        county=w.county,
        sub_county=w.sub_county,
        ward=w.ward,
        other_identifications=tuple(
            OtherIdentification(o.identification_type, o.identification_number)
            for o in w.other_identifications
        ),
        dependant_ids=tuple(dependants),
        dependants=tuple(dependant_records),
        deceased_datetime=parse_datetime(w.deceased_datetime),
        deceased_raw=w.deceased_datetime,
        extra=w.unmodelled(),
    )


def to_patient_contact(w: PatientContactWire) -> PatientContact:
    return PatientContact(
        contact_id=w.id,
        value=w.contact_value,
        contact_type=w.contact_type,
        is_confirmed=w.is_confirmed,
        is_active=w.active,
        is_main=w.is_main_contact,
        next_of_kin_full_name=w.next_of_kin_full_name,
        extra=w.unmodelled(),
    )


# ── Shared Health Record ──


def to_shr_consent(w: ShrConsentWire) -> ShrConsent:
    return ShrConsent(
        consent_id=w.consent_id,
        status=w.consent_status,
        otp_record=w.otp_record,
        visit_type=w.visit_type,
        message=w.message,
        extra=w.unmodelled(),
    )


def to_shr_verification(w: ShrVerificationWire) -> ShrVerification:
    return ShrVerification(
        consent_token=ShrConsentTokenValue(w.consent_token),
        visit_id=w.visit_id,
        message=w.message,
        extra=w.unmodelled(),
    )


def to_shr_consent_state(w: ShrConsentStatusWire) -> ShrConsentState:
    return ShrConsentState(
        consent_id=w.consent_id,
        status=w.consent_status,
        visit_id=w.visit_id,
        message=w.message,
        extra=w.unmodelled(),
    )


def to_shr_open_visits(w: ShrOpenVisitsWire) -> list[str]:
    """The visit ids, from either shape DHA's page describes.

    A bare string is the id. An object is searched for the first key that plausibly carries one, because
    the page names none. Anything unreadable is dropped rather than returned as an empty id: a caller
    would pass it to `refresh` and get a 404 it could not explain.
    """
    ids: list[str] = []
    for entry in w.visits:
        if isinstance(entry, str):
            candidate = entry.strip()
        elif isinstance(entry, Mapping):
            candidate = next(
                (
                    str(entry[key]).strip()
                    for key in ("visit_id", "visitId", "id", "shr_visit_id")
                    if entry.get(key)
                ),
                "",
            )
        else:
            candidate = ""
        if candidate:
            ids.append(candidate)
    return ids


def to_shr_visit_closed(w: ShrVisitClosedWire) -> ShrVisitClosed:
    return ShrVisitClosed(
        visit_id=w.visit_id,
        consent_id=w.consent_id,
        end_date=parse_datetime(w.end_date),
        message=w.message,
    )


def to_shr_bundle_receipt(w: ShrBundleReceiptWire) -> ShrBundleReceipt:
    return ShrBundleReceipt(
        status=w.status,
        message=w.message,
        mediator_id=w.mediator_id,
        extra=w.unmodelled(),
    )


def to_shr_security_label(w: ShrSecurityLabelWire) -> ShrSecurityLabel:
    """One catalogue entry.

    `kind` is derived rather than trusted: DHA's `category` is free text and has been absent, so the system
    URI decides, with the code list as fallback (`label_kind_for`). Nothing is invented for `display` — an
    entry DHA gave no wording for shows its code, which a clinician can at least look up.
    """
    display = w.display or w.name or w.label
    code = w.code or w.label
    return ShrSecurityLabel(
        code=code,
        display=display if display != code else "",
        system=w.system,
        kind=label_kind_for(w.system, code),
        description=w.description,
        extra=w.unmodelled(),
    )


def to_facility_record(w: FacilityRecordWire) -> FacilityRecord:
    """A registry entry, flattened to what a referral desk needs.

    `sha_contracted_services` arrives as a list of strings in some responses and of objects in others, so
    each entry is reduced to its name and the unreadable ones dropped — a blank chip in a service list is
    worse than a shorter list.
    """
    services = tuple(s for s in (_service_name(item) for item in w.sha_contracted_services) if s)
    address = w.address
    beds = w.bed_occupancy
    return FacilityRecord(
        fr_code=w.fr_code,
        name=w.name,
        uuid=w.uuid,
        facility_type=w.facility_type,
        keph_level=str(w.keph_level or ""),
        owner=w.owner,
        # Both statuses arrive as objects. The *reason* a facility is not operating lives inside them, so
        # taking only the status word would drop the one thing a desk can act on.
        operation_status=w.regulatory_operational_status.operational_status
        if w.regulatory_operational_status
        else "",
        sha_operation_status=w.sha_operation_status.operational_status if w.sha_operation_status else "",
        sha_contract_status=w.sha_contract_status,
        sha_contracted_services=services,
        suspension_reason=_suspension_reason(w),
        is_hub=w.is_hub,
        phone=w.facility_phone_number,
        email=w.facility_email or w.facility_administrator_email,
        administrator_name=w.facility_administrator_name,
        address=FacilityAddress(
            county=address.county,
            sub_county=address.sub_county,
            constituency=address.constituency,
            ward=address.ward,
            town=address.town,
            latitude=_coordinate(address.latitude),
            longitude=_coordinate(address.longitude),
        )
        if address
        else FacilityAddress(),
        beds=FacilityBeds(
            normal_beds=beds.normal_beds,
            icu_beds=beds.icu_beds,
            hdu_beds=beds.hdu_beds,
            maternity_beds=beds.maternity_beds,
            dialysis_beds=beds.dialysis_beds,
            cots=beds.number_of_cots,
            isolation_beds=beds.isolation_beds,
            theatres=beds.theatres,
        )
        if beds
        else FacilityBeds(),
        extra=w.unmodelled(),
    )


def _suspension_reason(w: FacilityRecordWire) -> str:
    """Why a facility is not operating, from whichever status object carries it.

    SHA's own view is preferred: a facility its regulator is content with can still be suspended by SHA, and
    that is the one that stops a referral being paid for.
    """
    for status in (w.sha_operation_status, w.regulatory_operational_status):
        if status is None:
            continue
        reason = status.suspension_reason or status.operational_status_reason
        if reason:
            return reason
    return ""


def _coordinate(value: str) -> float | None:
    """A latitude or longitude, which arrives as a string and is usually `""`.

    `None` for anything unreadable rather than `0.0` — a facility at the equator and a facility with no
    coordinates are not the same place, and plotting the second one in the Gulf of Guinea is worse than
    plotting nothing.
    """
    text = value.strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _service_name(item: object) -> str:
    """A contracted service's name, whichever shape DHA used for it."""
    if isinstance(item, str):
        return item.strip()
    if isinstance(item, dict):
        for key in ("name", "serviceName", "service_name", "service", "display", "code"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def to_health_worker(w: HealthWorkerWire) -> HealthWorker:
    """DHA's observed keys first, the flat ones it has never sent as a fallback.

    `is_active` arrives as the integer 1 or 0 where the domain wants a status word, so it is translated
    rather than stringified: `HealthWorker.is_active` matches against ACTIVE/VALID/LICENSED/REGISTERED
    and treats anything unrecognised as not active — `"1"` would have read as struck off.
    """
    status = w.status
    if not status and w.is_active is not None:
        status = (
            "ACTIVE" if str(w.is_active).strip().lower() in {"1", "true", "yes", "active"} else "INACTIVE"
        )

    return HealthWorker(
        registry_id=w.registry_id or w.id,
        registration_number=w.registration_number or w.external_reference_id,
        name=w.name or w.full_name,
        regulator=w.regulator or w.licensing_body,
        status=status,
        specialty=w.specialty,
        extra=w.unmodelled(),
    )


def to_callback_endpoint(w: CallbackEndpointWire) -> CallbackEndpoint:
    """DHA returns the id as `endpoint_id` on create and `id` on some listings; take whichever came."""
    return CallbackEndpoint(
        endpoint_id=w.endpoint_id or w.id,
        name=w.name,
        base_url=w.base_url,
        entity_type=CallbackEntityType(w.entity_type) if w.entity_type else None,
        environment=CallbackEnvironment(w.environment) if w.environment else None,
        auth_type=CallbackAuthType(w.auth_type) if w.auth_type else None,
        is_active=w.is_active,
        facility_fr_code=w.facility_fr_code,
        tenant_code=w.tenant_code,
        timeout_ms=w.timeout_ms,
        headers=dict(w.headers),
        extra=w.unmodelled(),
    )


def to_callback_operation(w: CallbackOperationWire) -> CallbackOperation:
    return CallbackOperation(
        operation_id=w.operation_id or w.id,
        name=w.name,
        action=w.action,
        method=w.method.upper(),
        path=w.path,
        path_url_override=w.path_url_override,
        is_active=w.is_active,
        request_content_type=w.request_content_type,
        timeout_ms=w.timeout_ms,
        headers=dict(w.headers),
        extra=w.unmodelled(),
    )


# ── minors fingerprint consent ──


def to_capture_job(w: CaptureJobWire) -> CaptureJob:
    return CaptureJob(
        job_id=JobId(w.job_id) if w.job_id.strip() else None,
        next_action=w.next_action,
        message=w.message,
        extra=w.unmodelled(),
    )


def to_match_attempt(w: MatchAttemptWire) -> MatchAttempt:
    return MatchAttempt(
        match_id=MatchRequestId(w.match_id) if w.match_id.strip() else None,
        next_action=w.next_action,
        message=w.message,
        extra=w.unmodelled(),
    )


def to_match_result(w: MatchResultWire) -> MatchResult:
    return MatchResult(
        match_id=MatchRequestId(w.match_id) if w.match_id.strip() else None,
        status=MatchStatus.parse(w.status),
        error_code=w.error_code,
        message=w.message,
        extra=w.unmodelled(),
    )


def to_enrollment_status(w: EnrollmentStatusWire, beneficiary: PatientId | None = None) -> EnrollmentStatus:
    """`beneficiary` is passed in because DHA does not always echo the code back, and a status whose subject
    is unknown is one a caller cannot safely attribute to the child in front of them."""
    echoed = w.beneficiary_code.strip()
    return EnrollmentStatus(
        beneficiary=PatientId(echoed) if echoed else beneficiary,
        # Sorted so a screen can render "positions 2, 5" without re-sorting, and so two reads of the same
        # fingers compare equal whatever order DHA listed them in.
        verified=tuple(sorted(w.verified)),
        non_verified=tuple(sorted(w.non_verified)),
        total=w.total,
        state=w.enrollment_status,
        extra=w.unmodelled(),
    )
