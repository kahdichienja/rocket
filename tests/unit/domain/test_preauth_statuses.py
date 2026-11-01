"""Every pre-auth status DHA publishes, and the two fields that were being thrown away.

DHA's *Understanding Preauth Statuses* guide lists eleven states across four phases. This SDK read
`status` as an opaque string, so a caller had to spell the classification itself — and one of those
states is a trap worth naming.

`CLARIFICATION_AFTER_AUTOMATIC_CHECKS` means the payer's automatic checks found something missing
and have left the request open **for the facility**: attach the document, fix the code, resubmit.
It contains none of `PENDING`, `AWAIT`, `REQUEST` or `REVIEW`, so every plausible "is it still
pending?" test reads it as an ordinary wait on SHA. A caller that polls it waits for ever, because
nothing moves until somebody acts at the facility.

`is_approved` is the other half: a line may be billed in exactly one state, and `FINALISED` — the
word DHA's fee-for-service scenarios end on — contains no `APPROV`.
"""

from __future__ import annotations

import pytest

from sha_claim.adapters.wire.mappers import _notes_text, to_intervention_coverage, to_preauthorization
from sha_claim.adapters.wire.schemas.benefits import InterventionWire
from sha_claim.adapters.wire.schemas.preauth import PreauthorizationWire
from sha_claim.domain.enums import PreauthStatus
from sha_claim.domain.money import Money
from sha_claim.domain.preauth import Preauthorization

CODE = "SHA-19-118"


def preauth(status: str, **over: object) -> Preauthorization:
    base: dict[str, object] = dict(
        guid="pg",
        token="pt",
        intervention_code=None,
        status=status,
        doctor_review_status="",
        needs_doctor_approval=False,
        doctor_approved=False,
        doctors_required=1,
        is_request_phase=True,
        is_response_phase=False,
        total_estimated=Money.kes(100),
        interim_approved=None,
        final_approved=None,
    )
    base.update(over)
    return Preauthorization(**base)  # type: ignore[arg-type]


#: (status, approved?, needs clarification?, reached the payer?, doctor request failed?)
#:
#: The "reached the payer" column is the one that caught a bug in this file's first version. Both
#: the preparation phase *and the whole doctor approval loop* sit before submission — DHA defines
#: `CANCELLED` as "stopped **before submission**" and describes `ACTIVE` as the state that is
#: "submitted to the Payer". Only the last five rows have been seen by anyone outside the facility.
PUBLISHED = [
    # Preparation — local, SHA has not seen it
    (PreauthStatus.DRAFT, False, False, False, False),
    (PreauthStatus.PENDING_SUBMISSION, False, False, False, False),
    (PreauthStatus.CANCELLED, False, False, False, False),
    # Doctor approval loop — still local: the payer sees nothing until the doctor has signed
    (PreauthStatus.DOCTOR_REQUEST_SENT, False, False, False, False),
    (PreauthStatus.PENDING_DOCTOR_APPROVAL, False, False, False, False),
    (PreauthStatus.DOCTOR_REQUEST_FAILED, False, False, False, True),
    # Submitted and under review — not an approval
    (PreauthStatus.ACTIVE, False, False, True, False),
    # Waiting on us
    (PreauthStatus.CLARIFICATION_AFTER_AUTOMATIC_CHECKS, False, True, True, False),
    # Final outcomes
    (PreauthStatus.FINALISED, True, False, True, False),
    (PreauthStatus.REJECTED, False, False, True, False),
    (PreauthStatus.REJECTED_AFTER_APPROVAL, False, False, True, False),
]


@pytest.mark.parametrize(("status", "approved", "clarify", "reached", "failed"), PUBLISHED)
def test_every_published_status_is_classified(
    status: PreauthStatus, approved: bool, clarify: bool, reached: bool, failed: bool
) -> None:
    record = preauth(status.value)
    assert record.is_approved is approved
    assert record.needs_clarification is clarify
    assert record.has_reached_payer is reached
    assert record.doctor_request_failed is failed


def test_exactly_one_published_status_may_be_billed() -> None:
    """The rule the whole classification exists to protect, asserted over the published list."""
    billable = [s.value for s, *_ in PUBLISHED if preauth(s.value).is_approved]
    assert billable == ["FINALISED"]


def test_a_revoked_approval_is_not_an_approval() -> None:
    """`REJECTED_AFTER_APPROVAL` carries both `REJECT` and `APPROVAL`.

    It reads correctly only because refusal is tested before approval. Reversing those two makes a
    pre-auth the payer has revoked on audit billable again — silently, and after the service.
    """
    assert preauth("REJECTED_AFTER_APPROVAL").is_approved is False


def test_pending_doctor_approval_is_not_an_approval() -> None:
    """The other `APPROV` that is not one."""
    assert preauth("PENDING_DOCTOR_APPROVAL").is_approved is False


def test_an_unpublished_status_is_never_approved() -> None:
    """Lenient on the way in, conservative on the way out: a state we have never seen must not bill."""
    for status in ("SOMETHING_NEW", "UNDER_PAYER_AUDIT", ""):
        assert preauth(status).is_approved is False


def test_unknown_statuses_survive_as_themselves() -> None:
    unknown = PreauthStatus("A_STATE_NOBODY_PUBLISHED")
    assert unknown.is_known is False
    assert unknown.value == "A_STATE_NOBODY_PUBLISHED"
    assert PreauthStatus.FINALISED.is_known is True


class TestPreauthNotes:
    """SHA's reason for a refusal, and its instruction on a clarification.

    The portal types `preauthNotes` as a bare list with no inner schema, no guide shows an example
    and none has been seen on UAT — so every plausible shape is read, and anything unrecognised
    yields nothing rather than a sentence invented on SHA's behalf.
    """

    def test_reads_a_list_of_strings(self) -> None:
        assert _notes_text(["Missing discharge summary"]) == "Missing discharge summary"

    def test_reads_a_bare_string(self) -> None:
        assert _notes_text("Benefit exhausted") == "Benefit exhausted"

    @pytest.mark.parametrize("key", ["note", "notes", "text", "message", "reason", "comment", "description"])
    def test_reads_objects_under_whichever_key_dha_chose(self, key: str) -> None:
        assert _notes_text([{key: "Attach the lab report"}]) == "Attach the lab report"

    def test_joins_and_deduplicates(self) -> None:
        """SHA repeats a note when a request is clarified twice; three copies read as three problems."""
        raw = [
            {"note": "Attach the lab report"},
            {"note": "Attach the lab report"},
            {"note": "Fix the ICD code"},
        ]
        assert _notes_text(raw) == "Attach the lab report · Fix the ICD code"

    @pytest.mark.parametrize("shape", [None, "", [], {}, [{}], [{"unexpected": "x"}], [None], True])
    def test_says_nothing_rather_than_guessing(self, shape: object) -> None:
        assert _notes_text(shape) == ""

    def test_reaches_the_domain_record(self) -> None:
        wire = PreauthorizationWire(status="REJECTED", preauthNotes=[{"reason": "Diagnosis unsupported"}])
        assert to_preauthorization(wire).preauth_notes == "Diagnosis unsupported"


class TestElectiveFlag:
    """`needsManualPreauthApproval` — parsed, then dropped, until now.

    It is the field both doc copies use to tell DHA's scenarios 2/5 (non-elective, no doctor step)
    from 3/4 (elective, `PENDING_DOCTOR_APPROVAL`). Being a declared field on the wire model it did
    not even survive in `extra`, so no caller could recover it.
    """

    def test_is_carried_through(self) -> None:
        wire = InterventionWire(code=CODE, needsPreauth=True, needsManualPreauthApproval=True)
        coverage = to_intervention_coverage(wire)
        assert coverage.needs_manual_preauth_approval is True
        assert coverage.is_elective_preauth is True

    def test_scenario_5_shape_is_distinguishable_from_the_elective_one(self) -> None:
        """Both need a pre-auth; only one needs a doctor to sign first."""
        scenario_5 = to_intervention_coverage(
            InterventionWire(code=CODE, needsPreauth=True, needsManualPreauthApproval=False)
        )
        elective = to_intervention_coverage(
            InterventionWire(code=CODE, needsPreauth=False, needsManualPreauthApproval=True)
        )
        assert scenario_5.needs_preauth is True
        assert elective.needs_preauth is True
        assert scenario_5.is_elective_preauth is False
        assert elective.is_elective_preauth is True

    def test_the_union_is_unchanged(self) -> None:
        """`needs_preauth` must stay the union — reading "no" when one is wanted bills a refusal."""
        either = to_intervention_coverage(
            InterventionWire(code=CODE, needsPreauth=False, needsManualPreauthApproval=True)
        )
        assert either.needs_preauth is True
        neither = to_intervention_coverage(InterventionWire(code=CODE))
        assert neither.needs_preauth is False
        assert neither.is_elective_preauth is False


class TestPreauthKindSpellings:
    """Two official spellings of the flags that pick the pre-auth form.

    UAT and DHA's process pages say `requiresSurgicalPreauth` / `requiresRadiologyPreauth`; the
    AfyaConnect scenario pages tabulate `isSurgicalPreauth` / `isImagingPreauth`. Reading only one
    fails silently: the unrecognised spelling lands in `extra`, every flag stays false,
    `preauth_kind` answers NORMAL, and a surgeon is handed a form with no anaesthesia type and no
    surgery date on it.
    """

    @pytest.mark.parametrize(
        ("field", "kind"),
        [
            ("requiresSurgicalPreauth", "SURGICAL"),
            ("requiresRenalPreauth", "RENAL"),
            ("requiresOncologyPreauth", "ONCOLOGY"),
            ("requiresOpticalPreauth", "OPTICAL"),
            ("requiresRadiologyPreauth", "IMAGING"),
        ],
    )
    def test_the_spelling_uat_sends(self, field: str, kind: str) -> None:
        assert to_intervention_coverage(InterventionWire(code=CODE, **{field: True})).preauth_kind == kind

    @pytest.mark.parametrize(
        ("field", "kind"),
        [
            ("isSurgicalPreauth", "SURGICAL"),
            ("isRenalPreauth", "RENAL"),
            ("isOncologyPreauth", "ONCOLOGY"),
            ("isOpticalPreauth", "OPTICAL"),
            # Not a typo for the one above: the scenario page renames radiology to imaging as well
            # as changing the prefix.
            ("isImagingPreauth", "IMAGING"),
        ],
    )
    def test_the_spelling_the_scenario_pages_tabulate(self, field: str, kind: str) -> None:
        assert to_intervention_coverage(InterventionWire(code=CODE, **{field: True})).preauth_kind == kind

    def test_a_plain_intervention_is_still_normal(self) -> None:
        assert to_intervention_coverage(InterventionWire(code=CODE)).preauth_kind == "NORMAL"


def test_a_cancelled_preauth_never_reached_the_payer() -> None:
    """DHA: "the provider stopped the request **before submission**."

    Terminal is not the same as seen. The first version of `has_reached_payer` was written as
    "anything that is not a draft", which made a request nobody ever sent look like one the payer
    had considered and the facility had withdrawn.
    """
    assert preauth("CANCELLED").has_reached_payer is False


def test_the_doctor_loop_sits_before_the_payer() -> None:
    """A pre-auth waiting on a signature has not been sent anywhere.

    DHA places the loop before "Submission and Active Phase" and describes `ACTIVE` as the state
    that is "submitted to the Payer". Reading these as submitted would have a desk chasing SHA for
    a decision on a request SHA has never seen.
    """
    for status in ("DOCTOR_REQUEST_SENT", "PENDING_DOCTOR_APPROVAL", "DOCTOR_REQUEST_FAILED"):
        assert preauth(status).has_reached_payer is False, status
    assert preauth("ACTIVE").has_reached_payer is True


def test_an_unrecognised_status_is_assumed_payer_side() -> None:
    """Opposite default to `is_approved`, deliberately.

    This property gates nothing, and an unpublished state is far likelier to be a new payer-side
    one than a new local one. `is_approved` has to stay conservative because it unblocks billing;
    this does not.
    """
    assert preauth("UNDER_PAYER_AUDIT").has_reached_payer is True
    assert preauth("").has_reached_payer is False
