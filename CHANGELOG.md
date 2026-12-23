# Changelog

All notable changes to this project are documented here. Format: [Keep a Changelog](https://keepachangelog.com), versioning: [SemVer](https://semver.org).

## [0.1.65] — 2026-12-23

### Changed
- **Package author is Agoo Clinton.** The `authors` field said "NaCare", which PyPI showed as the
  package's credit. No code changes.

## [0.1.64] — 2026-12-23

### Added
- **DHA's linked inpatient pre-auths.** From 2026-12-23 an intervention SHA flags
  `links_approved_preauths` (POMSF's `PMF-07-001` first) is approved as a chain: an admission pre-auth,
  then one extension at a time, each carrying the running total. It is billed **once per chain**, against
  the latest approved pre-auth, and DHA refuses the discharge until it is:

      failed to discharge patient: Kindly bill Management of medical cases (Public Officers Medical
      Service Fund) (PMF-07-001) against its latest approved preauth 435dafd4-… before discharging.

  The SDK could not express any of it. Now:
  - `ClaimIntervention.links_approved_preauths` and `Preauthorization.approval_sequence` are read.
  - `NewClaimLine.preauth_guid` / `session.add_line(..., preauth_guid=)` names the approval a line bills;
    with it, `charge_date` is refused, since the line takes its period from the pre-auth.
  - `session.preauths(intervention)` reads one chain in DHA's order (`ordering=approval_sequence`).
  - `latest_billable_preauth` and `billable_preauths` pick the live approval of each chain.
  - `session.cancel_preauth(code, preauth_guid=)`: without a guid DHA cancels the *first* cancellable one.
  - `session.early_discharge_quote(...)` → `EarlyDischargeQuote`: DHA's reprice for a stay that ended
    before its authorised end (`POST /claims/early-discharge/calculate`; the guide also prints a singular
    `/claim/` path, still to be confirmed on UAT).
  - `unbilled_chain_in(message)` reads the discharge refusal back into the intervention and guid to bill.
  - `DocumentType.PROFORMA_INVOICE`, which DHA requires (with `CASE_SUMMARY`) on every extension.
  - The guide is copied into `docs/api/eclaims--linked-preauths.md` and pinned by
    `test_linked_preauths.py`.

### Fixed
- **`FINALISED_UTILISED` read as approved.** `Preauthorization.is_approved` matched `FINALIS`, so a
  pre-auth a later extension had replaced looked billable — billing a chain twice, or against a spent
  approval. Added `PreauthStatus.FINALISED_UTILISED` and `Preauthorization.is_utilised`; `is_approved`
  is False for it.

## [0.1.63] — 2026-12-22

### Added
- **The two regulators DHA accepts that this SDK did not.** `RegulationBody` held four of DHA's six,
  so a physiotherapist or a health records officer could not be named as the practitioner at all —
  the desk picked the nearest wrong regulator and DHA rejected the claim:

      failed to add doctor to claim ... with regulator NCK ... record not found locally.
      Accepted regulator values: nck, pck, coc, hrimb, kmpdc, ppb.

  Seen on claim 4EPCEE3JWC, 2026-12-22. Added `PCK` (Physiotherapy Council of Kenya) and `HRIMB`
  (Health Records and Information Managers Board), which makes the enum DHA's list exactly. A
  regulator DHA accepts and this SDK does not is a claim nobody can file, so the enum follows DHA
  rather than deciding for itself who may treat a patient.

## [0.1.62] — 2026-12-11

### Added
- **A claim line now carries the period it was billed over.** DHA sends `bill_from` and `bill_to` on
  every line of a claim and `to_claim_line` dropped both — which made a whole class of refusal
  unanswerable, because the dates DHA argues about were the one part of the line that never reached a
  caller:

      Validation failed: The service dates for this per diem intervention overlap. Please ensure each
      service period starts after the previous one ends. Affected codes: [SHA-03-001:From 2026-12-07
      to 2026-12-11]

  Seen on HMP-TEST/00556/2026, 2026-12-11. Read-only: `add_line` has no period field, and DHA fills
  both from the intervention's own billing period.

### Fixed
- **DHA's unset timestamp is no longer carried through as a date.** `0001-01-01T00:00:00Z` is how DHA
  writes "none" — a line with no billing period has it, and so does an intervention that has not
  started accruing — and it parses perfectly well, which is the trap. `parse_datetime` now returns
  `None` for it, so a caller is told the period is unknown rather than shown the year 1 and left to
  compute a two-thousand-year stay from it.

## [0.1.61] — 2026-12-11

### Fixed
- **`edit_line` never sent the consent token, so DHA refused every call.** `PATCH
  /claims/lines/edit` was built with `line_id`, `quantity` and `unit_price` and nothing else, while
  every other write on a claim carries `consent_token` — `add_line` and `add_attachment` both send
  it. DHA answers the call without it:

      invalid request: consent token is missing

  Seen on UAT on 2026-12-11, bringing a per-diem line down from four days to one.

  That edit is the only way such a line can be corrected. A second line under the same per-diem
  intervention is refused by name — *"failed to add claim line item: intervention_code: Only one
  line per diem is allowed"* (trace `e4b1997349a01160db3a9c1f428fb047`) — and deleting the line does
  not remove the charge: DHA re-prices whichever line is left under that intervention to
  `accruedPerDiemDays × rate`, so a four-day accrual simply moves onto the next line.

  `edit_line` now takes the token, as `ClaimSession` already holds it; callers of the gateway and
  the port pass it through. Note DHA's own precondition is unchanged and is not something this fixes:
  the edit is documented as *allowed only on RESUBMISSION, and amounts may only adjust downward*.

## [0.1.60] — 2026-12-08

### Added
- **The other six tariff fields DHA publishes on every intervention.** `InterventionCoverage`
  carried `overall_tariff` alone, and for inpatient care that field is `"0"` — DHA prices a bed per
  KEPH level, not per service, so the money was in fields nothing parsed. A screen asking what a
  service costs was told nothing and fell back to printing the payment mechanism.

  Now mapped: `keph_level_tariff`, `fallback_tariff`, `level_tariffs` (the level 2-6 ladder, keyed by
  level), `tariff_per_additional_kilometer` and `global_period`.

  **Read off UAT on 2026-12-08, against POMSF critical care:**

  * **`kephLevelTarriff` is misspelt on the wire**, with the extra `r`. Both spellings are accepted
    as aliases, so a fix at DHA's end stays silent here.
  * **All three scalar tariffs can be zero while the service is still priced.** Every POMSF critical
    care code (`PMF-03-001` ICU through `PMF-03-005` burns) returns `overallTariff`,
    `kephLevelTarriff` and `fallBackOverallTariff` all `"0"`, with `level4Tariff` 3,360,
    `level5Tariff` 3,920 and `level6Tariff` 4,480. Reading any single field — or all three — finds no
    price. The ladder is the only place it exists.
  * **A zero rung is dropped rather than recorded.** It is DHA saying the service is not offered at
    that level, not a price of nothing, and keeping it would let a caller quote free care.
  * **`globalPeriod` is carried but deliberately unused.** It arrives on every intervention and has
    read `0` in every capture so far, and DHA documents no unit — whether `24` means hours or `1`
    means days is unresolved. Mapped so a caller can see it; not interpreted, because interpreting
    it would mean guessing which.

## [0.1.59] — 2026-12-03

### Added
- **`prescription_status` and `dispense_status` on a claim line — DHA's "PHC Dispensing", live
  2026-12-04.** Facilities must now report, per visit, whether a prescription was written and whether
  the medicines were handed over. `NewClaimLine.prescription_status` / `.dispense_status` and the
  matching `ClaimSession.add_line` keywords carry them, as the new `PrescriptionStatus` and
  `DispenseStatus` enums.

  **Almost everything the changelog says about these fields is wrong, and UAT was asked rather than
  believed** (2026-12-03, one day before go-live, against a UHC member on `SHA-12-001`):

  * **The values take a space, not an underscore.** DHA documents `NOT_ISSUED`. The server answers
    *invalid dispense_status "NOT_ISSUED": must be ISSUED, NOT ISSUED or PARTIALLY ISSUED*. Case
    matters too — `not issued` is refused identically. Shipping the documented spelling would have
    failed every PHC line in the country on the first day.
  * **The two fields have different vocabularies**, which is why they are two enums.
    `prescription_status` takes `ISSUED` or `NOT ISSUED`. `dispense_status` also takes
    **`PARTIALLY ISSUED`**, which appears in no DHA document whatsoever and is the only way a facility
    that dispensed part of a prescription can say so.
  * **They are all-or-nothing.** *"dispense_status is required when prescription_status is sent"*, and
    the same sentence the other way round. `NewClaimLine` refuses one without the other rather than
    spending a round trip — and a combined call's diagnoses and attachments roll back with the refusal.
  * **The pair may be repeated on every line of a claim.** Four lines each carrying it were accepted,
    which settles how to send a per-visit answer through a per-line field.
  * **Nothing is echoed back.** `preview()` returns the lines without either status, so there is
    nothing for `ClaimLine` to parse and no way to read back what was filed.

### Known defect in DHA's API
- **A visit that issued no prescription cannot be reported at all.** `prescription_status=NOT ISSUED`
  is answered with *"dispense_status must be NOT APPLICABLE when no prescription was issued"* — and the
  decoder then refuses `NOT APPLICABLE`, at every spelling tried (`NOT APPLICABLE`, `NOT_APPLICABLE`,
  `Not Applicable`, `NA`, `N/A`). The business layer demands a value the decoder rejects, so half of
  what DHA asked facilities to start reporting on 04/12 is unsendable.

  `DispenseStatus.NOT_APPLICABLE` is modelled anyway, because the server names it as mandatory and will
  presumably accept it once repaired. `dispensing_blockers()` reports the deadlock **without raising**,
  so the day DHA fixes its decoder no caller is held back by a stale SDK; `NewClaimLine` still enforces
  the stated rule, so nobody sends a combination DHA has said in writing it will not take.

- **`sendable_dispensing()`** — the honest answer and the sendable answer, kept apart. While the
  decoder refuses `NOT APPLICABLE`, a PHC visit that issued no prescription can send nothing and have
  the line accepted, or send the truth and have the line refused. This returns the first *together
  with the `Blocker` saying what was dropped*, so a caller degrades loudly:

      prescription, dispense, dropped = sendable_dispensing(p, d)
      for blocker in dropped:
          log.warning("dispensing status not filed: %s", blocker.message)

  Deliberately not something `add_line` does by itself. Dropping a facility's answer is a reporting
  decision, and a library that made it silently would leave a desk believing it had reported a
  stock-out it had not. When DHA repairs the decoder this returns the pair unchanged and the blockers
  go empty, with no change at the call site.

### Fixed
- **`consent.get()` takes either identifier, not both.** It required `token` *and* `guid`, and sent
  whichever it lacked as an empty parameter — which the server reads as absent and refuses. So a
  caller holding only the token (what `authorize` returns, and what `reject` takes) could not read
  the record back at all. UAT answers `token` alone and `guid` alone; empties are now dropped.

### Changed
- **`consent.list()` no longer has a server to call.** `GET /claims/authorizations?beneficiary_code=…`
  answers *400 missing required fields: kindly provide guid or token to fetch an authorization* as of
  UAT 2026-12-03; a `status` filter does not help and neither does `patient_id`. The beneficiary-wide
  *listing* is gone, while the single-record lookup remains.

  The method is kept and still reaches the server, so a restored endpoint needs no release. What it
  existed for still works by another route, and the docstring now says so: **to clear a dangling
  `PENDING` authorization, call `authorize()` again** — DHA answers with the blocking record, token
  and all, and that token is what `reject()` takes. Verified end to end on UAT.

## [0.1.58] — 2026-11-27

### Changed
- **Comprehensive documentation synchronization across both packages.** Brought `README.md`,
  `docs/api/WORKFLOWS.md`, `docs/ARCHITECTURE.md`, and `docs/NACARE_INTEGRATION.md` up to date
  with all production behavior and contracts.
- **Documented `smart_access`:** Full architecture, workflows, resources (`smart.sessions`,
  `smart.members`, `smart.rules`, `smart.clinical`, `smart.preauth`, `smart.claims`), and
  `SmartClaimSession` guide for private medical insurer eClaims.
- **Inpatient discharge contract:** Clarified that `POST /claims/discharge` is the final submission
  for inpatient claims and that calling `submit()` afterwards is rejected by DHA.
- **Single per-diem claim line constraint:** Clarified server-enforced constraint allowing at most one
  claim line per diem across the entire claim.
- **Minors biometrics & station workflow:** Documented `sha.biometrics` integration with `CaptureStation`
  and asynchronous match callback handling.
- **Pre-authorisation status hierarchy:** Documented the 11 `PreauthStatus` states, helper properties,
  and polymorphic `PreauthDetails` payloads.

## [0.1.57] — 2026-11-15

### Fixed
- **Every inpatient resubmission was refused before it left the building.** `Discharge` requires
  exactly one consent proof, and a claim sent again after `resubmit_lines` carries neither: DHA does
  not ask a second time — *"the first-time-only fields (invoice number, discharge reason, and consent)
  are not required again"* — and a claim comes back from SHA days or weeks after the visit, long after
  any OTP has expired. The desk saw `discharge needs either otp or discharge_auth_guid, not both and
  not neither`, about a field nobody could fill. `Discharge.resubmission` / `discharge(…,
  resubmission=True)` is the one case that may carry neither. Sending *both* still contradicts itself
  and is still refused, however the claim got here.

## [0.1.56] — 2026-11-15

### Added
- **`LineResubmission.extra` and `.acknowledged`.** The dev HIE answered
  `POST /claims/lines/resubmit` with **200 and all four modelled fields empty** — no line, no status,
  no message, no timestamp. A caller then cannot tell a reopen that happened from one that did not:
  the call did not raise, so the screen reported success, and the claim had not moved. `extra` carries
  whatever the server sent that those four fields do not model, so the answer can be read instead of
  guessed at; `acknowledged` is false when the server said nothing at all, which proves nothing about
  the outcome and says so. The payer preview settles it — a reopened claim moves to
  `DRAFT_PROVIDER_RESUBMITTED`.

## [0.1.55] — 2026-11-15

Documentation only; no behaviour changes. (0.1.53 and 0.1.54 are not recorded here — see their commit
messages.)

### Changed
- **A per-diem intervention takes one claim line, and this said the opposite.** `line_blockers` and
  `ClaimSession.add_line` both explained, at length, that DHA writing the per-diem line itself makes a
  facility line *unnecessary rather than forbidden*. Production disproved it on 2026-11-15:
  `failed to add claim line item: intervention_code: Only one line per diem is allowed`, once per
  charge, after the first was accepted. Send one line — it is what carries the diagnoses and
  attachments — and settle the rest of the stay from `per_diem_allowance`.

  The behaviour is unchanged and deliberately so: `line_blockers` pre-empts only refusals a caller
  cannot read back from the error, and this error names the rule plainly. Blocking it locally is also
  what once left a real inpatient bill unable to send anything at all, every charge having defaulted to
  the visit's one active intervention. The reasoning for *not* blocking it is now recorded as that,
  rather than as a claim about DHA that was not true.

## [0.1.52] — 2026-11-01

Everything DHA's *Understanding Preauth Statuses* guide and its elective scenarios (3 and 4) say about
a pre-authorisation, read from SHA's own answer instead of inferred.

### Added
- **`PreauthStatus`** — the eleven published statuses, grouped by *whose move it is*, which is the
  distinction the guide draws and the one that was being lost. `CLARIFICATION_AFTER_AUTOMATIC_CHECKS` is
  not a wait on SHA: it is SHA waiting on the facility, and a caller that reads it as "pending" waits for
  ever. Lenient like the other server vocabularies — an unpublished state survives as itself and must not
  read as the one state that unblocks billing.
- **`Preauthorization.is_approved` / `.needs_clarification` / `.doctor_request_failed`**, and
  **`.preauth_notes`** — what SHA said it wants, read from whichever of seven keys DHA used, de-duplicated
  because a note repeated across entries reads as three different problems.
- **`InterventionCoverage.needs_manual_preauth_approval`** and **`.is_elective_preauth`**. This is the
  field both doc copies name as the one that tells an elective pre-auth from an in-visit one, at the
  moment the service is chosen — and it was being parsed and then dropped, so nothing downstream could
  tell scenarios 3 and 4 from 2 and 5. `needs_preauth` stays the *union* of the two, because "does
  anything need approving" is the question a billing screen asks.
- `AliasChoices` on all five preauth-kind flags, so `requiresRadiologyPreauth` and `isImagingPreauth`
  reach the same field whichever spelling DHA sends.

### Changed
- **`Preauthorization.is_submitted` → `.has_reached_payer`**, and it now answers that question correctly.
  It was defined as "anything that is not a draft", which is wrong twice: DHA files `CANCELLED` as
  "stopped **before** submission", and the entire doctor-approval loop sits before the payer sees
  anything. The first version of the test encoded the same misreading, so it passed.
- `PreauthRequest` refuses to be built without a doctor, rather than being refused by SHA after the form
  has been filled in.

## [0.1.51] — 2026-10-29

### Fixed
- **A rejected biometric authorization hung the capture for ever.** `AuthorizationStatus` had no
  `REJECTED`, so DHA's rejection arrived as a `LenientStrEnum` pseudo-member. `is_verified` was correctly
  `False` — but a caller had no way to tell *not finished yet* from *never will be*, and so polled
  indefinitely while the beneficiary's own screen reported the capture had succeeded.

  Observed in production 2026-10-29: biometric captures stuck on "waiting", for some patients and not
  others, on the same desk and the same day. The per-patient variation is the tell — it depends on what
  eCitizen holds for that patient, not on the facility, the workstation or the time.

### Added
- **`BIOMETRICS_NOT_FOUND_OTP_ALLOWED`, and the remedy it carries.** When eCitizen holds fingerprints for
  a patient that it cannot *use* for matching, no capture can ever succeed. DHA rejects the authorization
  and allows an OTP for roughly 24-48 hours — **even at a facility on enforced biometrics**.

  `AuthorizationReason` names the one published value and stays lenient for the ones that are not.
  `Authorization` gains:

  - `is_rejected` — terminal; stop polling. DHA is explicit that biometrics must not be retried for this
    patient, because a new attempt fails the same way.
  - `otp_allowed_after_biometrics_not_found` — rejected **and** carrying that exact reason. Both halves,
    matching DHA's own published check. The narrowness is the point: a rejection with no reason is an
    ordinary biometric failure, and reading it as an allowance sends a desk to an OTP that SHA refuses
    with "restricted to biometric visits".
  - `otp_allowed_until` — the last allowed day, parsed out of `notes`, **for display only**. DHA says that
    wording may change, so nothing branches on it: a sentence we cannot read costs a date on a screen,
    never a decision.

  `is_verified` is unchanged. A rejection is not consent, whatever remedy follows it.

  The reason field is spelled `authorization_reason` on the status callback and `authorizationReason` on
  `GET /claims/authorizations`. One declaration covers both through `WireModel`'s alias rules, and a test
  pins it — losing that would silently disable the remedy on whichever path changed.

## [0.1.50] — 2026-10-29

### Added
- **Fingerprint consent for minors.** `sha.biometrics` — `enrollment_status()`, `enrol()`, `verify()`,
  `match()` and `match_status()`, over `/biometrics/enrollments`, `/biometrics/enrollments/verify`,
  `/biometrics/enrollment-status`, `/biometrics/matches` and `/biometrics/matches/{match_id}`.

  **This is the only consent route a child has.** eKYC resolves the member, reads the national ID SHA's own
  Client Registry holds, and forwards it as `subject_id_number`; a minor has no national ID, so there is
  nothing to forward and an adult capture cannot verify a child at all. The flow is not an alternative, it
  is the whole of it.

  Three of the five calls dispatch a capture to a physical reader and answer `202` with a job or match id.
  **No verdict is in the response and none is polled for** — DHA delivers it to the facility's registered
  callback endpoint. `match_status()` is documented as a reconciliation read for a caller that missed its
  callback, "not to be called in a loop", and the docstrings say so at every level so nobody wraps it in
  one. A facility with no registered callback endpoint is refused `422` before anything is dispatched.

  `CaptureStation` sits beside `BiometricContext` rather than replacing it, because **DHA spells the same
  concept two ways**: eKYC wants `work_station_id`, these endpoints want `workstation_id`. One shared
  payload builder would mean one of the two flows silently sending a field the server ignores, and then a
  `400` naming a field the caller believes it sent. `device_id` has no adult equivalent at all — eKYC runs
  in a browser; this drives a reader attached to a named desk.

  `MatchResult.is_matched` is an equality test against `matched`, and `proof()` raises for anything else.
  That is **the inverse of the bug fixed in 0.1.49, deliberately**: there, an unrecognised authorization
  status silently meant *keep waiting* and a discharge hung; here the silent meaning of an unrecognised
  status must be *this is not consent*. A hung capture is an inconvenience; a capture wrongly read as proof
  is a child treated and billed on consent nobody gave.

  `EnrollmentStatus` separates `verified` from `non_verified` because DHA does: "the print is stored but
  not yet usable for consent". A child can be enrolled and still unable to prove anything. `can_consent`,
  `needs_enrollment` and `needs_verification` are the three questions a screen actually asks, and
  `needs_verification` is false for a child who has one confirmed finger and one half-done one — that
  child can consent now, and sending the desk into housekeeping would hold up a visit for nothing.

  Finger positions are validated before the call: 1–10 for enrolment and verification, and `0` ("any
  enrolled finger") accepted only for a match. DHA answers a bad one with a `400` naming the field; this is
  the same answer one round trip earlier, in a sentence a desk can read. `deadline_seconds` is omitted
  unless given, per DHA: "leave it unset unless you have a reason".

## [0.1.49] — 2026-10-29

### Fixed
- **`consent.get()` answered about the first authorization returned, not the one it asked for.**
  `GET /claims/authorizations` replies with a *list*, and this lookup read `records[0]` on the strength
  of the `token`/`guid` filter it had sent.

  That filter cannot be trusted. `consent.list()` in the same class is documented from UAT as receiving
  the whole facility's authorizations whatever `beneficiary_code` says — which is why it filters again
  on arrival, and why `test_consent_list_filters_out_other_beneficiaries` pins that behaviour on this
  very endpoint. Where `guid` is as loose as its neighbour, a beneficiary holding more than one
  authorization gets a different row back, and an older `PENDING` one cannot be told apart from a
  capture the server is still working on.

  The visible cost is a biometric discharge that waits for ever on a capture that already succeeded —
  for some patients and not others, depending only on how many authorization records the member
  happens to have. Suspected in production 2026-10-29: the eKYC page reported *"Biometrics are
  successfully captured"* while the claim panel stayed on `PENDING`, on the same desk, the same
  workstation and the same day as discharges that worked.

  The record is now selected by `guid`, then by `token`, compared case-insensitively — a UUID differing
  only in case is the same identifier.

  **It falls back to `records[0]` when no row can be told apart, deliberately.** Returning nothing there
  would assert that `guid` is always present and always spelled the same way on every record SHA
  returns, and this function also sits under the check-in consent path, which works in production
  today. A wrong guess would break a working flow to fix a suspected one. So the selection can only
  improve: a matching row is used, and where none exists the caller gets exactly what it got before.

  Still exactly one record is validated, so a malformed authorization belonging to somebody else cannot
  turn our own lookup into an `UnexpectedResponseError` — which validating the whole list would have
  allowed.

- **`FileId` was promised by `__all__` and not importable**, so `from sha_claim import *` raised
  `AttributeError` on it — while `files.download_link()` took `FileId | str` as its parameter type. The
  one name a caller needed in order to type that call was the one name they could not import. It is now
  exported from `sha_claim.domain.identifiers` like its neighbours.

  Found while preparing this release, and pre-existing. `tests/unit/test_public_api.py` now checks
  `__all__` as a whole — every name importable, a star import that succeeds, no duplicates — because the
  next one would be added the same way this one was: by hand, in a list of two hundred.

## [0.1.48] — 2026-10-28

### Added
- **OTP whitelisting.** `consent.request_otp_whitelist()` and `consent.otp_whitelist()` —
  `POST /patients/otp-whitelists` and `GET /patients/otp-whitelists/callback`.

  SHA's published remedy when biometrics will not match a beneficiary, and the only route left for a
  member it restricts to biometric discharge whose finger fails. NaCare reached it through a legacy
  proxy pointed at a base URL carrying no `/api/v1`, so DHA answered `404 page not found`. Probed
  directly, `…/middleware/patients/otp-whitelists` is a 404 and
  `…/middleware/api/v1/patients/otp-whitelists` is a 401 — present, and only missing a token. This
  client prepends `/api/v1`, so the call lands correctly and travels on the SHA credentials rather
  than a second set.

  The request is multipart, and `attachments` is a **JSON string inside a form field** naming the form
  field each file arrives under — DHA's own indirection, pinned field by field against its published
  Postman collection. The verdict is returned as DHA sends it: it is reviewed by a person and its
  shape is not published, so modelling it would mean dropping whatever it actually says.

  `biometric_attempts` is required and sent as given. DHA refuses requests with no evidence behind
  them, and inflating the count here would hide that from the desk rather than prevent it.

## [0.1.47] — 2026-10-28

### Fixed
- **Biometric discharge sent the wrong field name, so it never worked.** `discharge()` and `submit()`
  now send `discharge_auth_guid`; 0.1.46 sent `auth_guid`.

  DHA's biometrics guide describes the swap as *"remove the `otp` field and replace it with
  `auth_guid`"*, and 0.1.46 was built on that sentence. The API reference's field tables for
  `POST /claims/submit` and `POST /claims/discharge` both name the field **`discharge_auth_guid`**,
  and the server agrees: a biometric discharge carrying `auth_guid` is read as carrying no proof at
  all and refused with *"Please provide a beneficiary discharge authorization method: OTP or
  biometrics"* (seen in production, 2026-10-28).

  `auth_guid` is a real field — it is what `POST /claims/visit` takes, alongside `match_id`. Opening a
  visit and ending one are different calls, and the same kind of value has a different name in each.
  A test now asserts both keys by name and that neither request may carry the other's.

  Also corrected by this: biometric discharge was thought to be inpatient-only, because the guide
  documents the swap only for `/claims/discharge`. The reference shows `discharge_auth_guid` on
  `/claims/submit` too, so capitation and outpatient claims take the same path.

### Changed
- `Discharge.auth_guid` and `Submission.auth_guid` are renamed `discharge_auth_guid`, as are the
  `discharge()` and `submit()` keyword arguments. Breaking for 0.1.46 callers only, and deliberate:
  a local name that differs from DHA's is what produced the bug.

## [0.1.46] — 2026-10-28

### Added
- **Biometric discharge.** `discharge()` and `submit()` take `auth_guid` as an alternative to `otp`.

  SHA restricts some beneficiaries to biometric discharge at a given facility and refuses their
  discharge OTP outright — *"This beneficiary (…) is restricted to biometric discharge at (…). If you
  need to use OTP for discharge submit a whitelist request for this beneficiary."* (seen in production,
  2026-10-28). There was no way to discharge such a member: `Discharge.otp` was required and the wire
  always sent it, so a complete claim stopped at its last step with nothing to try.

  DHA's biometrics flow answers it in one line — authorize with eKYC exactly as a visit does, then call
  discharge *"removing the `otp` field and replacing it with `auth_guid`"*. That replacement is the
  contract, so the two never travel together: `Discharge` and `Submission` refuse to be built carrying
  both, and refuse to be built carrying neither. Resolving that at the wire by field order would decide
  **who consented to the discharge** by the order a dict happens to be assembled in, and that answer is
  what SHA keeps on the claim.

  `otp` keeps its place and its behaviour; every existing call is unaffected.

## [0.1.45] — 2026-10-27

### Added
- **The production base URL.** `https://ilm-hie.dha.go.ke/middleware`, given by the HIE team and still
  not on the developer portal — which is why `_BASE_URLS[PRODUCTION]` was blank and `SHA_BASE_URL` was
  mandatory for a production client. It no longer is; the variable still overrides the default, so an
  integration already setting it is unaffected.

### Documented
- **What a status callback actually delivers.** The HIE team sent integrators the payload: a flat
  object with `entity_type` (`claim` / `preauth` / `authorization`), `subject_guid`, `from_state`,
  `to_state`, `facility_fr_code`, `timestamp`, `consent_token` and `notes`, plus `provider_claim_no`
  on a claim and `tenant_code` on the other two.

  Nothing in the SDK changes. `CallbackEntityType` already held exactly those three values, and the
  position taken in 0.1.35 — model the management API, not the delivered body — still holds, because
  **the one thing they did not send is any way to prove a delivery came from them.** No signature, no
  shared secret, no mTLS. A documented body is not an authenticated one, and `to_state: APPROVED`
  arriving over an unauthenticated POST is exactly the value it would be most costly to believe.

## [0.1.44] — 2026-10-21

### Added
- **`PatientRecord.deceased_datetime`, `.deceased_raw` and `.is_deceased`.** The Client Registry
  records a date of death and the SDK was dropping it, so a caller had no way to know. Registering a
  patient or opening a visit against someone the national registry knows has died is a fraud finding
  rather than a billing error, and the registry is a far stronger signal than anything visible at a
  desk.

  `is_deceased` is deliberately **not** derived from the parsed timestamp alone. The registry omits
  the key entirely for the living rather than sending null, so any value at all means a death — and
  a format this parser does not recognise would otherwise read as `None`, indistinguishable from a
  living member. `deceased_raw` keeps the value as sent, and `is_deceased` is true when either is
  present, so an unfamiliar date format fails towards refusing a visit rather than allowing one.

## [0.1.43] — 2026-10-21

### Added
- **`IdentificationType` carries the whole set the Client Registry documents.** It held `National ID`,
  `Alien ID` and `Refugee ID`; `GET /patients` also accepts `ClientRegistry ID`, `Birth Notification`,
  `Birth Certificate` and `Mandate Number`.

  `ClientRegistry ID` is the one that mattered: it looks a member up by the CR number already on their
  record, which is the only identifier that survives their documents changing. Without it a caller
  holding a CR number and nothing else could not ask the registry who that person was — and a
  dependant is frequently given as a CR number and nothing else.

- **`PatientRecord.dependants`, and the `Dependant` that carries one.** The registry groups a
  principal's dependants by relationship and returns each group's members as rows. Only the CR number
  was kept; the relationship and the names alongside it were dropped on the floor.

  So a caller could tell that a principal had three dependants but not who they were or how they were
  related — which is the whole of the question being asked, because the member who produces an ID at
  a desk is frequently not the one who is ill. `dependant_ids` is unchanged and still lists the same
  people in the same order.

  Only `id` is documented in those rows, so names are read leniently, `is_named` says whether one
  arrived, and anything unmodelled is kept in `extra` rather than discarded.

## [0.1.40] — 2026-10-14

### Fixed
- **A claim line priced at zero is refused here, not at DHA.** `NewClaimLine` rejected a negative
  `unit_price` but accepted zero, and DHA requires more than zero. A service the facility price list
  has never been given a rate for therefore travelled all the way to the eClaims API and came back as
  `400 failed to decode request body: unit price must be greater than 0` — a message naming neither the
  line nor the service, on a request that carries the claim's diagnoses and attachments with it.

  `LineEdit` is validated the same way, because `PATCH /claims/lines/edit` applies the same rule to the
  same field. `quantity` was already checked this way; the price check was simply looser than the rule
  it mirrored.

## [0.1.39] — 2026-10-11

### Added
- **`InterventionCoverage.applicable_document_types` and `.optional_document_types`.** SHA publishes
  three document lists per intervention and only one was modelled.

  `requiredClaimDocuments` is what a claim is refused without — that one was already here.
  `applicableDocumentTypes` is everything SHA will *accept*: wider than required, narrower than the
  31-value vocabulary, and a type outside it is refused by name. `optionalDocumentTypes` is what it
  will look at without insisting on.

  Both sat in `extra` and were dropped, so a desk asking "what else can I send?" had no answer, and
  one sending something reasonable got a refusal naming a field. Kept apart from the required list on
  purpose: shown together, five documents look mandatory when two are not. `applicableDocumentTypes`
  is deduplicated — DHA repeats entries in it (`CLAIM_FORM` twice on SHA-06-022).

## [0.1.38] — 2026-10-11

### Added
- **`emergency.identify(...)` — naming a casualty who was admitted unidentified.**

  DHA's unidentified-emergency scenario posts to `/claims/emergency` **twice**: once without a
  beneficiary so treatment can start, and again once she is recognised, carrying the original payload
  plus her CR number, her OTP and **the consent token of the claim already treating her**. That token
  is what makes the second call an update — the protocols billed while she was unknown stay on the
  claim.

  `EmergencyCase` had no `consent_token` and the request never sent one, so the second post would have
  opened a *second* case: the treatment given under the first stranded on a claim that can only be
  submitted as an unknown patient, and the facility paid for one of the two. A token without a
  beneficiary is refused before the call, because that is the same unidentified case posted again.

## [0.1.37] — 2026-10-10

### Added
- **`eligibility.interventions(patient, sub_benefit_code="", *, code="")`.** Both filters are optional
  in DHA's API and only one was ever sent. `code` fetches a single intervention's coverage without
  knowing its sub-benefit — which is the only route to `required_preauth_document_types` for a caller
  holding a code off a claim, where the sub-benefit is not carried.

  That list is published on this lookup and nowhere else, so without it a pre-authorisation is filed
  blind. UAT, 2026-10-10, filing one for SHA-06-022 (Chemotherapy medicines): *"Cannot create
  preauthorisation, missing the following required documents histopathology results, prescription,
  treatment plan"* — five documents SHA names on the coverage record, after the form had been filled in.

- **`InterventionCoverage.optional_preauth_document_types`.** Published beside the required list and
  previously dropped. Kept apart from it on purpose: shown as one list, five documents look mandatory
  when two are not, and a desk chases paper it never needed.

## [0.1.36] — 2026-10-10

### Fixed
- **`FINALISED` is an approval.** `ElectivePreauth.is_approved` tested for `"APPROV"`, and the state
  DHA's elective scenario ends on — "payer approved; valid for claim creation" — contains no such
  substring. An elective pre-auth that SHA had granted therefore read as still pending, which is the
  worse direction for this particular error: a desk holding a real approval was told to keep waiting,
  with the operation already booked. `ACTIVE` stays unapproved on purpose; the doctor has signed but the
  payer has not.

### Added
- **`claims.before_visit(authorization)` — the pre-visit half of an elective pre-authorisation.**

  This library has said in three places that such a thing cannot exist: *"there is no way to raise a
  pre-auth before a visit: `POST /preauths` takes a `consent_token`, which only `POST /claims/visit`
  issues."* The second clause is wrong. `POST /claims/authorize` issues one too, and DHA's elective
  scenario files the pre-auth against it with no virtual claim in existence — created
  `PENDING_DOCTOR_APPROVAL`, signed by the doctor into `ACTIVE`, finalised by the payer into
  `FINALISED`, and only then is the visit opened on the day of the operation.

  The session it returns is for `request_preauth()` and `preauths()` only; there is no claim behind it,
  so billing calls will be refused by SHA. On the day, open the visit with the **same patient and the
  same intervention code** — that is how SHA links the approval to the new claim.

- **`Authorization.awaiting_elective_preauth`.** `overall_preauth_finalised` has been mapped off the
  wire since the beginning and read by nothing. The elective authorization moves
  `AUTHORIZED_PENDING_VISIT` → `AUTHORIZED` only when the pre-auth is finalised, and only then may a
  claim be created; this says whether that has happened. Scoped to `is_elective` deliberately — the flag
  arrives `false` on ordinary authorizations too, and blocking an everyday visit over a pre-auth nobody
  raised is a worse failure than the one it prevents.

## [0.1.35] — 2026-10-09

### Added
- **Status callbacks — `sha.callbacks`.** DHA now publishes a push channel, which overturns the premise
  the tracking design was built on. The certification notes and NaCare's design doc both say "the HIE API
  has no push/webhook; tracking is poll-based"; that was true when written and is not any more. All nine
  management operations are here: list/register/update/delete an endpoint, and list/register/read/update/
  delete its operations.

  `register()` does both halves at once, because an endpoint without an operation returns 201 and then
  delivers nothing — the easiest way to lose a day to this API. Three other traps are refused before the
  call rather than by DHA: a `base_url` that is not absolute (registers cleanly, never delivers), an
  `auth_type` other than `none` without the `secret_ref` the HIE issues out of band, and `DELETE` as a
  delivery method (accepted at registration, fails at delivery). `prod` is not `production`, and
  `CallbackEnvironment` reports it as unknown rather than sending it.

  Listings come back as a **bare JSON array** here, not the `{results: […]}` envelope the rest of the API
  uses; both are tolerated. Paused endpoints and operations are omitted from listings, so
  `callbacks.operation(id)` is the only way to tell "paused" from "never registered" — `pause_endpoint`
  and `resume_endpoint` wrap that.

  **What is deliberately not modelled is the callback payload.** DHA specifies the management API in full
  and says nothing about what it delivers, nor which status values it carries, nor how a callback is
  signed. Turning an undocumented body into claim state is the caller's decision; the safe reading of a
  callback is "something changed, go and ask".

- `PPB` (Pharmacy and Poisons Board) on `RegulationBody`. DHA lists four regulators and this one was
  missing, leaving no way to name a pharmacist as the practitioner on a prescription or a dispense — the
  one place they are most likely to be it.

### Fixed
- **The dispenser's identification type is sent as chosen.** `POST /prescriptions/dispense` refuses
  `registration_number`, and this rewrote it to `National ID` in flight — so a dispense went through with
  a practitioner's licence number filed as their national id, on the record of who handed medicine to a
  patient, and nothing said so. The caller's choice now reaches DHA unchanged; if DHA still refuses it,
  it says so, and a refusal naming the field beats a record that is quietly wrong.

## [0.1.34] — 2026-10-09

### Fixed
- **`discharge()` is the INPATIENT submit, and `submit()` now refuses that service type.** DHA settles a
  question 0.1.33 could only document:

      400 failed to perform requested claim operation: Kindly note claim of service type INPATIENT
      cannot be submitted, use appropriate route for the claim.

  Its dispatch guide agrees — "inpatient claims are dispatched through `POST /claims/discharge` instead" —
  as does the per-diem scenario, whose call sequence contains no `/claims/submit` at all. The earlier
  reading, that UAT wanted discharge *and then* submit for every service type, was wrong for inpatient.

  So the service type picks the call and never both: inpatient through `discharge()`, everything else
  through `submit()`. `submit()` checks the held snapshot and raises `RequestValidationError` rather than
  spending a call DHA will reject; a session with no snapshot yet is left to the server, as elsewhere.

  Callers that previously discharged *and then* submitted an inpatient claim should drop the submit — it
  was never reaching SHA. Note that discharge is final: it submits, so nothing on the claim can change
  afterwards, and `preview()` beforehand is the only check that the claim is complete.

## [0.1.33] — 2026-10-09

### Added
- **The per-diem rules from DHA's SHIF IP scenario, as checks on a snapshot.** `VirtualClaim.active_per_diem`
  (the one intervention a visit is paid by the day under), `lines_for(intervention)`, and
  `line_blockers(intervention, unit_price)`. The last answers the question DHA answers destructively: a
  per-diem `unit_price` above the facility's Hospital Level Tariff does not refuse that line, it "rolls back
  the entire request", so the diagnoses and attachments of a combined billing call are lost with it — and the
  400 that comes back says none of that. `add_line` now refuses it from the held snapshot instead, and a
  session with no snapshot yet is left to the server.

  DHA generating the per-diem line itself makes a line from the facility *unnecessary, not forbidden*. These
  checks deliberately do not refuse the stay's other charges: read the other way, a real inpatient bill can
  send nothing at all, because every charge defaults to the visit's one active intervention.

- **`MULTIPLE_ACTIVE_PER_DIEM` submission blocker.** A claim may carry one active per-diem intervention; a
  ward change is `switch_intervention`, not a second `add_intervention`. Whether a *new* code is per-diem is
  not on the claim snapshot — it comes from the coverage catalogue — so `add_intervention` cannot pre-empt
  it, and this reports the state after the fact.

### Fixed
- **`switch_intervention` refuses a cross-fund switch before spending the call.** An intervention code names
  its scheme family: `PMF-*` is the Public Officers fund, `SHA-*` is general cover. DHA will not combine the
  two and says so only afterwards — `Intervention Combination: HDU CARE (Public Officers Medical Scheme Fund)
  (PMF-03-002) cannot be combined with ICU CARE (SHA-03-001)` — which is an obscure way to learn that the
  right ward was picked from the wrong fund. The prefixes decide it, so no call is needed.

### Documentation
- **`ClaimSession.discharge` records a contradiction, rather than resolving it.** DHA's published per-diem
  scenario states that discharge "both discharges the patient and simultaneously submits the claim to SHA.
  There is no separate submit step for inpatient claims", and its call sequence contains no `/claims/submit`.
  That is the opposite of what UAT was observed to require, which is why `submit` still exists and is still
  called. Until the two agree, treat a `submit` after an inpatient `discharge` as possibly redundant rather
  than load-bearing; `preview()` settles which of the two filed the claim.

## [0.1.32] — 2026-10-05

### Fixed
- **Primary doctor assignment on pre-authorisations (`is_primary: true`).** `POST /preauths` requires
  each doctor in the serialized `doctors` JSON array to carry `is_primary: true` for the primary attending
  practitioner. Preauthorisation requests now explicitly serialize `is_primary` (defaulting the primary
  doctor to `True`), preventing SHA's rejection `400 : A primary doctor must be assigned to the preauthorisation`.
- Added optional `is_primary` support on `PractitionerRef`.

## [0.1.31] — 2026-09-30

### Added
- **The Shared Health Record's referral query — `GET /shr/ServiceRequest`.** `sha.shr.referrals(...)`,
  which is the first SHR read in this SDK that carries **no consent token**. DHA scopes it by organisation
  rather than by patient, and that is what makes a referral *inbox* possible: a receiving facility can see
  that a patient is coming before the patient, and their OTP, has arrived. Direction is which argument you
  pass — `performer=` for referrals sent to us, `requester=` for ones we raised — and the FHIR
  `:Organization` reference-type modifier lives in `ShrReferralQuery.as_params` so no caller has to
  remember the colon. One of the two is required; a query with neither would search every referral DHA
  holds.

  Raising a referral still goes through `POST /shr/bundles` as a `ServiceRequest` entry, which **does**
  need consent. The two directions therefore have asymmetric consent requirements, which is the main thing
  to understand about the endpoint.

- **`GET /shr/Observation`** — `sha.shr.observations(...)`. Notable only for its headers: it needs
  `X-Consent-Token` **and** `X-PUID`, and `X-PUID` is required here and nowhere else in this SDK. Every
  other endpoint sends the reading clinician as a `practitioner_id` *query parameter*. Same fact, different
  place, and DHA rejects it in the wrong one. Largely redundant with
  `records(resources=["Observation"])`; added because DHA publishes it and because paging one resource
  type is cheaper than paging the whole record.

- **`GET /shr/security-labels`** — `sha.shr.security_labels()`, the catalogue behind a resource's
  `meta.security`. Modelled rather than passed through, unlike the FHIR searches, because it is reference
  data a screen has to reason about: which codes mean *restricted*, which are sensitivity rather than
  confidentiality. `ShrSecurityLabel.kind` is **derived** from the HL7 system URI rather than trusted from
  DHA's free-text `category`, with the code list as fallback, and an unrecognised code reports as `UNKNOWN`
  rather than being filed under a guess — mistaking a sensitivity code for a confidentiality one would
  misreport how guarded a record is. `display` falls back to the bare code, never to an invention: `SUD`
  and `GDIS` mean nothing to a desk, but a code can at least be looked up.

- **The Facility Registry — `GET /facilities/search`.** New `sha.facilities` resource, with `search(...)`
  and `find_by_fr_code(...)`. Everywhere else in this SDK a facility is *implied* by the credential or by
  `activate_facility`; this is for naming a facility that is **not** us, which a referral has to do because
  the SHR addresses referrals by FR code (`Organization/FID-17-116073-1`).

  Two traps, both silent. The query key is **`identifier-type`**, hyphenated, unlike every snake_case
  parameter elsewhere — DHA ignores the snake_case spelling and applies its own default. And a lookup by
  identifier answers with a bare object while a name search answers with a list, so validating the envelope
  as a record yields one facility with no FR code, which is a picker entry a referral cannot address.

  `FacilityRecord.is_referable` is the reading that matters: operational **and** SHA-contracted. A code is
  not the same as a facility that can receive the patient — the registry answers for hospitals that are
  suspended and for hospitals that never contracted with SHA. `is_operational` is matched negatively, so an
  unrecognised status reads as operational: wrongly hiding a hospital that could have taken the patient is
  the worse failure.

### Notes
- `docs/api/spec/eclaims.json` predates the SHR and carries none of these paths, so
  `test_spec_drift.py` does not cover them — the position the existing SHR requests were already in. The
  contract is pinned by `tests/contract/adapters/test_shr.py` and the new `test_facility_registry.py`
  against the published Postman collection and the DHA docs.

## [0.1.30] — 2026-09-27

### Fixed
- **Every pre-auth with an attached document raised a 500 inside the caller's own backend.** The wire
  builders read `attachment.document_type.value` unconditionally, so a caller passing the string it read
  off a form got `AttributeError: 'str' object has no attribute 'value'`.

  Both forms are legitimate. `DocumentType` is the vocabulary for **claim** attachments; a
  pre-authorisation has its own, shorter list — `LOU`, `CLINICAL_DOCUMENTATION`, `PROFORMA_INVOICE`,
  `RADIOLOGY_REQUEST` — which DHA publishes only in the Postman collection and which that enum does not
  carry. Forcing a pre-auth attachment through `DocumentType` would reject types SHA accepts.

  `Attachment.document_type` now takes `DocumentType | str`, and `Attachment.wire_document_type`
  normalises it for the four places that build a payload.

### Added
- `Attachment` refuses a blank document type at construction. SHA rejects an attachment sent without one,
  so the failure belongs where the mistake is rather than on the wire.

## [0.1.29] — 2026-09-27

### Fixed
- **An upstream crash was being reported as a claim rejection.** DHA answered a live claim submission with
  **400** whose body was its own upstream's HTML error page — `<title>Server Error (500)</title>`. Taking
  the status line at face value turned *"SHA crashed and we do not know whether the claim went through"*
  into *"SHA rejected your claim"*.

  That distinction decides what a desk does next. A rejection says fix the claim and resend; a crash says
  the outcome is unknown and resending may duplicate a claim that already landed — on a national system,
  against a real invoice.

  A body that is HTML is now treated as an upstream failure whatever the status says: this API answers
  JSON for everything, so an error page is not an answer at all. It raises `TransportError`, which
  `SubmitClaim` turns into `SubmissionOutcomeUnknownError` and the caller parks in SUBMIT_UNKNOWN for
  `preview` to resolve. An ordinary JSON rejection is untouched and still a rejection.

- **The headline is a sentence, not a page of markup.** The error read `failed to perform requested claim
  operation: <!doctype html> <html lang="en"> <head> <title>…` in red, in the UI. It now reads
  *"SHA's own server failed (Server Error (500))"*; the raw body is still on the exception for support.

## [0.1.28] — 2026-09-27

### Fixed
- **`regulator` is sent UPPER-case.** 0.1.27 lower-cased it, following DHA's own rejection message —
  `invalid practitioner regulator: kmpdc valid choices are [kmpdc coc ppb nck]` — which lists the choices
  in lower case and then refuses them in lower case. Tested one spelling at a time on UAT:

        kmpdc  → rejected        KMPDC → accepted
        Kmpdc  → rejected        PPB   → accepted
        ppb    → rejected

  The message describes a case-insensitive set that is not implemented. Reading it literally is what broke
  this, and the lower-case release never reached a caller.

## [0.1.27] — 2026-09-27

### Fixed
- **Two gateways were reading DHA's errors as data.** `parse_as` enforces the response status; the SHR
  record/label reads and the health-worker lookup called `response.json()` directly and skipped it. A 400
  body was then handed to `model_validate`, which accepts it because the wire models allow extra fields —
  so a failed registry lookup came back as a `HealthWorker` with every field blank, and a desk validating a
  registration number would have seen an empty name and read it as *found*. All three now raise.

### Changed
- **`find_health_worker` requires a `regulator`, and sends it lower-case.** Established on UAT: omitting it
  is refused with `invalid practitioner regulator:  valid choices are [kmpdc coc ppb nck]`, and DHA rejects
  the upper-case spelling every other part of this API uses. Note `ppb` — the Pharmacy and Poisons Board —
  which `RegulationBody` does not carry, because a claim never names one.
- **"No practitioner membership" is reported as not-found, not as a failure.** DHA spells it as a 400, but
  the registry holding nobody with that number is an answer a desk needs; `find` returns `None`.

## [0.1.26] — 2026-09-27

### Added
- **The Health Worker Registry** — `client.health_workers.find`, over `GET /api/v1/professionals`. Two
  uses: it resolves a regulator's registration number to the registry id the SHR wants as
  `practitioner_id` (the same person, a different identifier, and not interchangeable), and it checks a
  registration number belongs to somebody real *before* a pre-auth is filed against it, instead of finding
  out from a rejection days later. Answers `None` when the registry holds nobody — which is an answer.

### Fixed
- **The SHR record fetch never returned anything.** `WireResponse.json` is a method, and the first cut of
  the gateway wrote `response.json if isinstance(response.json, Mapping) else {}` — which compares a bound
  method against `Mapping`, is always false, and so returned `{}` for every patient. Nothing would have
  looked broken: the panel would simply have said "no records", for everyone, for ever. Caught by mypy's
  `truthy-function` check before it shipped, and now pinned by a test that asserts the bundle survives.

### Notes
- There is no 0.1.25. Its tag was cut with an unsorted `__all__`, the release gate refused it, and nothing
  reached PyPI — so its contents ship here instead of leaving a version number that resolves to nothing.

## [0.1.24] — 2026-09-27

### Added
- **The Shared Health Record**, under a new `client.shr` namespace: request and verify consent, poll it,
  resend the code, refresh or close the visit, read patient records, submit a FHIR bundle, and look up
  resource security labels. Nine endpoints, taken from the published Postman collection.

  The SHR answers a different question from the rest of this SDK — not *what may we bill* but *what has
  been done for this person elsewhere* — and it is **separately consented**. A member who has agreed to the
  visit has not agreed to their records being read, and DHA sends a second OTP for that. Anything built on
  this has to account for the patient being asked twice, and for them having left before a clinician wants
  the history.

- `ShrConsentTokenValue`, a credential type. The token opens one patient's history across every facility
  that has ever treated them, so `repr` and `str` redact it and it travels in `X-Consent-Token` rather than
  a query string, where it would land in access logs and browser history.

- `WireRequest.headers`, for per-request headers. Only the SHR needs them, and its token belongs on the one
  request that carries it rather than on the client.

### Notes
- **FHIR is deliberately not modelled.** DHA passes the upstream search result through unchanged and the
  callers already speak FHIR; a partial second implementation here would be a liability rather than a
  convenience. Bundles go out and records come back as mappings.
- `submit` returning `success` means DHA accepted the *envelope*. The contents are validated upstream and
  asynchronously, so it is not confirmation that the resources were stored — pass `callback_url` to hear
  the real outcome.
- `otp_record` is reissued by a resend, and verifying with the original value then fails in a way that
  looks like a wrong OTP. `resend_otp` returns the value to use.

## [0.1.23] — 2026-09-27

### Fixed
- **`__version__` reported the wrong release.** 0.1.22 shipped with `pyproject.toml` at 0.1.22 and
  `sha_claim.__version__` still reading `"0.1.21"`, so `pip show` and the package disagreed about what it
  was. NaCare gates startup on that string, so a backend pinned correctly to 0.1.22 refused to boot with
  *"sha-claim 0.1.21 is installed but NaCare needs >= 0.1.22"* — the right version insisting it was the
  wrong one. `test_version_matches_pyproject` now fails the build before such a release can leave.

  Deriving `__version__` from package metadata was tried and rejected: an editable checkout reports
  whatever it was last installed as, which would make the same guard reject every development environment.

## [0.1.22] — 2026-09-26

### Added
- **Elective pre-authorisations are recognised**, on the preauth (`is_elective`) and on the authorization
  (`is_elective`, `elective_preauth`, and SHA's own `server_needs_preauth`), with a new `ElectivePreauth`
  carrying the earlier approval's status, type and service window.

  This is recognition, not a new capability, because **the API offers no way to raise one**. Across the 48
  endpoints DHA publishes there is no elective endpoint and no elective field on any request body; Postman
  has neither. `POST /preauths` requires a `consent_token`, which only `POST /claims/visit` issues, which
  only an authorised consent produces — so a pre-auth cannot exist before the patient has arrived. What
  makes one elective is that its service is dated later, and when the member returns, SHA reports the
  approval on the **new authorization** rather than anywhere a facility could look it up. That is the whole
  of the mechanism, and `elective_preauth` is where it now lands.

- `ElectivePreauth.is_approved` — substring-matched against SHA's several spellings of approval, and
  **anything unrecognised is not approved**. An elective approval is the one most likely to be assumed: it
  was granted days ago by someone who may be off today, and a theatre list built on a pre-auth SHA never
  granted is refused after the operation.

- `Preauthorization.countdown_label()` — reports SHA's `countdown` as a number and names it as SHA's.

### Notes
- **`countdown` has no published unit.** DHA sends a bare integer, the guides give it no description, and no
  Postman request produces one; the plain readings — days, hours, sessions — differ by orders of magnitude.
  Earlier planning for this work assumed seven days. That was an assumption, and an operating list would
  have been scheduled against it, so nothing here presents it as a deadline until UAT settles it.

### Fixed
- `Authorization.needs_preauth` now takes SHA's own top-level flag **or** any authorized intervention
  asking for one, instead of only the latter. An authorization can arrive with no interventions listed while
  SHA still wants a pre-auth; reading that as "none needed" bills a line SHA refuses.

## [0.1.21] — 2026-09-26

### Fixed
- **`POST /preauths` multipart was wrong in four places, and attachments were silently lost.** The builder
  was written against a portal reference that does not publish the inner schema of `items`, `diagnoses`,
  `doctors` or `attachments`, and carried an `UNVERIFIED` note saying so. Corrected against the published
  Postman collection:
  - an attachment entry names its own form part through **`file_field_name`**, and that part must exist —
    `attachments_0_file_blob`, not `attachment_0`. A file SHA cannot resolve is dropped without complaint,
    so every pre-auth was reviewed with no supporting documents.
  - the title field is **`document_title`**, not `title`;
  - each diagnosis repeats the **`consent_token`** beside its `icd_code`;
  - an item carries **`unit_price`** only;
  - a doctor carries the **`intervention_code`** they are attached to.

### Added
- **Intervention coverage now carries what SHA states about a pre-auth**, instead of dropping it into the
  untyped `extra` bag: `required_preauth_document_types`, `required_claim_documents`, `is_multisession`, and
  the five `requires*Preauth` flags behind a `preauth_kind` property. All of it arrives on the coverage
  lookup, **before a visit exists** — so a desk can be told which documents to gather while the service is
  still being chosen, and the specialised form is SHA's own answer rather than one inferred from the code
  family.
- **The five specialised pre-auth forms**, as a `details` object on `PreauthRequest`: `SurgicalDetails`,
  `RenalDetails`, `OncologyDetails`, `OpticalDetails`, `ImagingDetails`, with `NoDetails` for a normal one.
  One endpoint serves all six; only the clinical detail changes.
- `domain/preauth_vocabulary.py` — the closed choices in one file.

### Notes
- **DHA publishes these enums twice and the two copies disagree**: the prose guides say `General
  Anaesthesia`, `Stage 1`, `Once a month`, `Framed`; the Postman collection sends `GENERAL`, `STAGE_1`,
  `ONCE_A_MONTH`, `FRAMES_LENSES`. The guides also say `number_of_sessions` where Postman sends
  `number_of_sessions_required`. This release takes Postman's spelling — a runnable artifact beats prose —
  and records the alternative in `DOCS_SPELLINGS` so a UAT answer is a one-line correction.
- Optional booleans (`is_co_insured`, and the employment/accident questions on a surgical form) are omitted
  when unanswered rather than sent as `false`: on those two, a `false` nobody typed is a claim about
  liability.

## [0.1.20] — 2026-09-26

### Added
- **POMSF balances (`GET /patients/pomsf-balances`), parsed rather than raw:**
  - Added `PomsfBalance`, `PomsfPolicy`, `PomsfBenefit` and `PomsfFamilyMember` domain models.
  - Added `policy_year_for(day)` — POMSF policy years follow Kenya's financial year, which turns on 1 July.
    Asking for the wrong year returns another year's balance, which reads as a real answer.
  - `eligibility.pomsf_balances(...)` now returns a `PomsfBalance | None` and defaults `policy_year` to the
    year covering today. The previous raw payload is still available as `pomsf_balances_raw(...)`.

### Notes
- DHA publishes the `benefit` array of a member policy as a bare `[{}]`, so the amounts inside it are read
  by trying several plausible key spellings. Where none is present the SDK reports **`None`, never zero** —
  `PomsfBenefit.is_known`, `PomsfPolicy.remaining` and `PomsfBalance.remaining` all preserve that
  distinction, and `is_exhausted` is false for an unknown amount. A desk decides whether to open a visit on
  this figure, and a fabricated zero would turn away a covered patient.

### Changed
- **Breaking (internal):** `eligibility.pomsf_balances(...)` returns `PomsfBalance | None` instead of a raw
  mapping. `policy_year` is now optional.

## [0.1.19] — 2026-09-26

### Added
- **Biometric consent & eKYC integration (`POST /claims/authorize`):**
  - Added `BiometricContext` and `VerificationRequest` domain models (`request_url`, `embed_expiry`, `embeded_token`, `request_id`).
  - Added `consent.authorize_biometric(...)` on `AsyncSHAClient` supporting `agent_id`, `work_station_id`, `authorizing_device_os`, `ekyc_provider_id`, `provider`, and `factors: ["SHA"]`.
  - Added `Eligibility.consent_route()` method returning `ConsentRoute` (`OTP` | `BIOMETRIC`) based on payer flags (`facility_biometrics_enforced` and `whitelisted_for_otp`).
  - Wire authorization request mapping supporting optional biometric capture fields while preserving exact backwards compatibility with OTP authorizations.

## [0.1.18] — 2026-09-25

Documentation only — no code changes, so nothing to upgrade for.

### Docs
- **The consumer guide is now the README.** It was a pointer to `docs/GUIDE.md`; the guide now *is* the
  README, so the one document a consumer needs is the first thing they see on GitHub and on PyPI.
  `docs/GUIDE.md` remains as a stub with section links, and the `Documentation` project URL follows.
- Documented two resources that had never been written up: **`sha.auth`** (`identity()`, `check()`,
  `token()` — "which facility am I", without parsing a JWT) and **`sha.registries`** (§6.4 — the Client
  Registry, and `can_consent_by_otp()`, which answers before a failed authorize whether SHA can reach
  the member at all).
- WORKFLOWS §3.1: the `PER DIEM` mechanism, the four interventions carrying it, and why
  `intervention_overall_tariff` is `0.00` on all of them in UAT (a missing facility KEPH level, not the
  blanket zero-balance problem).
- WORKFLOWS §6.1: `patient_instruction` remains unanswerable from any published source — 36 candidates
  rejected, including every member of DHA's own `PRESCRIPTION-CONDITION-KENYA` value set, all 40
  administrative routes, free text and integer choices. The live portal page carries enumerations for 14
  other fields and none for this one. Recorded with the elimination table so it is not re-guessed.
- Corrected two errors in the guide: the `discharge()` recipe passed a `discharge_date` parameter that
  does not exist (it is `discharged_at`, defaulting to now), and `dispense()` was documented against the
  portal's `/prescriptions/dispenses`, which 404s — UAT serves the singular, as the SDK has sent since
  0.1.14.


## [0.1.17] — 2026-09-24

### Added
- **`PaymentMechanism.PER_DIEM` — SHA's bed rebate.** Critical care (`SHA-03-*`: ICU, HDU, NICU, burns) is
  paid by the day, not the item, and SHA accrues the stay itself. The mechanism is named nowhere in the
  portal spec and the fields that carry the accrual have empty descriptions, so this is modelled from
  observed UAT behaviour.
- `ClaimIntervention.is_per_diem`, `.accrued_per_diem_days`, `.accrued_per_diem`, `.keph_level_tariff`
  (SHA spells the wire field `kephLevelTarrif`), and `.per_diem_allowance` — what SHA will pay for the
  stay so far. It prefers SHA's own accrual, falls back to `keph_level_tariff × accrued_per_diem_days`,
  and returns **`None`, never zero**, when it knows neither: every per-diem intervention on UAT returns a
  `0.00` tariff because no rate is published for the facility's KEPH level, and a zero there would read as
  "SHA pays nothing" and push a covered stay onto the patient.
- `ClaimLine.rebate_amount`, `.sponsor_net`, `.patient_net`, `.benefit_exceeded` — how SHA splits a line
  between sponsor and patient. Computed by SHA and returned only; populated on lines read back from
  `preview()`, not on the line `add_line()` returns. The wire still calls the first `nhifRebateAmount`.

## [0.1.16] — 2026-09-24

### Fixed
- `registries.find_patient()` raised instead of returning `None` when the Client Registry holds nobody with
  that document: UAT answers `400 "zero results found in client registry"` rather than 404. A genuine failure
  still raises, so a registry outage is never mistaken for an unknown patient.

## [0.1.15] — 2026-09-24

### Added
- `canonical_scheme()`, `scheme_family()`, `belongs_to_scheme()` — DHA spells a scheme two ways (`POMSF` in
  eligibility, `Public Officers Medical Scheme Fund` on the claim) and decides a visit's scheme itself. These
  fold both spellings and express the one split a caller can decide: `PMF-*` codes are POMSF, `SHA-*` codes are
  any general scheme (DHA picks UHC or SHIF).

## [0.1.14] — 2026-09-24

### Fixed
- **`dispense()` posted to a path that does not exist.** The portal documents `/prescriptions/dispenses`; UAT
  serves `/prescriptions/dispense` (singular) and 404s the plural.
- **`dispense()` sent an identification type UAT refuses.** That endpoint alone rejects `registration_number`
  for the dispenser ("is not a valid choice") and accepts `National ID`, unlike every other practitioner field.

### Docs
- WORKFLOWS §9.13: the ePrescription family on UAT — `POST /prescriptions` is blocked by three undocumented
  vocabularies (`generic_concept_code`, `dose_unit`, `patient_instruction`), `GET /prescriptions` answers 403
  for this client, and `dispense` works but needs a prescription first.

## [0.1.13] — 2026-09-23

### Fixed
- **`PatientId` rejected a valid Client Registry number.** Two formats are live on UAT at once:
  `CR7678914660684-5` and `CR-2026-000256`. The strict form made `Eligibility.patient_id` `None` for any
  member with the second, which also made `member_found` and `is_covered_on()` false — a fully covered member
  looked uncovered and could not be used for anything downstream.

### Added
- `registries` resource — the Client Registry: `find_patient()` (`GET /patients`: identity document in, CR
  number out) and `contacts()` / `can_consent_by_otp()` (`GET /patients/contacts`). An empty contact list is
  exactly why `send_otp` fails with "the contact record … contact id 0 doesn't exist"; now it can be checked
  before the attempt.
- `Eligibility.facility_contracts` — the scheme names the acting facility is contracted for, which SHA sends
  and the SDK was discarding; plus `contracted_schemes_on(day)` (active ∩ contracted) and `can_consent_by_otp`.

## [0.1.12] — 2026-09-23

### Fixed
- **Breaking:** `eligibility.utilization()` returns `tuple[UtilizationBalance, ...]`, not one object. UAT answers
  with a bare list — one record per limit scope — which raised `UnexpectedResponseError` the first time the
  endpoint returned data (it had 400'd upstream until now). A bare object and a `{pageSize, results}` page are
  still accepted.

### Docs
- WORKFLOWS §9.11: `/patients/benefits/utilization` shape; `/facilities/{code}/beds/occupancy` verified live.

## [0.1.11] — 2026-09-22

### Added
- `Authorization.proof` — an authorization returned by `authorize()` can be handed straight to `open_visit()`
  as the `auth_guid` branch of `/claims/visit`; `open_visit` also accepts the `Authorization` itself.
- `ClaimSession.remove_doctor()` — `DELETE /claims/doctors` under its general name (the endpoint is not
  emergency-only); `remove_emergency_doctor()` stays as an alias.

### Fixed
- `open_visit` with a proof that is not an `Otp`, `BiometricGuid` or `MatchId` silently sent a request the
  server always rejects ("one of otp, auth_guid or match_id is required"). It now raises
  `RequestValidationError` before anything is sent.

### Docs
- WORKFLOWS §9.10: an unverified biometric authorization cannot open a visit ("Kindly ensure the biometrics
  visit has been successfully verified"), and `/patients/sub-benefits` is facility-scoped.

## [0.1.10] — 2026-09-21

### Added
- `ClaimSession.set_coverage(principal, policy_number)` — `POST /authorizations/covers` (POMSF schemes; DHA
  billing process page "Set Coverage", absent from the eclaims portal).
- `add_line` / `NewClaimLine` take `service_name`, `service_identifier`, `practitioner` and `attachments`
  (`LineAttachment`) — DHA's "Add New Line" and "Add Combined Billing Details" in one multipart call, with the
  upload timeout when files are present.
- Exports: `CoverageSelection`, `LineAttachment`.

## [0.1.9] — 2026-09-21

### Added
- `ClaimIntervention.is_active` (ACTIVE on the visit; only retired ones can be restored).
- `ClaimSession.switch_intervention` refuses `retain_bill_items=True` without both `bill_from` and `bill_to`
  (DHA requires the previous intervention's billing period) — `RequestValidationError`, nothing sent.

### Docs
- Intervention rules from the DHA process pages on `add_intervention` / `retire_intervention` /
  `restore_intervention` / `switch_intervention` docstrings: combination rules (no IP/OP mixing), retire
  refused with bill items, a linked diagnosis or a per-diem intervention, switch needs the same access point
  and no elective pre-auth on the new code.

## [0.1.8] — 2026-09-21

### Changed
- `EmergencyCase` / `emergency.open_case()` now require `notes` (keyword-only): UAT rejects an emergency case
  with blank notes (`{"notes": ["This field may not be blank."]}`), so the SDK refuses before sending.

### Added
- `InterventionCoverage.is_emergency` — payable from the Emergency, Chronic and Critical Illness Fund
  (`fund` contains `ECCIF`); the only interventions `POST /claims/emergency` accepts.
- Error text now unwraps DRF-style field errors and list-valued upstream messages:
  `{"notes":["This field may not be blank."]}` → `notes: This field may not be blank.`

### Docs
- WORKFLOWS §9.7: emergency facts learned on UAT (notes mandatory, ECCIF interventions, facility accreditation).

## [0.1.7] — 2026-09-20
### Changed
- `PatientId` now enforces the Client Registry shape (`CR` + 13 digits + `-` + check digit) on the request side. DHA accepts any string and creates authorizations against it (seen on UAT with HMIS-internal patient numbers). Response-side values that do not match map to `None` instead of raising.

## [0.1.6] — 2026-09-20
### Fixed
- `consent.list(patient)` now filters by beneficiary locally: DHA ignores `beneficiary_code` and returns the whole facility's authorizations (observed on UAT). Without this, clearing a patient's pending authorizations could have rejected another patient's.
### Added
- `AuthorizationStatus.AUTHORIZED_PENDING_VISIT` (observed).

## [0.1.5] — 2026-09-20
### Added
- Facility identification per DHA (`X-Facility-Id` + `X-Facility-Id-Type`): `facility_scope()` context manager,
  `activate_facility()` / `clear_facility()` for web-framework dependencies, `current_facility()`, and a static
  default via `SHASettings(facility=…)` / `SHA_FACILITY_ID`. Both headers or neither; per-context, so a shared
  client serves concurrent facilities safely.

## [0.1.4] — 2026-09-20
### Added
- `sha.auth.token()` → `BearerToken` (`as_dict()` mirrors `POST /tenants/token` exactly) for callers that must reach the HIE directly.

## [0.1.3] — 2026-09-20
### Added
- `sha.auth.identity()` / `sha.auth.check()` — credential health and the facility/tenant the token represents, without exposing the token.

## [0.1.2] — 2026-09-20

First public release. 49/49 published eClaims endpoints. Live-verified on DHA UAT through visit → diagnosis → line →
preview; `submit` verified up to the doctor-attachment rule (needs an HWR-registered practitioner). Pre-auth nested
request arrays remain unverified (docs/api/WORKFLOWS.md Q3). API is 0.x: expect breaking changes before 1.0.
### Added
- `consent.send_otp()` (`POST /claims/otp`), `consent.list(patient)`, `session.add_doctor()`; `submit()` takes `discharge_reason` + discharge `otp` (all required by UAT, none documented). `discharge()` now takes a tz-aware `discharged_at`.
- Wire models treat `null` as absent. `ClaimWorkflowState` / `AuthorizationStatus` populated from live observations.
- `on_event` hook on `AsyncSHAClient`: one `SDKEvent` per HTTP attempt (operation, status, duration, attempt, trace_id, redacted consent token, error). Emit-only.
- `VirtualClaim.submission_blockers()` — pure pre-submit check over the server's preview snapshot.
- `.github/workflows/live.yml` — scheduled UAT smoke run.
- `docs/GUIDE.md` — consumer guide: every method with parameters, wire call and result fields; recipes; gotchas; generated appendix.
- Project skeleton, quality gates (ruff, mypy strict, import-linter, pytest ≥ 90 % coverage), CI.
- Endpoint reference and workflow documentation generated from the DHA AfyaConnect portal, including the portal's example request/response JSON for every endpoint.
- `Invoice` (with `lines`) on `VirtualClaim`; typed `PayerClaimRecord` (`workflow_state`, `tracking_number`, `proposed_value`, …).
- `AsyncSHAClient` with OAuth2 client-credentials auth (cached, single-flight refresh, 401 replay), idempotent-only retries with jittered backoff, typed error translation (incl. `trace_id`).
- `sha.eligibility.check()` — `GET /patients/eligibility` mapped to an `Eligibility` read model; verified against DHA UAT.
- `sha.eligibility.benefits/sub_benefits/interventions()` — benefit hierarchy with tariffs and preauth flags; `InterventionCoverage.service_type_for_authorization` encodes the CAPITATION rule observed on UAT.
- `sha.consent.authorize/get/reject()` — two-step OTP consent (authorize sends the OTP); verified live incl. reject.
- `sha.claims.open_visit()` — opens the virtual claim with `Otp`, `BiometricGuid` or `MatchId` proof; returns `VirtualClaim` with a redacted `ConsentToken`.
- `ClaimSession` (from `sha.claims.open_visit()` or `sha.claims.resume(token)`): add/retire/restore interventions, add/remove diagnoses, add/remove/edit billing lines, attach/remove documents, `preview`, `submit` (attempted once; ambiguity → `SubmissionOutcomeUnknownError`), `close`, `payer_status`. 15 endpoints, contract-tested against the published spec.
- Pre-authorisation on `ClaimSession`: `request_preauth`, `preauths`, `remove_preauth_diagnosis`, `remove_preauth_doctor`, `cancel_preauth`, `request_doctor_consent`. Nested array encoding follows the API's own field vocabulary and is isolated in one function pending UAT confirmation.
- Inpatient discharge (`send_discharge_otp`, `discharge`), `add_next_of_kin`, `resubmit_lines` on `ClaimSession`.
- ePrescriptions on `ClaimSession`: `prescribe` (`MedicationOrder` items), `prescription`, `dispense` (`DispensedProduct`), `remove_prescription_doctor`. Request bodies asserted against the portal's published item shapes.
- Emergency: `sha.emergency.open_case()` (identified or unidentified casualty) → `ClaimSession`; `sha.emergency.protocols()`; on the session `add_protocol`, `add_emergency_doctor`, `remove_emergency_doctor`, `open_emt_claim`.
- `ClaimGateways` bundle: `ClaimSession` takes one gateway set instead of a growing argument list.
- `switch_intervention` on `ClaimSession`; `sha.eligibility.utilization / pomsf_balances / bed_occupancy`; `sha.files.upload / download_link`. All 49 published endpoints now have a request builder, guarded by a test.
- Error translation unwraps upstream JSON blobs in `error`, `details[]`, and trailing JSON in `message`.
- Domain value objects: identifiers (redacted `ConsentToken`), ICD/intervention codes, `Money`, documented enums, lenient server-status enums.
