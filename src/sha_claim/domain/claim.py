"""The virtual claim as the server reports it, and the commands that change it.

Read models (`VirtualClaim`, `ClaimLine`, …) carry derived behaviour only — the server owns the
state. Commands (`NewClaimLine`) validate what the server would certainly reject.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sha_claim.domain.attachments import Attachment
from sha_claim.domain.codes import Icd11Code, InterventionCode, SchemeCode
from sha_claim.domain.consent import Otp
from sha_claim.domain.enums import (
    ClaimWorkflowState,
    DischargeReason,
    DispenseStatus,
    NextOfKinIdType,
    PaymentMechanism,
    PrescriptionStatus,
    ServiceType,
)
from sha_claim.domain.identifiers import (
    AttachmentId,
    ClaimGuid,
    ConsentToken,
    InvoiceNumber,
    LineGuid,
    PatientId,
)
from sha_claim.domain.money import Money
from sha_claim.domain.practitioner import PractitionerRef


@dataclass(frozen=True, slots=True)
class ClaimIntervention:
    code: InterventionCode
    name: str
    payment_mechanism: PaymentMechanism | None
    needs_preauth: bool
    preauth_exists: bool
    workflow_state: str
    sub_benefit_code: str = ""
    fund: str = ""
    overall_tariff: Money | None = None
    applicable_document_types: tuple[str, ...] = ()
    required_preauth_document_types: tuple[str, ...] = ()
    bill_from: datetime | None = None
    bill_to: datetime | None = None
    #: Days of stay SHA has accrued against this intervention, and what they have earned.
    accrued_per_diem_days: int = 0
    accrued_per_diem: Money | None = None
    #: The daily rate for this facility's KEPH level. SHA returns 0 where no rate is published for it.
    keph_level_tariff: Money | None = None
    #: Billed as **linked pre-auth chains** (DHA's inpatient workflow, 2026-12-23): one line per chain,
    #: against its latest approved pre-auth, named by `NewClaimLine.preauth_guid` and carrying no dates.
    #: See `sha_claim.domain.preauth_chain`.
    links_approved_preauths: bool = False
    extra: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def is_per_diem(self) -> bool:
        """Paid by the day rather than by the item — SHA's bed rebate (ICU, HDU, NICU, burns)."""
        return self.payment_mechanism == PaymentMechanism.PER_DIEM

    @property
    def per_diem_allowance(self) -> Money | None:
        """
        What SHA will pay for the stay so far, for a bed the patient is in.

        SHA's own accrual is authoritative when it has published one. Where it has not — every UAT
        facility today, because the rate is per KEPH level and none is set — the days and the rate are
        still enough to work it out, and a caller that can price the stay should not be left with
        nothing. Returns None when neither is available: silence, rather than a zero that reads as
        "SHA pays nothing" and would push a covered stay onto the patient.
        """
        if self.accrued_per_diem is not None and self.accrued_per_diem.amount > 0:
            return self.accrued_per_diem
        if (
            self.keph_level_tariff is not None
            and self.keph_level_tariff.amount > 0
            and self.accrued_per_diem_days > 0
        ):
            return Money(
                self.keph_level_tariff.amount * self.accrued_per_diem_days, self.keph_level_tariff.currency
            )
        return None

    @property
    def is_active(self) -> bool:
        """ACTIVE on the visit (retired ones can only be restored)."""
        return self.workflow_state.strip().upper() == "ACTIVE"

    @property
    def preauth_outstanding(self) -> bool:
        return self.needs_preauth and not self.preauth_exists


@dataclass(frozen=True, slots=True)
class ClaimDiagnosis:
    code: Icd11Code | None
    name: str
    intervention_code: InterventionCode | None
    record_id: int | None = None
    is_flagged: bool = False
    recorded_on: datetime | None = None
    extra: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class ClaimLine:
    guid: LineGuid | None
    intervention_code: InterventionCode | None
    item_code: str
    item_name: str
    quantity: Decimal
    unit_price: Money | None
    total_amount: Money | None
    net_amount: Money | None
    copay: Money | None = None
    scheme_code: str = ""
    charge_date: date | None = None
    #: The period this line was billed over, as DHA holds it. Set by DHA from the intervention's
    #: billing period, never by us — `add_line` takes a `charge_date` and no period at all.
    bill_from: datetime | None = None
    bill_to: datetime | None = None
    is_active: bool = True
    doctor_name: str = ""
    #: What SHA settles on this line, and what it leaves to the patient. SHA computes both; we never send them.
    rebate_amount: Money | None = None
    sponsor_net: Money | None = None
    patient_net: Money | None = None
    #: SHA flagged this line as taking the member past a UHC limit.
    benefit_exceeded: bool = False
    extra: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class ClaimAttachment:
    attachment_id: AttachmentId | None
    title: str
    attachment_type: str
    intervention_code: InterventionCode | None
    description: str = ""
    extra: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class Invoice:
    """An invoice inside a virtual claim (lines are grouped by invoice on the server side)."""

    invoice_id: str
    invoice_number: InvoiceNumber | None
    invoice_type: str
    workflow_state: str
    dispatch_status: str
    total_amount: Money | None
    net_amount: Money | None
    copay: Money | None = None
    discount: Money | None = None
    lines: tuple[ClaimLine, ...] = ()
    invoice_date: date | None = None
    extra: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class Blocker:
    """Something in the server's own snapshot that will stop `submit` from succeeding."""

    code: str
    message: str
    intervention: InterventionCode | None = None

    def __str__(self) -> str:
        scope = f" [{self.intervention.value}]" if self.intervention else ""
        return f"{self.code}{scope}: {self.message}"


@dataclass(frozen=True, slots=True)
class VirtualClaim:
    consent_token: ConsentToken
    guid: ClaimGuid | None
    claim_id: int | None
    workflow_state: ClaimWorkflowState
    claim_auth_status: str
    service_type: ServiceType | None
    patient_name: str
    member_number: str
    payer_name: str
    scheme_name: str
    currency: str
    total_amount: Money | None
    net_amount: Money | None
    total_copay: Money | None = None
    total_discount: Money | None = None
    invoice_number: InvoiceNumber | None = None
    visit_number: str = ""
    visit_start: datetime | None = None
    visit_end: datetime | None = None
    interventions: tuple[ClaimIntervention, ...] = ()
    diagnoses: tuple[ClaimDiagnosis, ...] = ()
    attachments: tuple[ClaimAttachment, ...] = ()
    invoices: tuple[Invoice, ...] = ()
    is_negative: bool = False
    is_zero: bool = False
    extra: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def is_submitted(self) -> bool:
        return self.workflow_state == ClaimWorkflowState.SUBMITTED

    @property
    def preauth_outstanding(self) -> tuple[ClaimIntervention, ...]:
        return tuple(i for i in self.interventions if i.preauth_outstanding)

    def diagnoses_for(self, intervention: InterventionCode) -> tuple[ClaimDiagnosis, ...]:
        return tuple(d for d in self.diagnoses if d.intervention_code == intervention)

    @property
    def lines(self) -> tuple[ClaimLine, ...]:
        return tuple(line for invoice in self.invoices for line in invoice.lines)

    @property
    def active_interventions(self) -> tuple[ClaimIntervention, ...]:
        return tuple(i for i in self.interventions if not _is_retired(i.workflow_state))

    @property
    def active_per_diem(self) -> ClaimIntervention | None:
        """The one intervention SHA is paying by the day, if the visit is on a per-diem bed.

        DHA allows a single active per-diem intervention per claim, so a ward change is
        `switch_intervention`, never a second `add_intervention`. More than one here means the server let
        through something its own documentation forbids; `submission_blockers` reports that rather than
        this picking a winner.
        """
        per_diem = [i for i in self.active_interventions if i.is_per_diem]
        return per_diem[0] if per_diem else None

    def lines_for(self, intervention: InterventionCode) -> tuple[ClaimLine, ...]:
        """Active billed lines against one intervention."""
        return tuple(line for line in self.lines if line.is_active and line.intervention_code == intervention)

    def line_blockers(
        self, intervention: InterventionCode, unit_price: Money | None = None
    ) -> tuple[Blocker, ...]:
        """Reasons DHA will refuse a line on this claim, read off *this* snapshot.

        One rule, because it is the only one that refuses in a way the caller cannot read back from the
        error: on a per-diem intervention, `unit_price` above the facility's Hospital Level Tariff makes
        DHA "roll back the entire request", so the combined call's diagnoses and attachments are lost
        with it and the message says none of that.

        DHA also writes the per-diem line itself, from the days it has accrued, and takes **one** line
        per per-diem intervention: a second is refused with
        `intervention_code: Only one line per diem is allowed` (production, 2026-11-15). This does not
        pre-empt that, because the refusal says exactly what is wrong and costs one call, which is the
        bar everything here is held to — and because treating it as a local blocker once left a real
        inpatient bill unable to send anything at all, every charge having defaulted to the visit's one
        active intervention. A caller billing a per-diem stay should send one line and settle the rest
        from `per_diem_allowance`; what the daily rate does not stretch to is a settlement question, not
        a refusal to pre-empt here.

        Pure, and conservative in the same way as `submission_blockers`: an empty tuple means no known
        blocker, not a guarantee. Where SHA has published no rate for the facility's KEPH level — every
        UAT facility today — there is no ceiling to check and none is invented.
        """
        target = next((i for i in self.active_interventions if i.code == intervention), None)
        if target is None or not target.is_per_diem:
            return ()
        blockers: list[Blocker] = []
        tariff = target.keph_level_tariff
        if (
            unit_price is not None
            and tariff is not None
            and tariff.amount > 0
            and unit_price.amount > tariff.amount
        ):
            blockers.append(
                Blocker(
                    "LINE_ABOVE_KEPH_TARIFF",
                    f"unit price {unit_price.amount} exceeds the {tariff.amount} per-diem tariff for this "
                    "facility's KEPH level; DHA rolls the whole request back",
                    intervention,
                )
            )
        return tuple(blockers)

    def submission_blockers(self) -> tuple[Blocker, ...]:
        """Reasons the server will refuse `submit`, read off *this* snapshot. Empty tuple = nothing obvious.

        Pure and stateless: it only interprets what the server returned (call `preview()` first). It is
        deliberately conservative — it never invents rules the server did not express — so an empty result
        means "no known blocker", not "guaranteed to succeed". The server's `submit` stays the final arbiter.
        """
        blockers: list[Blocker] = []
        if not self.lines and self.is_zero:
            blockers.append(Blocker("NO_BILLING_LINES", "the claim has no billed lines"))
        elif self.is_zero or (self.total_amount is not None and self.total_amount.amount == 0):
            blockers.append(Blocker("ZERO_TOTAL", "the claim total is zero"))
        if self.is_negative:
            blockers.append(Blocker("NEGATIVE_TOTAL", "the claim total is negative"))
        for intervention in self.active_interventions:
            if intervention.preauth_outstanding:
                blockers.append(
                    Blocker(
                        "PREAUTH_OUTSTANDING",
                        "intervention needs a pre-authorisation that does not exist yet",
                        intervention.code,
                    )
                )
            if self.diagnoses and not self.diagnoses_for(intervention.code):
                blockers.append(
                    Blocker("NO_DIAGNOSIS", "intervention has no diagnosis linked", intervention.code)
                )
            missing = self._missing_required_documents(intervention)
            if missing:
                blockers.append(
                    Blocker(
                        "MISSING_DOCUMENTS",
                        f"required documents not attached: {', '.join(sorted(missing))}",
                        intervention.code,
                    )
                )
        if self.interventions and not self.active_interventions:
            blockers.append(Blocker("NO_ACTIVE_INTERVENTIONS", "every intervention on the claim is retired"))
        per_diem = [i for i in self.active_interventions if i.is_per_diem]
        if len(per_diem) > 1:
            blockers.append(
                Blocker(
                    "MULTIPLE_ACTIVE_PER_DIEM",
                    "a claim may carry one active per-diem intervention; these are "
                    f"{', '.join(sorted(i.code.value for i in per_diem))} — switch rather than add",
                )
            )
        return tuple(blockers)

    def _missing_required_documents(self, intervention: ClaimIntervention) -> set[str]:
        if not (intervention.needs_preauth and intervention.required_preauth_document_types):
            return set()
        attached = {
            a.attachment_type for a in self.attachments if a.intervention_code in (None, intervention.code)
        }
        return set(intervention.required_preauth_document_types) - attached


@dataclass(frozen=True, slots=True)
class LineAttachment:
    """A document sent with a line ("Add Combined Billing Details"): the file plus its title."""

    document_title: str
    attachment: Attachment

    def __post_init__(self) -> None:
        if not self.document_title.strip():
            raise ValueError("document_title cannot be empty")
        object.__setattr__(self, "document_title", self.document_title.strip())


@dataclass(frozen=True, slots=True)
class NewClaimLine:
    """Command for `POST /claims/lines`.

    The minimal form is intervention + price + quantity. The DHA billing pages ("Add New Line" and "Add
    Combined Billing Details") also take a label and your own reference for the line (`service_name`,
    `service_identifier`), the attending practitioner (one doctor per claim), and the line's diagnoses and
    attachments in the same multipart call.
    """

    intervention_code: InterventionCode
    unit_price: Money
    quantity: Decimal | int
    scheme_code: SchemeCode | None = None
    charge_date: date | None = None
    diagnoses: tuple[Icd11Code, ...] = ()
    service_name: str = ""
    service_identifier: str = ""
    practitioner: PractitionerRef | None = None
    attachments: tuple[LineAttachment, ...] = ()
    prescription_status: PrescriptionStatus | None = None
    """Whether this visit had a prescription written. **Required on PHC claims** from 2026-12-04.

    Sits on the line because that is the field DHA added it to, but the question it answers is about the
    *visit* — "the patient visits (claims) for which a prescription was issued". UAT accepts the pair
    repeated on every line of a claim, which is how to send it.
    """
    dispense_status: DispenseStatus | None = None
    """Whether the medicines were handed over. **Required on PHC claims** from 2026-12-04.

    Pairs with `prescription_status` under rules the server enforces and `DispenseStatus` documents —
    including one, `prescription_status=NOT ISSUED`, that DHA's own decoder currently makes unsendable.
    """
    preauth_guid: str | None = None
    """The approved pre-auth this line is billed against — required for an intervention SHA flags
    `links_approved_preauths`, where a chain is billed once against its latest `FINALISED` pre-auth
    (`latest_billable_preauth`). Such a line takes its dates from the pre-auth, so `charge_date` must
    be left unset. DHA answers an unknown guid with "Linked preauth <guid> was not found."
    """

    def __post_init__(self) -> None:
        if Decimal(self.quantity) <= 0:
            raise ValueError("quantity must be positive")
        # Both or neither: DHA refuses one without the other, in those words, and the refusal costs a
        # round trip and rolls back the diagnoses and attachments sent with it.
        if (self.prescription_status is None) != (self.dispense_status is None):
            raise ValueError(
                "prescription_status and dispense_status go together: DHA refuses one without the other"
            )
        if (
            self.prescription_status is PrescriptionStatus.NOT_ISSUED
            and self.dispense_status is not DispenseStatus.NOT_APPLICABLE
        ):
            raise ValueError("dispense_status must be NOT APPLICABLE when prescription_status is NOT ISSUED")
        # DHA refuses a zero price at the decode step — "unit price must be greater than 0" — and the
        # 400 names neither the line nor the claim, so an unpriced service is caught here instead.
        if self.unit_price.amount <= 0:
            raise ValueError("unit_price must be greater than 0")
        if self.preauth_guid is not None:
            if not self.preauth_guid.strip():
                raise ValueError("preauth_guid cannot be blank; leave it unset for an unlinked line")
            # DHA's linked-preauth guide: "do not send line dates for a linked intervention" — the line
            # takes the chain's period from the pre-auth it names.
            if self.charge_date is not None:
                raise ValueError(
                    "a line billed against a linked pre-auth takes its dates from it; drop charge_date"
                )
            object.__setattr__(self, "preauth_guid", self.preauth_guid.strip())
        object.__setattr__(self, "service_name", self.service_name.strip())
        object.__setattr__(self, "service_identifier", self.service_identifier.strip())

    @property
    def total(self) -> Money:
        return self.unit_price * Decimal(self.quantity)


def dispensing_blockers(
    prescription: PrescriptionStatus | None, dispense: DispenseStatus | None
) -> tuple[Blocker, ...]:
    """Reasons DHA will refuse this pair of dispensing statuses, as of UAT 2026-12-03.

    Separate from `NewClaimLine.__post_init__`, which raises on the two rules that are plainly the
    contract, because this one reports a **server defect** and a defect gets fixed. Raising on it would
    leave every caller refused by a stale SDK the day DHA repairs its decoder; reporting it lets a desk
    read what is wrong, and lets a caller send it anyway and see for itself.

    The defect: `prescription_status=NOT ISSUED` requires `dispense_status=NOT APPLICABLE` — the
    business layer says so in those words — and the decoder refuses `NOT APPLICABLE` at every spelling
    tried. So a visit that issued no prescription cannot currently be reported at all, which is half of
    what "PHC Dispensing" asked facilities to report.
    """
    if prescription is None and dispense is None:
        return ()
    if prescription is None or dispense is None:
        return (
            Blocker(
                "dispensing_status",
                "prescription_status and dispense_status must be sent together",
            ),
        )
    if prescription is PrescriptionStatus.NOT_ISSUED:
        return (
            Blocker(
                "dispensing_status",
                "DHA cannot currently accept prescription_status=NOT ISSUED: its rule requires "
                "dispense_status=NOT APPLICABLE and its decoder rejects that value (UAT 2026-12-03)",
            ),
        )
    return ()


def sendable_dispensing(
    prescription: PrescriptionStatus | None, dispense: DispenseStatus | None
) -> tuple[PrescriptionStatus | None, DispenseStatus | None, tuple[Blocker, ...]]:
    """The dispensing statuses DHA can actually take today, and what had to be dropped to get there.

    The honest answer and the sendable answer are not the same thing while DHA's decoder refuses
    `NOT APPLICABLE`. A PHC visit that issued no prescription has, right now, two options: send
    nothing and have the line accepted, or send the truth and have the line refused. This returns the
    first, along with the `Blocker` that says what was lost — so a caller degrades **loudly** rather
    than quietly filing a line as though the question had never been asked.

        prescription, dispense, dropped = sendable_dispensing(p, d)
        line = NewClaimLine(code, price, qty, prescription_status=prescription, dispense_status=dispense)
        for blocker in dropped:
            log.warning("dispensing status not filed: %s", blocker.message)

    Deliberately a separate call rather than something `add_line` does for you. Dropping a facility's
    answer is a reporting decision, and a library that made it silently would leave a desk believing
    it had reported a stock-out it had not. When DHA repairs the decoder this returns the pair
    unchanged and the blockers go empty, with no change at the call site.
    """
    blockers = dispensing_blockers(prescription, dispense)
    return (None, None, blockers) if blockers else (prescription, dispense, ())


@dataclass(frozen=True, slots=True)
class LineEdit:
    """Command for `PATCH /claims/lines/edit` (after payer review)."""

    line: LineGuid
    quantity: int | None = None
    unit_price: Money | None = None
    scheme_code: SchemeCode | None = None

    def __post_init__(self) -> None:
        if self.quantity is None and self.unit_price is None and self.scheme_code is None:
            raise ValueError("an edit must change at least one of quantity, unit_price, scheme_code")
        if self.quantity is not None and self.quantity <= 0:
            raise ValueError("quantity must be positive")
        # The edit endpoint validates the price the same way the line endpoint does.
        if self.unit_price is not None and self.unit_price.amount <= 0:
            raise ValueError("unit_price must be greater than 0")


@dataclass(frozen=True, slots=True)
class PayerClaimRecord:
    """A row from `GET /claims/preview/payer` — the claim as the payer's system sees it (camelCase on the wire)."""

    guid: str
    provider_claim_no: str
    tracking_number: str
    workflow_state: str
    workflow_display_name: str
    claim_type: str
    is_inpatient: bool
    proposed_value: Money | None
    proposed_value_less_copays: Money | None
    total_copay: Money | None
    member_name: str = ""
    member_number: str = ""
    scheme_name: str = ""
    created: datetime | None = None
    extra: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def status(self) -> str:
        return self.workflow_display_name or self.workflow_state


@dataclass(frozen=True, slots=True)
class Discharge:
    """Command for `POST /claims/discharge`. The OTP comes from `send_discharge_otp`.

    This is how an INPATIENT claim is submitted — `POST /claims/submit` refuses that service type
    outright. Wants an RFC 3339 datetime (`2026-09-20T18:50:00+03:00`), not a bare date.

    Consent comes one of two ways, and SHA decides which. Normally the beneficiary reads out the
    discharge OTP. But SHA restricts some members to **biometric discharge** at a given facility, and
    refuses the OTP for them outright — *"This beneficiary (…) is restricted to biometric discharge at
    (…)"*. For those, authorize with eKYC exactly as a visit does and send the authorization's guid
    **instead of** `otp`.

    The field is `discharge_auth_guid`, and the name is not interchangeable with the `auth_guid` that
    `/claims/visit` takes. DHA's biometrics *guide* says "replace it with `auth_guid`"; the API
    reference's field table for this endpoint says `discharge_auth_guid`, and the server agrees —
    sending `auth_guid` here is read as no proof at all and answered "Please provide a beneficiary
    discharge authorization method: OTP or biometrics". Opening a visit and ending one are different
    calls with different names for the same kind of value.
    """

    discharged_at: datetime
    reason: DischargeReason
    invoice_number: InvoiceNumber
    otp: Otp | None = None
    #: The eKYC authorization's guid, for a member SHA will only discharge biometrically.
    discharge_auth_guid: str = ""
    #: This claim has already been discharged once and is being sent again after `resubmit_lines`.
    #:
    #: DHA does not ask for consent a second time — *"the first-time-only fields (invoice number,
    #: discharge reason, and consent) are not required again"* — and there is none to give: a claim
    #: comes back from SHA days or weeks after the visit, long after any OTP has expired. Requiring it
    #: anyway refused every inpatient resubmission before it left the building, with a message about a
    #: field nobody could fill (dev HIE, 2026-11-15).
    resubmission: bool = False

    def __post_init__(self) -> None:
        if self.discharged_at.tzinfo is None:
            raise ValueError("discharged_at must be timezone-aware")
        # Both is a request that contradicts itself, and letting one silently win would decide a
        # consent question by field order. That holds however the claim got here.
        if self.otp and self.discharge_auth_guid.strip():
            raise ValueError("discharge takes either otp or discharge_auth_guid, not both")
        # Neither is a request DHA will take — on a first discharge. On a resubmission it is the only
        # request there is.
        if not self.resubmission and not (self.otp or self.discharge_auth_guid.strip()):
            raise ValueError("discharge needs either otp or discharge_auth_guid, not both and not neither")


@dataclass(frozen=True, slots=True)
class Submission:
    """Command for `POST /claims/submit`.

    Observed on UAT (undocumented): submit also needs a discharge OTP (`send_discharge_otp`) and a
    `discharge_reason`, for every service type — CAPITATION and OUTPATIENT included — and a doctor
    attached via `add_doctor`. `POST /claims/discharge` itself is INPATIENT-only.
    """

    invoice_number: InvoiceNumber | None = None
    discharge_reason: DischargeReason | None = None
    otp: Otp | None = None
    #: eKYC authorization guid, sent in place of `otp` for a member SHA restricts to biometric
    #: discharge. Named as DHA's field table names it — **not** the `auth_guid` of `/claims/visit`.
    discharge_auth_guid: str = ""
    reason_for_unknown_patient: str | None = None

    def __post_init__(self) -> None:
        if self.otp is not None and self.discharge_auth_guid.strip():
            raise ValueError("submit takes either otp or discharge_auth_guid, not both")


@dataclass(frozen=True, slots=True)
class NextOfKin:
    """Command for `POST /patients/next-of-kin/contacts` — who consents when the beneficiary cannot."""

    full_name: str
    id_number: str
    id_type: NextOfKinIdType
    contact_value: str  # phone number the discharge OTP goes to

    def __post_init__(self) -> None:
        for name in ("full_name", "id_number", "contact_value"):
            value = getattr(self, name).strip()
            if not value:
                raise ValueError(f"{name} cannot be empty")
            object.__setattr__(self, name, value)


@dataclass(frozen=True, slots=True)
class NextOfKinContact:
    guid: str
    full_name: str
    id_number: str
    contact_value: str
    contact_type: str
    is_verified: bool
    is_confirmed: bool
    is_main_contact: bool
    owner_type: str = ""
    extra: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class LineResubmission:
    """What the server said when a claim was reopened for resubmission.

    All four fields can come back empty. Observed on the dev HIE, 2026-11-15:
    `POST /claims/lines/resubmit` answered **200 with none of them set**, which leaves a caller unable
    to tell a reopen that happened from one that did not — the call looks like it worked and the claim
    does not move. `extra` is what makes that diagnosable: it carries whatever the server sent that
    these fields do not model, so the answer can be read rather than guessed at.
    """

    line: LineGuid | None
    status: str
    message: str
    resubmitted_at: datetime | None = None
    extra: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def acknowledged(self) -> bool:
        """Whether the server said anything at all about what it did.

        False does not prove the reopen failed — it proves nothing is known about it. Read the payer
        preview to find out: a reopened claim moves to `DRAFT_PROVIDER_RESUBMITTED`.
        """
        return bool(self.status.strip() or self.message.strip() or self.line or self.resubmitted_at)


def _is_retired(workflow_state: str) -> bool:
    return workflow_state.strip().upper() in {"RETIRED", "CANCELLED", "CANCELED", "INACTIVE", "DELETED"}


@dataclass(frozen=True, slots=True)
class CoverageSelection:
    """`POST /authorizations/covers` — which member's policy pays for this visit (POMSF schemes only).

    `principal` is the member whose cover pays: the principal, who is not necessarily the patient.
    `policy_number` must be the one DHA returned in eligibility (`schemes[].policy_number`), never composed.
    """

    principal: PatientId
    policy_number: str

    def __post_init__(self) -> None:
        if not self.policy_number.strip():
            raise ValueError("policy_number cannot be empty")
        object.__setattr__(self, "policy_number", self.policy_number.strip())
