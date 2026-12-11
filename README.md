# sha-claim

Python SDK for **Social Health Authority (SHA, Kenya)** claims through the Digital Health Agency's
**AfyaConnect HIE eClaims API**, and companion SDK for **Smart Applications Group** biometric smart-card
claims (`smart_access`). Async-first, typed, framework-free — `httpx` and `pydantic`, nothing else.

```bash
pip install sha-claim
```

> **Status: `0.1.62`, production-proven.** Implements all published endpoints across the DHA AfyaConnect
> HIE eClaims API, Shared Health Record (SHR), Callbacks, Minors Biometrics, and Smart Access private
> health claims. In production across outpatient clinics and tertiary hospitals in Kenya.
> See [CHANGELOG.md](CHANGELOG.md) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

**This file is the whole guide** — every method, its parameters, the HTTP call it makes, the object it
returns, end-to-end recipes, and the gotchas that cost us days. Written for a developer who has never
touched SHA, the DHA API or this SDK: read §1–§4 once, then come back to the rest as reference.

**Contents**

1. [What you are talking to](#1-what-you-are-talking-to)
2. [Install and configure](#2-install-and-configure)
3. [The client](#3-the-client)
4. [Errors](#4-errors)
5. [The types you pass around](#5-the-types-you-pass-around)
6. [`sha.eligibility` — who is covered, for what](#6-shaeligibility) · [`sha.registries`](#64-sharegistries--who-is-this-person)
7. [`sha.consent` — patient consent (OTP, Biometrics, Fallbacks)](#7-shaconsent)
   - [7.4 `sha.biometrics` — Minors fingerprint consent](#74-shabiometrics--fingerprint-consent-for-minors)
8. [`sha.claims` — opening, resuming, and elective pre-authorisation](#8-shaclaims)
9. [`ClaimSession` — everything you do to one claim](#9-claimsession)
   - [9.1 Interventions & Per-Diem ICU/HDU/NICU](#91-interventions)
   - [9.3 Billing lines & Resubmissions](#93-billing-lines)
   - [9.5 Lifecycle & Biometric submit](#95-lifecycle)
   - [9.6 Inpatient discharge (submit)](#96-inpatient-discharge-and-next-of-kin)
   - [9.7 Pre-authorisation (11 statuses & elective workflows)](#97-pre-authorisation)
10. [`sha.emergency` — emergency cases & EMT](#10-shaemergency)
11. [`sha.shr` — Shared Health Record & Referrals](#11-shashr--shared-health-record)
12. [`sha.callbacks` — webhook management](#12-shacallbacks--webhook-management)
13. [`sha.facilities` & `sha.health_workers`](#13-shafacilities-and-shahealth_workers)
14. [`sha.files` — standalone uploads](#14-shafiles)
15. [`smart_access` — Smart Applications Group SDK](#15-smart_access--smart-applications-group-sdk)
16. [End-to-end recipes](#16-end-to-end-recipes)
17. [Testing code that uses the SDK](#17-testing-code-that-uses-the-sdk)
18. [Gotchas (hard-won production rules)](#18-gotchas)
19. [Appendix — every result object, field by field](#19-appendix--result-objects)

Beyond this file: [ARCHITECTURE](docs/ARCHITECTURE.md) (how the SDK is built and why),
[WORKFLOWS](docs/api/WORKFLOWS.md) (how calls chain together in production),
[api/](docs/api/README.md) (endpoint reference generated from official portal),
[NACARE_INTEGRATION](docs/NACARE_INTEGRATION.md), [CERTIFICATION](docs/CERTIFICATION.md),
[RELEASING](docs/RELEASING.md), [CHANGELOG](CHANGELOG.md).

---

## 1. What you are talking to

**SHA** (Social Health Authority) is Kenya's public health insurer. Facilities get paid by submitting
**claims** to SHA through the Digital Health Agency's **AfyaConnect HIE eClaims API**. This SDK is a
typed Python wrapper around that API.

Four ideas explain almost everything:

| Idea | What it means for you |
|---|---|
| **The claim lives on the server.** | You don't build a claim locally and post it. You *open* one on the server, then add things to it call by call, then *submit* it. |
| **`consent_token` is the handle.** | Opening a claim returns a token. Every later call about that claim needs it. The SDK hides this inside a `ClaimSession` object. Treat the token like a password: it lets anyone bill against that patient's visit. |
| **Consent is a two-step OTP dance.** | `authorize` sends the patient an SMS code; `open_visit` consumes it. Without the code, no claim. |
| **Interventions are the unit of everything.** | An intervention code (e.g. `SHA-12-001` Consultation) is what you authorise, bill against, attach documents to, and pre-authorise. |

Two environments exist: **UAT** (`https://ilm-dev.dha.go.ke/uat-middleware`, test data) and
**production** (URL supplied by DHA at onboarding). Your credentials usually decide which facility you are —
the facility code is embedded in the access token. A credential that covers several facilities sends the code per
request instead; see *Facility scoping* in §3.

---

## 2. Install and configure

```bash
pip install sha-claim
```

Requires Python 3.11+. Runtime dependencies: `httpx`, `pydantic` — nothing else.

Configuration is read from environment variables:

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `SHA_CLIENT_ID` | yes | — | OAuth2 client id from DHA onboarding |
| `SHA_CLIENT_SECRET` | yes | — | OAuth2 client secret |
| `SHA_ENVIRONMENT` | no | `uat` | `uat` or `production` |
| `SHA_BASE_URL` | no | per `SHA_ENVIRONMENT` | Override the base URL (no trailing `/api/v1`). Defaults: UAT `https://ilm-dev.dha.go.ke/uat-middleware`, production `https://ilm-hie.dha.go.ke/middleware` |
| `SHA_CONNECT_TIMEOUT` | no | `5` | seconds |
| `SHA_READ_TIMEOUT` | no | `30` | seconds |
| `SHA_UPLOAD_TIMEOUT` | no | `120` | seconds, for multipart uploads |
| `SHA_FACILITY_ID` | no | — | static `X-Facility-Id` for single-facility deployments (see *Facility scoping* in §3) |
| `SHA_FACILITY_ID_TYPE` | no | `fr-code` | `X-Facility-Id-Type` |

Missing or invalid settings raise `ConfigurationError` **when you create the client**, not later.

If you prefer code over env vars:

```python
from sha_claim import SHASettings, Environment, Timeouts

settings = SHASettings(
    client_id="…",
    client_secret="…",
    base_url="https://ilm-dev.dha.go.ke/uat-middleware",
    environment=Environment.UAT,
    timeouts=Timeouts(connect=5, read=30, upload=120),
)
```

---

## 3. The client

Everything starts from `AsyncSHAClient`. It is **async**: every call is `await`ed and you run it
inside an event loop (`asyncio.run(...)`, or your FastAPI/Django-async handler).

```python
import asyncio
from sha_claim import AsyncSHAClient, IdentificationType


async def main() -> None:
    async with AsyncSHAClient.from_env() as sha:  # reads SHA_* env vars
        e = await sha.eligibility.check("12345678", IdentificationType.NATIONAL_ID)
        print(e.full_name, e.member_found)


asyncio.run(main())
```

`async with … as sha:` opens the HTTP connection pool and closes it at the end. Reuse one client
for many calls; don't create one per request. Tokens are fetched on first use, cached, and refreshed
automatically (single-flight: 100 concurrent callers trigger one refresh).

The client exposes twelve **resources**:

| Attribute | What it's for | Section |
|---|---|---|
| `sha.auth` | Which facility am I? Is the credential working? | below |
| `sha.eligibility` | Is this person covered? For which benefits/interventions? Balances & POMSF. | §6 |
| `sha.registries` | Turn an identity document into a CR number; can this member receive an OTP? | §6.4 |
| `sha.consent` | Send the OTP; inspect/reject an authorization; OTP whitelists & biometric failure fallbacks | §7 |
| `sha.biometrics` | Child / minor fingerprint enrollment, verification, and desktop matching station | §7.4 |
| `sha.claims` | Open a claim (→ `ClaimSession`), resume from token, or pre-authorise before visit | §8 |
| `sha.emergency` | Open an emergency case (→ `ClaimSession`); emergency protocols; EMT ambulance claims | §10 |
| `sha.shr` | Shared Health Record (SHR): patient consent, open visits, clinical bundles, referral inbox/outbox | §11 |
| `sha.callbacks` | Manage facility webhook endpoints and operation event listeners | §12 |
| `sha.facilities` | Search the national Facility Registry by name or Master Facility List FR code | §13 |
| `sha.health_workers` | Query the Health Worker Registry (HWR) for registered doctors and clinicians | §13 |
| `sha.files` | Standalone binary uploads / pre-signed download links (`FileId`) | §14 |

**`sha.auth`** is plumbing you rarely touch — the SDK authenticates on its own — but three calls are
useful:

| Method | Returns |
|---|---|
| `identity()` | `Identity` — `facility`, `facility_id_type`, `tenant_id`, `tenant_name`, `issuer`, `client_id`, `issued_at`, `expires_at`, `seconds_remaining` *(prop)*. Read off the cached token; **never** returns the token itself. |
| `check()` | `True` if a token can be obtained, else raises. A readiness probe. |
| `token()` | `BearerToken` — `access_token`, `expires_in`, `token_type`. For code that must call the HIE directly (legacy paths, bots). Prefer the SDK's own methods: they never need it. |

```python
me = await sha.auth.identity()
print(me.facility, me.tenant_name)  # "which facility am I", without parsing a JWT yourself
```

Constructor options, all optional (used mainly in tests):

```python
AsyncSHAClient(settings, transport=…, tokens=…, clock=…, retry=RetryPolicy(max_attempts=3), http=httpx.AsyncClient())
```

**Observability.** Pass `on_event=` a callable and the SDK calls it once per HTTP attempt with an
`SDKEvent` — `operation`, `status`, `duration_ms`, `attempt`, `trace_id`, redacted `consent_token`,
`error`. The SDK **stores nothing**; your callback is where audit logging, metrics and alerting live.
A hook that raises is logged and ignored — it can never break a claim call.

```python
def audit(e: SDKEvent) -> None:
    db.insert(
        "sha_events",
        operation=e.operation,
        status=e.status,
        trace_id=e.trace_id,
        duration_ms=e.duration_ms,
        token=e.consent_token,
        at=e.occurred_at,
    )
    if not e.ok:
        metrics.increment("sha.errors", tags={"op": e.operation, "status": e.status})


async with AsyncSHAClient.from_env(on_event=audit) as sha:
    ...
```

**Facility scoping.** DHA scopes claims/preauth/patient calls to one facility
([docs](https://hie-docs.dha.go.ke/docs/authentication/process/facility-identification)). A facility-specific
credential needs nothing: its token carries `facility_id`. A multi-facility integration sends
`X-Facility-Id` + `X-Facility-Id-Type` on every request; the SDK does that for you:

```python
with facility_scope("FID-47-115307-8"):  # everything inside is scoped; safe under concurrency
    await sha.eligibility.check(...)
# or, in a per-request web dependency: activate_facility(code) … clear_facility()
# or, one facility for the whole process: SHA_FACILITY_ID=FID-… / SHASettings(facility=...)
```
Headers override the token claim. The SDK never sends one header without the other.

**Retries.** Reads (`GET`, and `preview`) are retried up to 3 times with jittered backoff on
network errors and 408/429/502/503/504. Writes are **never** retried automatically. A `401` triggers
one token refresh and one replay.

---

## 4. Errors

Every exception the SDK raises is a subclass of `sha_claim.SHAClaimError`. Catch that if you don't
care which; catch specific ones when you do.

| Exception | When | Useful attributes |
|---|---|---|
| `ConfigurationError` | bad/missing settings | — |
| `RequestValidationError` | the SDK refused to send because the request is certainly wrong (empty list, negative price, bad ICD format…) | `.violations` → list of `Violation(field, message)` |
| `BadRequestError` | server said 400 — usually a business rule ("intervention X not supported for OUTPATIENT") | `.status`, `.error`, `.trace_id` |
| `AuthenticationError` | token could not be obtained, or 401 even after a refresh | `.trace_id` |
| `PermissionDeniedError` | 403 | `.trace_id` |
| `NotFoundError` | 404 | `.trace_id` |
| `ServerError` | any other 4xx | `.status`, `.trace_id` |
| `RateLimitedError` | 429 | `.retry_after` (seconds, may be `None`) |
| `TransportError` | network failure / timeout / 5xx after retries | `.trace_id` |
| `SubmissionOutcomeUnknownError` | `submit` was sent but we never got an answer — **see §9 lifecycle** | `.trace_id` |
| `UnexpectedResponseError` | the server answered with a shape we don't understand | — |

`trace_id` is the server's own correlation id. **Quote it when you raise a ticket with DHA.**

```python
from sha_claim import BadRequestError, RequestValidationError, SHAClaimError

try:
    auth = await sha.consent.authorize(patient, ServiceType.OUTPATIENT, ["SHA-12-001"])
except RequestValidationError as e:  # nothing was sent
    for v in e.violations:
        print(v.field, v.message)
except BadRequestError as e:  # server refused
    log.warning("SHA rejected: %s (trace %s)", e, e.trace_id)
except SHAClaimError:  # anything else from the SDK
    raise
```

Server messages are unwrapped for you: the API sometimes nests JSON inside strings
(`{"error":"{\"error\":\"Kindly note…\"}"}`); `str(exc)` gives you the human sentence.

---

## 5. The types you pass around

The SDK uses small typed values instead of bare strings so mistakes fail early and loudly.
**Almost every method also accepts a plain `str`** and converts it for you — the types below are
what you get *back*, and what you use when you want the validation up front.

### Identifiers

| Type | What it is | Notes |
|---|---|---|
| `PatientId` | the beneficiary's **CR number** (e.g. `CR7678914660684-5`) | comes from `eligibility.check(...).patient_id`; this is `patient_id` everywhere in the API |
| `ConsentToken` | the claim handle returned by `open_visit` | `repr`/`str` are **redacted** (`CR76…G6`); use `.value` when you must persist it |
| `ClaimGuid`, `LineGuid`, `AttachmentId`, `FileId`, `InvoiceNumber`, `FacilityCode` | server ids / your invoice number | non-empty, whitespace-trimmed |

All raise `ValueError` if empty.

### Codes

| Type | Format | Example |
|---|---|---|
| `InterventionCode` | SHA intervention, upper-cased for you | `InterventionCode("sha-12-001")` → `SHA-12-001` |
| `Icd11Code` | ICD-11 / ICD-10 stem, upper-cased, validated | `"1A00"`, `"BA00.1"`, `"J18.9"` ok; `"malaria"` → `ValueError` |
| `SchemeCode`, `ProtocolCode` | as given by SHA | `"UHC"`, `"EP-1"` |

### Money

```python
from sha_claim import Money

Money.kes("1500")  # KES 1,500.00
Money.kes("1500.505")  # → 1500.51 (half-up to cents)
Money.kes(1500) * 2  # KES 3,000.00
Money(1500.0)  # TypeError — floats are refused on purpose; pass str/int/Decimal
```

### Consent proof

`Otp("123456")` (digits only, redacted in repr), `BiometricGuid("…")`, `MatchId("…")`.
`open_visit` accepts any of the three as `proof`.

### Practitioners

```python
from sha_claim import PractitionerRef, RegulationBody, IdentificationType

PractitionerRef.registered("A1234", RegulationBody.KMPDC)  # by registration number (usual)
PractitionerRef("12345678", IdentificationType.NATIONAL_ID, RegulationBody.NCK)  # by national ID
```
`RegulationBody`: `KMPDC` (doctors), `COC` (clinical officers), `NCK` (nurses).

### Attachments

```python
from sha_claim import Attachment, DocumentType

Attachment.from_path("discharge.pdf", DocumentType.DISCHARGE_SUMMARY)  # reads the file, guesses content type
Attachment("inv.pdf", pdf_bytes, DocumentType.INVOICE, "application/pdf")
```
Empty content or > 10 MB → `ValueError`. `DocumentType` has 31 values (`INVOICE`, `LAB_RESULTS`,
`DISCHARGE_SUMMARY`, `PREAUTH_FORM`, `PRESCRIPTION`, `CT_SCAN`, … see appendix).

### Enums you will pass

| Enum | Values |
|---|---|
| `ServiceType` | `CAPITATION`, `OUTPATIENT`, `INPATIENT`, `EMERGENCY` |
| `IdentificationType` | `NATIONAL_ID` ("National ID"), `ALIEN_ID`, `REFUGEE_ID`, `REGISTRATION_NUMBER` (practitioners only) |
| `CancelReason` | `WRONG_PATIENT`, `NO_SERVICE_GIVEN`, `WRONG_BENEFIT`, `EXPIRED_VISIT`, `EXHAUSTED_BENEFIT`, `TIME_BARRED`, `OTHER_REASONS` |
| `DischargeReason` | `RECOVERED`, `REFERRED`, `DECEASED`, `ABSCONDED`, `OTHER` |
| `NextOfKinIdType` | `NATIONAL_ID`, `CLIENT_REGISTRY_ID`, `BIRTH_NOTIFICATION`, `BIRTH_CERTIFICATE`, `ALIEN_ID`, `REFUGEE_ID`, `MANDATE_NUMBER`, `TEMPORARY_ID` |
| `BroughtBy` | `RELATIVE`, `UNKNOWN`, `SAMARITAN`, `PARAMEDICS` |
| `ModeOfArrival` | `AMBULANCE`, `WALK_IN`, `OTHER` |
| `DoctorConsentRequestType` | `PREAUTH_DOCTOR_APPROVAL`, `EMERGENCY_CLAIM_DOCTOR_APPROVAL`, `PRESCRIPTION` |

### Enums you will read (lenient)

`PaymentMechanism`, `AuthorizationStatus`, `EligibilityStatus`, `CoverageStatus` come *from the
server*. Their vocabularies aren't fully documented, so an unknown value does **not** crash: you get a
member whose `.is_known` is `False` and whose value is the raw string. Compare with `==`.

### `extra`

Every result object has an `extra` dict holding server fields the SDK hasn't modelled yet. It's a
read-only escape hatch — log it, don't build logic on it.

---

## 6. `sha.eligibility`

All reads. Safe to call any time; retried automatically on transient failures.

### `check(identification_number, identification_type) → Eligibility`

**Start here for every patient.** Turns an ID document into the CR number you need everywhere else,
and tells you whether they're covered.

| Param | Type | Notes |
|---|---|---|
| `identification_number` | `str` | e.g. national ID number |
| `identification_type` | `IdentificationType` | `NATIONAL_ID`, `ALIEN_ID`, `REFUGEE_ID` (not `REGISTRATION_NUMBER` — that's for doctors) |

Sends `GET /patients/eligibility?identification_number=…&identification_type=National ID`.

Returns **`Eligibility`**:

| Field | Type | Meaning |
|---|---|---|
| `patient_id` | `PatientId \| None` | **the CR number** — keep it |
| `full_name` | `str` | |
| `status` / `status_description` | `EligibilityStatus \| None` / `str` | `"10"` = member found; UAT returns `"00"` "Member Not found!" for unknown IDs |
| `schemes` | `tuple[Scheme, …]` | e.g. UHC; each has `coverage.status`, `policy_period` |
| `date_of_birth`, `gender`, `age`, `is_alive` | | may be empty on UAT |
| `whitelisted_for_otp`, `facility_biometrics_enforced` | `bool` | |
| `member_found` *(property)* | `bool` | status is "member found" **and** a CR number came back |
| `is_covered_on(day)` | `bool` | member found and at least one scheme is active on that date |
| `active_schemes_on(day)` | `tuple[Scheme, …]` | |

```python
e = await sha.eligibility.check("00000000", IdentificationType.NATIONAL_ID)  # UAT synthetic member
if not e.is_covered_on(date.today()):
    raise Exception(f"not covered: {e.status_description}")
patient = e.patient_id
```

### `benefits(patient) → tuple[BenefitPackage, …]`

Top-level packages the patient can use. `GET /patients/benefits?patient_id=…`.
Each `BenefitPackage`: `code` (`SHA-12`), `name` (`Outpatient Services`).

### `sub_benefits(patient) → tuple[SubBenefit, …]`

`GET /patients/sub-benefits?patient_id=…`. Each `SubBenefit`: `code` (`SHA-12-SC-01`), `name`,
`parent_code` (`SHA-12`), `access_point` (`OP`, `IP`, `OP and IP`).

### `interventions(patient, sub_benefit_code) → tuple[InterventionCoverage, …]`

**The billable things** under a sub-benefit, with tariffs and rules.
`GET /patients/benefits/interventions?patient_id=…&sub_benefit_code=…`.

| Field | Meaning |
|---|---|
| `code` | `InterventionCode` — what you authorise and bill |
| `name` | `Consultation`, `Cesarean Section`, … |
| `payment_mechanism` | `CAPITATION`, `CASE BASED`, `FEE FOR SERVICE` (lenient) |
| `needs_preauth` | must file a pre-auth (§9) before billing |
| `needs_doctor_authorization` | needs a doctor's sign-off |
| `access_point` | `OP` / `IP` |
| `overall_tariff` | `Money \| None` — `0` for capitation |
| `applicable_schemes` | e.g. `("UHC",)` |
| `service_type_for_authorization` *(property)* | **use this** as `service_type` when authorising — see gotcha in §14 |

```python
coverage = await sha.eligibility.interventions(patient, "SHA-12-SC-01")
consultation = next(c for c in coverage if c.name == "Consultation")
consultation.service_type_for_authorization  # ServiceType.CAPITATION on UAT
```

### `utilization(patient, intervention) → UtilizationBalance`

Remaining limits for one intervention. `GET /patients/benefits/utilization`. Fields:
`individual_max`, `individual_utilised`, `household_max`, `household_utilised`, `available_amount`,
`eligible`, `funds` (per-fund limits), `individual_remaining` *(property)*.
*On UAT this endpoint returned an upstream 400 in Sept 2026; expect `BadRequestError`.*

### `pomsf_balances(patient, policy_year=None, *, principal_member_number=None) → PomsfBalance`

Public Officers Medical Scheme Fund (civil servants). Typed balance view returning **`PomsfBalance`**:
`patient_cr`, `policy_year`, `principal_member_number`, `policies` (tuple of `PomsfPolicy`: `policy_number`,
`member_number`, `status`), `family_members` (tuple of `PomsfFamilyMember`), and `benefits` (tuple of
`PomsfBenefit`: `code`, `name`, `limit`, `utilized`, `available`, `is_exhausted`).

Use `policy_year_for(target_date)` to compute the scheme financial year automatically (runs July 1 to June 30).
For raw dictionary access to unmodelled server keys, call `sha.eligibility.pomsf_balances_raw(...)`.

### `bed_occupancy(facility) → BedOccupancy`

`GET /facilities/{code}/beds/occupancy`. Fields: `facility_name`, `level`, `total_beds`,
`total_inpatient_visits`, `normal_beds`, `icu_beds`, `hdu_beds`, `dialysis_beds`, `baby_cots`,
`occupancy_rate` *(property, `None` if no beds)*. Needs auth on UAT despite the docs.

### 6.4 `sha.registries` — who is this person?

`sha.eligibility` answers *what is this member entitled to*; the Client Registry answers *who are they*
and *can we reach them*. Worth calling **before** consent: SHA sends the visit OTP only to a confirmed,
active phone contact, and a member with none cannot consent by OTP at all — so this turns a failed
authorize into a question you asked first.

| Method | Sends | Returns |
|---|---|---|
| `find_patient(identification_number, identification_type=NATIONAL_ID)` | `GET /patients` | `PatientRecord \| None` — **`None`**, not an exception, when the registry holds nobody with that document |
| `contacts(patient)` | `GET /patients/contacts` | `tuple[PatientContact, …]` — empty means the OTP path is closed for this member |
| `can_consent_by_otp(patient)` | as above | `bool` — any confirmed, active phone on record |

**`PatientRecord`**: `patient_id` (`PatientId | None`), `first_name`, `middle_name`, `last_name`,
`full_name` *(prop)*, `gender`, `date_of_birth`, `identification_type`, `identification_number`, `phone`,
`citizenship`, `county`, `sub_county`, `ward`, `other_identifications`, `dependant_ids`.

**`PatientContact`**: `contact_id`, `value`, `contact_type`, `is_confirmed`, `is_active`, `is_main`,
`next_of_kin_full_name`, `can_receive_otp` *(prop)*.

```python
record = await sha.registries.find_patient("12345678", IdentificationType.NATIONAL_ID)
if record is None:
    return "not in the Client Registry"  # not an error — just nobody with that document
if not await sha.registries.can_consent_by_otp(record.patient_id):
    return "no confirmed phone on record — this member cannot consent by OTP"
```

> UAT answers a document it does not hold with `400 "zero results found in client registry"` rather than
> a 404. `find_patient` folds that into `None`, so a registry outage still raises and is never mistaken
> for an unknown patient.

---

## 7. `sha.consent`

> **Which consent path?**
> - **OTP (common):** `send_otp` → patient reads the code → `claims.open_visit(..., Otp(code))`. Do **not** call `authorize` first.
> - **Adult Biometrics (eKYC):** `authorize` or `authorize_biometric` → patient verifies on reader → `open_visit(..., BiometricGuid(auth.guid))`.
> - **Child Biometrics (Minors):** Children cannot use eKYC (no national ID). Use `sha.biometrics` (§7.4) → `open_visit(..., match.proof())`.
>
> A `PENDING` authorization left behind by the biometric path **blocks** the OTP path. Use `list` + `reject` to clear it.

### `send_otp(patient, interventions) → str`

`POST /claims/otp` `{patient_id, intervention_codes}`. Sends the visit OTP to the beneficiary's registered
phone; returns the server message. (On UAT the message contains the OTP itself — sandbox only.)

### `list(patient) → tuple[Authorization, …]`

`GET /claims/authorizations?beneficiary_code=…`. Every authorization the beneficiary has at your facility,
newest first, with `status` ∈ `PENDING | AUTHORIZED | SUBMITTED_CLAIM | CLOSED | REJECTED`. Undocumented but live.

### `authorize(patient, service_type, interventions, otp=None) → Authorization`

**Biometric path.** Creates a *pending* authorization to be verified on a biometric device. If the patient
already has an open visit, UAT returns that `AUTHORIZED` record instead.

| Param | Type | Notes |
|---|---|---|
| `patient` | `PatientId \| str` | CR number |
| `service_type` | `ServiceType` | use `InterventionCoverage.service_type_for_authorization` |
| `interventions` | list of `InterventionCode \| str` | at least one; duplicates removed |
| `otp` | `Otp \| None` | leave `None` — the server generates and sends it |

Sends `POST /claims/authorize` with `{"patient_id", "service_type", "interventions": [...]}` (+ `"otp"` if given).

Returns **`Authorization`**: `guid`, `token`, `auth_code`, `status` (`PENDING`), `label`
(`UNAUTHORIZED` until verified), `is_open`, `benefit_type`, `beneficiary`, `beneficiary_name`,
`provider_fid`, `interventions` (each with `needs_preauth`), `expiry`, `is_pending` *(prop)*,
`is_rejected` *(prop)*, `needs_preauth` *(prop, any intervention)*, `as_biometric_proof()` → `BiometricGuid(guid)`.

### `authorize_biometric(patient, service_type, interventions, *, context=None) → Authorization`

Explicit helper for biometric authorization workflows, supporting optional `BiometricContext(work_station_id, device_id)`.

### Biometric Failure & `BIOMETRICS_NOT_FOUND_OTP_ALLOWED`

When eCitizen holds fingerprints for a patient that it cannot match, DHA rejects the authorization with
reason code `BIOMETRICS_NOT_FOUND_OTP_ALLOWED`.

- `auth.is_rejected`: Terminal verdict — **stop polling immediately**. Never retry biometrics for this patient on this visit.
- `auth.otp_allowed_after_biometrics_not_found`: `True` when DHA grants an emergency OTP fallback window.
- `auth.otp_allowed_until`: Formatted date/time until which OTP fallback is permitted (usually 24–48 hours), even at facilities with enforced biometrics!
- **Remedy**: When `auth.otp_allowed_after_biometrics_not_found` is `True`, immediately switch to `sha.consent.send_otp()` and open the visit via `Otp`.

### `request_otp_whitelist(patient, *, biometric_attempts, reason, attachments) → Mapping[str, Any]`

`POST /patients/otp-whitelists`. When biometric matching repeatedly fails and no automatic fallback is granted, submit an OTP whitelist request to SHA for manual review. `biometric_attempts` is mandatory. Query verdict via `sha.consent.otp_whitelist(patient)`.

### `get(token, guid, patient=None) → Authorization | None`

Re-read an authorization. `GET /claims/authorizations?token=…&guid=…[&beneficiary_code=…]`.
Safely matches by `guid` and `token` case-insensitively, preventing collisions when a patient has multiple authorizations.

### `reject(token) → None`

Close a pending authorization you won't use. `POST /claims/authorizations/{token}/reject`.

---

### 7.4 `sha.biometrics` — Fingerprint consent for minors

**This is the only consent route a child has.** Adult eKYC resolves the member's National ID from the Client Registry; a minor has no national ID, so adult eKYC cannot verify a child. `sha.biometrics` drives a physical reader attached to a workstation.

Three of the five calls dispatch an action to the physical reader and return `202 Accepted` with a job/match id. **No verdict is in the response and none is polled for** — DHA delivers the verdict asynchronously to the facility's registered callback endpoint.

```python
from sha_claim import AsyncSHAClient, CaptureStation

async with AsyncSHAClient.from_env() as sha:
    station = CaptureStation(workstation_id="DESK-01", device_id="MORPHO-01")

    # 1. Check enrollment status (read-only, synchronous)
    status = await sha.biometrics.enrollment_status(child_cr)
    if status.needs_enrollment:
        # Enrol finger position 1 (right thumb, 1-10)
        job = await sha.biometrics.enrol(child_cr, position=1, station=station)
        # ...await callback confirming capture...
        # Second capture to verify the print:
        job = await sha.biometrics.verify(child_cr, position=1, station=station)

    # 2. Match child for visit (position=0 means any enrolled finger)
    attempt = await sha.biometrics.match(child_cr, station=station, position=0)
    # ...facility callback endpoint receives match verdict...

    # 3. Reconciliation read (call only once when callback arrives or deadline passes):
    result = await sha.biometrics.match_status(attempt.match_id)
    if result.is_matched:
        proof = result.proof()  # returns MatchId
        session = await sha.claims.open_visit(child_cr, service_type, codes, proof)
```

`CaptureStation` uses `workstation_id` (DHA eKYC uses `work_station_id`). The SDK separates these so neither sends mismatched fields.

---

## 8. `sha.claims`

### `open_visit(patient, service_type, interventions, proof) → ClaimSession`

**Step 2.** Verifies the OTP and opens the server-side virtual claim.

| Param | Type | Notes |
|---|---|---|
| `patient` | `PatientId \| str` | |
| `service_type` | `ServiceType` | same as you used in `authorize` |
| `interventions` | list of codes | |
| `proof` | `Otp` \| `BiometricGuid` \| `MatchId` | the code the patient read out, or a verified biometric GUID |

Sends `POST /claims/visit` with `{"patient_id", "service_type", "intervention_codes": [...]}` plus
exactly one of `"otp"` / `"auth_guid"` / `"match_id"`.

Returns a **`ClaimSession`** (§9). `session.consent_token` is the handle; `session.claim` is the
`VirtualClaim` snapshot the server returned.

Typical failures: `BadRequestError` *"OTP was not found for contact: +2547…"* (no pending
authorization / wrong code), *"Kindly ensure the biometrics visit has been successfully verified"*.

### `resume(consent_token) → ClaimSession`

Re-attach to a claim you opened earlier (e.g. token persisted in your DB). **No network call.**
`session.claim` is `None` until you `preview()`.

```python
session = sha.claims.resume(saved_token)
claim = await session.preview()
```

### `before_visit(authorization) → ClaimSession`

The pre-visit phase of an **elective** pre-authorisation: approve the operation before the patient
arrives. **No network call.**

`POST /preauths` takes a `consent_token`, and `POST /claims/authorize` issues one — there does not have
to be a visit behind it. That is how DHA's elective scenario works, and it is the half of the flow this
library previously said was impossible.

```python
auth = await sha.consent.authorize(patient, ServiceType.INPATIENT, [code], otp)
# auth.status is AUTHORIZED_PENDING_VISIT; auth.awaiting_elective_preauth is True

await sha.claims.before_visit(auth).request_preauth(code, ...)  # PENDING_DOCTOR_APPROVAL
#   doctor signs       → ACTIVE      (with the payer)
#   payer approves     → FINALISED   (a claim may now be created)
#   `sha.claims.before_visit(auth).preauths()` polls that, or `consent.get()` and read
#   `awaiting_elective_preauth`

# on the day — the SAME patient and the SAME intervention code, which is how SHA links the approval
session = await sha.claims.open_visit(patient, ServiceType.INPATIENT, [code], auth)
```

The returned session is for `request_preauth()` and `preauths()` only. There is no claim behind it, so
`add_line`, `preview`, `submit` and `discharge` are refused by SHA. If the doctor says they never got
the request, `session.request_doctor_consent(...)` resends it — SHA accepts that only while the pre-auth
is in `PENDING_DOCTOR_APPROVAL` or draft.

---

## 9. `ClaimSession`

One object = one server-side claim. Every method sends the session's `consent_token` for you.
Methods that return a `VirtualClaim` also refresh `session.claim`.

### 9.1 Interventions

| Method | Sends | Returns |
|---|---|---|
| `add_intervention(code)` | `POST /claims/interventions` `{consent_token, intervention_code}` | `ClaimIntervention` — `needs_preauth`, `preauth_exists`, `preauth_outstanding` *(prop)*, `applicable_document_types`, `required_preauth_document_types`, tariff |
| `retire_intervention(code)` | `POST /claims/interventions/retire` | `None` |
| `restore_intervention(code)` | `POST /claims/interventions/restore` | `None` |
| `switch_intervention(existing, new, *, retain_bill_items=True, bill_from=None, bill_to=None)` | `POST /claims/interventions/switch` | `None` |

**The bed rebate (`PER DIEM`).** Critical care is not billed by the item. ICU, HDU, NICU and the burns unit
(`SHA-03-*`) come back with `payment_mechanism == PaymentMechanism.PER_DIEM`: SHA pays a fixed amount for every
day of the stay and accrues it itself. None of this is in the portal spec — the fields exist with empty
descriptions — so read it off the intervention:

| Field / property | Type | What it is |
|---|---|---|
| `is_per_diem` *(prop)* | `bool` | this intervention is paid by the day, not the item |
| `accrued_per_diem_days` | `int` | days of stay SHA has accrued so far |
| `accrued_per_diem` | `Money \| None` | what those days have earned, as SHA computed it |
| `keph_level_tariff` | `Money \| None` | the daily rate **for your facility's KEPH level** (SHA spells it `kephLevelTarrif`) |
| `bill_from` / `bill_to` | `datetime \| None` | the window being accrued over |
| `per_diem_allowance` *(prop)* | `Money \| None` | **what SHA will pay for the stay so far** |

`per_diem_allowance` prefers SHA's own accrual, falls back to `keph_level_tariff × accrued_per_diem_days`, and
returns **`None` — never zero —** when it knows neither. That matters: on UAT every per-diem intervention returns
`overall_tariff` `0.00` because no rate is published for the facility's KEPH level, and a zero here would read as
"SHA pays nothing" and push a covered stay onto the patient. Treat `None` as *unknown*, and say so on screen.

```python
bed = next((i for i in claim.interventions if i.is_per_diem), None)
if bed:
    allowance = bed.per_diem_allowance  # Money | None
    if allowance is None:
        ui.warn(
            f"{bed.name}: {bed.accrued_per_diem_days} day(s) accrued, rate not published — confirm with SHA"
        )
    else:
        extras = claim.total_amount - allowance  # anything over the per diem is the patient's / an exclusion
```

> ⚠ **Rule:** SHA enforces **at most one claim line per diem** across the entire claim (*"Only one line per diem is allowed"*). Any extra bed days must be captured via the intervention's accrual and `per_diem_allowance` or adjusted on that single line; adding a second line under the same per diem code fails submission.

### 9.2 Diagnoses

| Method | Sends | Returns |
|---|---|---|
| `add_diagnosis(icd, intervention)` | `POST /claims/diagnoses` `{consent_token, icd_code, intervention_code}` | `ClaimDiagnosis` — `code`, `name`, `intervention_code`, `record_id`, `is_flagged`, `recorded_on` |
| `remove_diagnosis(icd, intervention)` | `PATCH /claims/diagnoses` | `None` |

`icd` is validated locally (`Icd11Code`), so a typo fails before any network call.

### 9.3 Billing lines

#### `add_line(intervention, unit_price, quantity=1, *, scheme_code=None, charge_date=None, diagnoses=(), service_name="", service_identifier="", practitioner=None, attachments=(), prescription_status=None, dispense_status=None) → ClaimLine`

| Param | Type | Notes |
|---|---|---|
| `intervention` | code | which intervention this line bills |
| `unit_price` | `Money` | **required, `Money` not a number** |
| `quantity` | `int \| Decimal` | > 0 |
| `scheme_code` | `SchemeCode \| str \| None` | e.g. `"UHC"` |
| `charge_date` | `date \| None` | |
| `diagnoses` | ICD codes | linked to this line |
| `service_name` | `str` | label for the line (DHA "Add New Line") |
| `service_identifier` | `str` | your own charge/order reference, for reconciliation |
| `practitioner` | `PractitionerRef \| None` | attending doctor — one per claim |
| `attachments` | `LineAttachment(document_title, Attachment)` … | files sent with the line ("Add Combined Billing Details") |
| `prescription_status` | `PrescriptionStatus \| None` | **required on PHC claims** — `ISSUED` / `NOT ISSUED` |
| `dispense_status` | `DispenseStatus \| None` | **required on PHC claims** — `ISSUED` / `NOT ISSUED` / `PARTIALLY ISSUED`. Send with `prescription_status` or not at all |

Sends `POST /claims/lines` as **multipart/form-data**: `consent_token, intervention_code,
unit_price ("1500.00"), quantity, [scheme_code], [charge_date], [diagnoses = JSON array],
[service_name], [service_identifier], [practitioner_identification_type/number, practitioner_regulation_body],
[prescription_status], [dispense_status],
[attachments = JSON array of {document_title, document_type, file_field_name}]` plus one binary part per
attachment named `attachment_0`, `attachment_1`, … (upload timeout applies when files are present).

Returns **`ClaimLine`**: `guid` (needed to remove/edit), `intervention_code`, `item_code`, `item_name`,
`quantity` (Decimal), `unit_price`, `total_amount`, `net_amount`, `copay`, `scheme_code`,
`charge_date`, `is_active`, `doctor_name`.

Plus, on lines read back from `preview()`, **how SHA splits the line** — computed by SHA, never sent by you:

| Field | Type | What it is |
|---|---|---|
| `rebate_amount` | `Money \| None` | what SHA rebates on this line (the wire still calls it `nhifRebateAmount`) |
| `sponsor_net` | `Money \| None` | the sponsor's share |
| `patient_net` | `Money \| None` | what is left to the patient |
| `benefit_exceeded` | `bool` | SHA flagged this line as taking the member past a UHC limit |

All four are `None`/`False` on the line `add_line` returns and populated once SHA has priced the claim, so read
them from `preview()`, not from the add call.

`RequestValidationError` if quantity ≤ 0 or price negative.

| Method | Sends | Returns |
|---|---|---|
| `remove_line(line_guid)` | `PATCH /claims/lines` `{consent_token, line_guid}` | `None` |
| `edit_line(line_guid, *, quantity=None, unit_price=None, scheme_code=None)` | `PATCH /claims/lines/edit` `{line_id, …changed fields}` — for after payer review | `ClaimLine` |
| `resubmit_lines()` | `POST /claims/lines/resubmit` `{consent_token}` — after `edit_line` | `LineResubmission` — `line`, `status`, `message`, `resubmitted_at`, `extra`, `acknowledged` |

When a claim line requires rework (following payer clarification or price adjustment), call `edit_line()` on the flagged lines, then `resubmit_lines()`. The returned `LineResubmission` object provides `.acknowledged` (`True` when accepted by DHA) and `.status` (typically `DRAFT_PROVIDER_RESUBMITTED`).

### 9.4 Attachments

| Method | Sends | Returns |
|---|---|---|
| `attach(attachment, intervention)` | `POST /claims/attachments` multipart: `consent_token, document_type, intervention_code, file_blob` (uses the upload timeout) | `ClaimAttachment` — `attachment_id`, `title`, `attachment_type`, `intervention_code` |
| `remove_attachment(attachment_id, intervention)` | `PATCH /claims/attachments` | `None` |

```python
await session.attach(Attachment.from_path("invoice.pdf", DocumentType.INVOICE), "SHA-12-001")
```

### 9.5 Lifecycle

#### `preview() → VirtualClaim`
`POST /claims/preview` `{consent_token}`. **The claim as the server sees it.** Safe to call any time
(it's retried like a read). Use it to check totals before submitting, and to resolve an ambiguous submit.

#### `VirtualClaim.submission_blockers() → tuple[Blocker, …]`
Pure check over the snapshot `preview()` returned — nothing is stored or fetched. Each `Blocker`
has `code`, `message`, `intervention`. Codes: `NO_BILLING_LINES`, `ZERO_TOTAL`, `NEGATIVE_TOTAL`,
`PREAUTH_OUTSTANDING`, `NO_DIAGNOSIS`, `MISSING_DOCUMENTS`, `NO_ACTIVE_INTERVENTIONS`. It is
conservative (it only interprets what the server said), so an empty tuple means *no known blocker*,
not a guarantee. Use it to disable the Submit button and tell the biller why.

```python
claim = await session.preview()
if blockers := claim.submission_blockers():
    for b in blockers:
        print(b)  # PREAUTH_OUTSTANDING [SHA-08-006]: intervention needs a pre-authorisation…
else:
    await session.submit("INV-1")
```

#### `add_doctor(practitioner) → str`
`POST /claims/doctors`. Attaches the attending practitioner; the registration is checked against the
Health Worker Registry. **Required before `submit`** (UAT: *"there is no doctor attached to the claim"*).

#### `submit(invoice_number=None, *, discharge_reason=None, otp=None, discharge_auth_guid="", reason_for_unknown_patient=None) → VirtualClaim`
`POST /claims/submit` `{consent_token, invoice_number, discharge_reason, [otp], [discharge_auth_guid], [reason_for_unknown_patient]}`.
**Final for OUTPATIENT / CAPITATION claims.** (For Inpatient claims, use `discharge()` — see §9.6.)

What UAT requires: a `discharge_reason`, a valid discharge consent (`otp` from `send_discharge_otp()` or `discharge_auth_guid` from biometric release), and an attending doctor attached to the claim. The server-assigned `invoice_number` is on the preview (`preview.invoice_number`).

The SDK sends submit **exactly once**. If the network drops or the server times out *after* the
request left, you get `SubmissionOutcomeUnknownError` — the SDK does not guess. Do this:

```python
try:
    claim = await session.submit("INV-2026-000123")
except SubmissionOutcomeUnknownError as e:
    log.warning("submit outcome unknown, trace %s", e.trace_id)
    claim = await session.preview()  # the server knows; ask it
    if claim.workflow_state not in SUBMITTED_STATES:  # your own mapping once you've seen real values
        claim = await session.submit("INV-2026-000123")
```

#### `close(reason, text) → VirtualClaim`
`POST /claims/close` `{consent_token, cancel_reason_type, cancel_reason_text}`. Abandon a claim that
will never be submitted. `reason` is a `CancelReason`; `text` must be non-empty.

#### `payer_status(provider_claim_no) → tuple[PayerClaimRecord, …]`
`GET /claims/preview/payer?guid=…&provider_claim_no=…` — how the **payer's** system sees the
submitted claim. Needs the claim GUID; if the session has no snapshot yet it calls `preview()` first.
Each `PayerClaimRecord`: `guid`, `provider_claim_no`, `tracking_number`, `workflow_state`,
`workflow_display_name`, `status` *(prop)*, `claim_type`, `is_inpatient`, `proposed_value`,
`proposed_value_less_copays`, `total_copay`, `member_name`, `scheme_name`, `created`.

### 9.6 Inpatient: discharge and next of kin

Every inpatient claim is submitted via `discharge()`. **Do not call `submit()` after `discharge()`.**

| Method | Sends | Returns |
|---|---|---|
| `add_next_of_kin(*, full_name, id_number, id_type, contact_value)` | `POST /patients/next-of-kin/contacts` — register who receives OTPs when the patient can't | `NextOfKinContact` — `guid`, `is_verified`, `is_confirmed`, `is_main_contact` |
| `send_discharge_otp(patient)` | `POST /claims/otp/discharge` `{consent_token, patient_id}` | `str` message |
| `discharge(*, reason, invoice_number, otp=None, discharge_auth_guid="", discharged_at=None, resubmission=False)` | `POST /claims/discharge` — **INPATIENT final submission**. Discharged at defaults to now, must be tz-aware | `VirtualClaim` |

> ⚠ **CRITICAL INPATIENT RULE:**
> `POST /claims/discharge` **is the final submit** for inpatient claims!
> **DO NOT call `submit()` after `discharge()`!** Calling `submit()` on an inpatient claim will be rejected by DHA with:
> `"claim of service type INPATIENT cannot be submitted, use appropriate route for the claim"`
>
> Pass either `otp` (from `send_discharge_otp()`) or `discharge_auth_guid` (from biometric capture).
>
> **Resubmission consent exemption:** When resubmitting an inpatient claim after line corrections (`session.resubmit_lines()`), set `resubmission=True`. Resubmission is exempt from requiring a new discharge OTP or biometric GUID.

### 9.7 Pre-authorisation

Needed when an intervention has `needs_preauth` (check `InterventionCoverage` or
`ClaimIntervention.preauth_outstanding`).

#### `request_preauth(intervention, *, service_start, service_end, items, diagnoses, doctors, notification_email, attachments=(), details=None) → Preauthorization`

| Param | Type | Notes |
|---|---|---|
| `intervention` | code | |
| `service_start`, `service_end` | `datetime` (tz-aware) | end ≥ start |
| `items` | `list[PreauthItem]` | ≥ 1; `PreauthItem(code, description, quantity, unit_price: Money)` |
| `diagnoses` | ICD codes | ≥ 1 |
| `doctors` | `list[PractitionerRef]` | |
| `notification_email` | `str` | valid email; DHA sends updates here |
| `attachments` | `list[Attachment]` | e.g. `PREAUTH_FORM` |
| `details` | `PreauthDetails \| None` | specialized details: `ImagingDetails`, `OncologyDetails`, `OpticalDetails`, `RenalDetails`, `SurgicalDetails`, or `NoDetails` |

Sends `POST /preauths` as multipart; `items/diagnoses/doctors/attachments` are JSON strings in form
fields and attachment bytes are extra file parts.

Returns **`Preauthorization`**: `guid`, `token`, `status`, `doctor_review_status`,
`needs_doctor_approval`, `doctor_approved`, `doctors_required`, `is_request_phase`,
`is_response_phase`, `total_estimated`, `interim_approved`, `final_approved`, `service_start/end`,
`countdown`, `awaiting_doctor` *(prop)*, `decided` *(prop)*, `is_approved` *(prop)*,
`needs_clarification` *(prop)*, `has_reached_payer` *(prop)*, `preauth_notes`.

`Preauthorization.status` is a `PreauthStatus` enum:
- **Facility Draft:** `DRAFT`, `PENDING_SUBMISSION`, `CANCELLED`
- **Doctor Approval:** `DOCTOR_REQUEST_SENT`, `PENDING_DOCTOR_APPROVAL`, `DOCTOR_REQUEST_FAILED`
- **Payer Review:** `ACTIVE`, `CLARIFICATION_AFTER_AUTOMATIC_CHECKS`
- **Final Decision:** `FINALISED` (approved), `REJECTED`, `REJECTED_AFTER_APPROVAL`

| Method | Sends | Returns |
|---|---|---|
| `preauths()` | `GET /preauths?consent_token=…` | `tuple[Preauthorization, …]` |
| `remove_preauth_diagnosis(icd, intervention)` | `DELETE /preauths/diagnoses/{icd}` | `Preauthorization` |
| `remove_preauth_doctor(intervention, registration_number)` | `DELETE /preauths/doctors` — only before submission | `None` |
| `cancel_preauth(intervention)` | `POST /preauths/cancel` | `Preauthorization` |
| `request_doctor_consent(intervention, practitioner, *, request_type=PREAUTH_DOCTOR_APPROVAL, service_type=None, emergency_claim_id=None)` | `POST /claims/doctor-consent` | `str` message |

### 9.8 ePrescriptions

#### `prescribe(intervention, items, *, prescriber=None) → Prescription`

`items` is a list of **`MedicationOrder`**:

| Field | Type | Notes |
|---|---|---|
| `generic_concept_code` | `str` | the medication's code |
| `dose_quantity` | `int \| Decimal` | > 0 |
| `dose_unit` | `str` | `TABLET`, `ML`, … |
| `frequency` | `int` | times per `period_unit`, > 0 |
| `period_unit` | `str` | `DAY`, … |
| `duration` | `int` | > 0 |
| `duration_unit` | `str` | `DAY`, `WEEK`, … |
| `start_date` | `date` | |
| `end_date` | `date \| None` | ≥ start |
| `patient_instruction`, `additional_instruction` | `str` | optional |
| `needs_refill`, `refill_count` | `bool`, `int` | refill_count > 0 when needs_refill |

Sends `POST /prescriptions` JSON `{consent_token, intervention_code, items: [...], [identification_number,
identification_type, regulation_body]}`. Field names match the portal's published example exactly.

Returns **`Prescription`**: `guid`, `code`, `status`, `doctor_review_status`, `intervention_code`,
`dosage` (tuple of `Dosage`: `medication`, `dose_quantity`, `dose_unit`, `frequency`, `period_unit`,
`duration`, `route`, `start_date`, `end_date`, `price`, `status`).

| Method | Sends | Returns |
|---|---|---|
| `prescription()` | `GET /prescriptions?consent_token=…` | `Prescription \| None` |
| `dispense(intervention, products, dispensers)` | `POST /prescriptions/dispense` (singular — the portal documents `/dispenses`, which 404s) `{consent_token, intervention_code, actual_products: [{actual_product_code, total_quantity, medication_price}], doctors: [{identification_number, identification_type}]}` | `Dispense` — `record_id`, `status`, `dosages` |
| `remove_prescription_doctor(intervention, registration_number)` | `DELETE /prescriptions/doctors` | `None` |

`products` is a list of `DispensedProduct(product_code, quantity, price: Money)`; `dispensers` a list
of `PractitionerRef`. Both must be non-empty.

> ⚠ **`prescribe()` cannot succeed on UAT today.** `patient_instruction` is validated against an enumeration
> DHA has never published: 36 candidates have been rejected, including every member of its own
> `PRESCRIPTION-CONDITION-KENYA` value set, all 40 administrative routes, free text and integer choices. The
> live portal page carries enums for 14 other fields and none for this one. `dose_unit` was solved the same way
> and accepts 12 lowercase values (`tablet`, `ml`, …) that appear in no published registry. `GET /prescriptions`
> answers 403 for this client. `dispense()` works — but only once a prescription exists. The full elimination
> table is in `docs/api/WORKFLOWS.md` §6.1; **it is DHA's to answer, don't re-guess it.**
>
> One related trap: `generic_concept_code` is **not validated** — UAT accepts a `PH…` product code where a
> `GE…` generic belongs. A wrong code fails silently rather than loudly, so resolve the generic yourself
> (DHA's terminology service links them by a `has-generic` mapping).

### 9.9 Emergency (on a session opened via `sha.emergency.open_case`)

| Method | Sends | Returns |
|---|---|---|
| `add_protocol(protocol, intervention, unit_price, quantity=1, *, diagnoses=())` | `POST /claims/emergency/protocols` multipart (`diagnoses` **comma-separated** here) | `ClaimLine` |
| `add_emergency_doctor(doctor)` | `POST /claims/doctors` `{consent_token, identification_number, identification_type, regulation_body}` | `str` message |
| `remove_emergency_doctor()` | `DELETE /claims/doctors` `{consent_token}` | `None` |
| `open_emt_claim(EmtClaim(...))` | `POST /claims/emt` multipart — the ambulance provider's claim | `VirtualClaim` |

`EmtClaim(protocol_code, case_number, practitioner_registration_number, provider_registration_number,
beneficiary, otp, diagnoses, interventions, attachments=())`.

---

## 10. `sha.emergency`

### `open_case(attending, reference_number, brought_by, mode_of_arrival, interventions, *, patient=None, otp=None, notes="") → ClaimSession`

Opens an emergency claim **without prior OTP consent**. `patient=None` for an unidentified casualty.

| Param | Type |
|---|---|
| `attending` | `PractitionerRef` (identification + regulation body) |
| `reference_number` | your ER reference |
| `brought_by` | `BroughtBy` |
| `mode_of_arrival` | `ModeOfArrival` |
| `interventions` | codes, ≥ 1 |
| `patient` | `PatientId \| str \| None` |
| `otp` | `Otp \| None` (if the patient can consent) |

Sends `POST /claims/emergency`. Returns a `ClaimSession` — use `add_protocol`, `add_emergency_doctor`,
then the normal `preview` / `submit`.

### `protocols(intervention, *, active=True) → tuple[EmergencyProtocol, …]`

`GET /claims/emergency/protocols?intervention_code=…&active=true`. Each `EmergencyProtocol`: `code`
(`ProtocolCode`), `name`, `protocol_type`, `classification`, `status`, `tariff` (`Money | None`).

---

## 11. `sha.shr` — Shared Health Record

DHA AfyaConnect Shared Health Record (SHR) module for clinical bundle exchange, observations, referrals, and longitudinal patient health records under patient consent.

```python
# Request consent from patient for SHR access
consent = await sha.shr.request_consent(
    cr_id=patient.value,
    facility_id="F-1234",
    requested_by="DR-5678",
    visit_type=ShrVisitType.OUTPATIENT,
)

# Patient enters OTP sent by DHA
verification = await sha.shr.verify(consent.consent_id, otp="123456", otp_record=consent.otp_record)
shr_token = verification.token

# Query patient referrals or submit clinical bundle
referrals = await sha.shr.referrals(status="ACTIVE")
receipt = await sha.shr.submit(shr_token, fhir_bundle_dict)
```

| Method | Sends | Returns |
|---|---|---|
| `request_consent(cr_id, facility_id, requested_by, visit_type=ShrVisitType.OUTPATIENT)` | `POST /shr/consent/request` | `ShrConsent` — `consent_id`, `otp_record`, `status` |
| `verify(consent_id, otp, otp_record)` | `POST /shr/consent/verify` | `ShrVerification` — `token`, `expires_at`, `status` |
| `resend_otp(consent_id)` | `POST /shr/consent/resend` | `ShrConsent` |
| `status(consent_id)` | `GET /shr/consent/{consent_id}` | `ShrConsentState` |
| `refresh(visit_id)` | `POST /shr/consent/refresh` | `ShrConsentTokenValue` |
| `records(token, cr_id, practitioner_id, resources=(), *, resource_id='', page_token='', search=None)` | `GET /shr/records` with bearer consent token | `Mapping[str, Any]` (FHIR Bundle) |
| `observations(token, subject, practitioner_uid, *, page_token='')` | `GET /shr/observations` | `Mapping[str, Any]` (FHIR Observations) |
| `referrals(*, performer='', requester='', status='', count=0, page_token='')` | `GET /shr/referrals` | `Mapping[str, Any]` (FHIR ServiceRequests) |
| `submit(token, bundle, *, callback_url='')` | `POST /shr/bundle` multipart / JSON | `ShrBundleReceipt` — `bundle_id`, `status`, `received_at` |
| `security_labels()` | `GET /shr/security-labels` | `tuple[ShrSecurityLabel, ...]` |
| `resource_labels(resource_name='', code='')` | `GET /shr/resource-labels` | `Mapping[str, Any]` |
| `open_visits(cr_id, facility_id)` | `GET /shr/visits/open` | `list[str]` |
| `close(visit_id)` | `POST /shr/visits/{visit_id}/close` | `ShrVisitClosed` |

---

## 12. `sha.callbacks` — Webhook event endpoints

Manages real-time webhook endpoints where DHA delivers asynchronous events, including claims status updates, minor biometrics verification results, pre-authorisation decisions, and SHR bundle ingestion receipts.

```python
# Register a webhook endpoint for your facility tenant
endpoint, op = await sha.callbacks.register(
    tenant="FACILITY-100",
    endpoint=NewCallbackEndpoint(
        url="https://api.yourfacility.com/webhooks/dha",
        description="Production eClaims & Biometrics listener",
    ),
    operation=NewCallbackOperation(action="CLAIMS_STATUS_UPDATE"),
)
```

| Method | Sends | Returns |
|---|---|---|
| `register(tenant, endpoint, operation=None)` | `POST /callbacks/endpoints` | `tuple[CallbackEndpoint, CallbackOperation \| None]` |
| `endpoints(tenant, entity_type=None)` | `GET /callbacks/endpoints` | `tuple[CallbackEndpoint, ...]` |
| `update_endpoint(endpoint_id, changes)` | `PATCH /callbacks/endpoints/{id}` | `CallbackEndpoint` |
| `pause_endpoint(endpoint_id)` | `POST /callbacks/endpoints/{id}/pause` | `CallbackEndpoint` |
| `resume_endpoint(endpoint_id)` | `POST /callbacks/endpoints/{id}/resume` | `CallbackEndpoint` |
| `delete_endpoint(endpoint_id)` | `DELETE /callbacks/endpoints/{id}` | `None` |
| `operations(tenant, endpoint_id, action='')` | `GET /callbacks/endpoints/{id}/operations` | `tuple[CallbackOperation, ...]` |
| `add_operation(tenant, endpoint_id, operation)` | `POST /callbacks/endpoints/{id}/operations` | `CallbackOperation` |
| `operation(operation_id)` | `GET /callbacks/operations/{id}` | `CallbackOperation` |
| `update_operation(operation_id, changes)` | `PATCH /callbacks/operations/{id}` | `CallbackOperation` |
| `delete_operation(operation_id)` | `DELETE /callbacks/operations/{id}` | `None` |

---

## 13. `sha.facilities` & `sha.health_workers`

Master facility and practitioner registry lookups against Kenya Ministry of Health / DHA master data.

```python
# Look up a facility by MFL Master Facility List code or FR code
facility = await sha.facilities.find_by_fr_code("FR-12345")
results = await sha.facilities.search(name="Nacare", identifier_type=FacilityIdentifierType.MFL_CODE)

# Verify doctor registration with KMPDC / nursing council
doctor = await sha.health_workers.find("A1234", regulator="KMPDC")
if doctor:
    print(f"Doctor verified: {doctor.full_name}, active: {doctor.is_active}")
```

| Method | Sends | Returns |
|---|---|---|
| `sha.facilities.find_by_fr_code(fr_code)` | `GET /facilities/{fr_code}` | `FacilityRecord \| None` |
| `sha.facilities.search(*, name='', identifier='', identifier_type=FR_CODE)` | `GET /facilities/search` | `tuple[FacilityRecord, ...]` |
| `sha.health_workers.find(registration_number, identification_type=REGISTRATION_NUMBER, regulator='')` | `GET /health-workers/{id}` | `HealthWorker \| None` |

---

## 14. `sha.files`

Claim documents normally go through `session.attach(...)`. These are for standalone storage.

| Method | Sends | Returns |
|---|---|---|
| `upload(filename, content: bytes, content_type="application/octet-stream")` | `POST /uploads` multipart `file` | `StoredFile` — `file_id`, `path` |
| `download_link(file_id)` | `GET /uploads/{file_id}` | `DownloadLink` — `url`, `message` |

---

## 15. `smart_access` — Smart Applications biometric private health claims

The `smart_access` package is bundled alongside `sha_claim` inside the same wheel. While `sha_claim` connects to the Kenya public health exchange (DHA AfyaConnect / SHA), `smart_access` connects to **Smart Applications International** (the biometric smart-card switch powering Kenya's private medical insurers: Jubilee, APA, Britam, Madison, AAR, Old Mutual, CIC, UAP, etc.).

### 15.1 Architecture & Layers

`smart_access` strictly adheres to Clean Architecture:
- `domain/`: Pure models (`SmartMember`, `VisitSession`, `ClaimInvoice`, `ClaimInvoiceLine`, `CopaymentRule`, `RulesCheckRequest`). Zero external framework imports.
- `use_cases/`: Workflows (`ValidateRules`, `SubmitSmartClaim`, `SubmitPreauth`).
- `adapters/`: HTTP gateways translating wire payloads.
- `infrastructure/`: OAuth2 token caching, retry policies, and httpx client.
- `session.py`: High-level `SmartClaimSession` coordinating a live patient visit from card swipe to claim settlement.

### 15.2 Client Initialization

```python
from smart_access import AsyncSmartClient, SmartSettings, SmartEnvironment

# From explicit settings
settings = SmartSettings(
    client_id="YOUR_SMART_CLIENT_ID",
    client_secret="YOUR_SMART_SECRET",
    sp_id="YOUR_PROVIDER_SP_ID",
    environment=SmartEnvironment.UAT,  # or SmartEnvironment.PRODUCTION
)
async with AsyncSmartClient(settings) as smart:
    ...

# Or automatically from SMART_* environment variables:
async with AsyncSmartClient.from_env() as smart:
    ...
```

### 15.3 `SmartClaimSession` & Resources

| Resource | Methods | Purpose |
|---|---|---|
| `smart.sessions` | `list()`, `resume(session_id)`, `fetch_pending()`, `link()`, `close()` | Manage card-swipe/biometric POS terminal sessions |
| `smart.members` | `get_details(member_number)`, `get_copayment_rule(member_number)` | Retrieve insured pool balances, copayment terms, and exclusions |
| `smart.rules` | `validate(RulesCheckRequest)` | Real-time pre-billing rule engine (validates diagnoses against member benefit limits) |
| `smart.clinical` | `post_admission()`, `post_discharge()`, `post_mapping()`, `post_record()`, `post_requests()` | Post clinical orders, bed assignments, and discharge summaries |
| `smart.preauth` | `submit(PreauthRequest)`, `get_feedback(request_id)`, `add_attachment()` | Request elective/emergency pre-authorisation from private payer |
| `smart.claims` | `submit(ClaimInvoice)`, `submit_interim()`, `check_status()`, `list_status_attempts()` | Submit final itemised electronic invoice to the insurer |

---

## 16. End-to-end recipes

#### `set_coverage(principal, policy_number) → None`

`POST /authorizations/covers` — **POMSF schemes only** (the DHA process pages; not on the eclaims portal).
Chooses which member's policy pays for this visit: `principal` is the CR number of the member whose cover
pays (not necessarily the patient), `policy_number` is `Scheme.policy_number` from eligibility — never
composed locally. Call before adding lines or pre-auths. `RequestValidationError` on a blank policy number.

### 16.1 Outpatient consultation (the common case)

```python
import asyncio
from datetime import date
from sha_claim import (
    AsyncSHAClient,
    Attachment,
    DocumentType,
    IdentificationType,
    Money,
    Otp,
    PractitionerRef,
    RegulationBody,
    SubmissionOutcomeUnknownError,
)


async def outpatient(id_number: str, read_otp_from_patient) -> str:
    async with AsyncSHAClient.from_env() as sha:
        # 1. Who is this, and are they covered?
        e = await sha.eligibility.check(id_number, IdentificationType.NATIONAL_ID)
        if not e.is_covered_on(date.today()):
            raise RuntimeError(f"Not covered: {e.status_description}")
        patient = e.patient_id

        # 2. What can we bill? Pick the intervention and let it tell us the service type.
        coverage = await sha.eligibility.interventions(patient, "SHA-12-SC-01")
        consultation = next(c for c in coverage if c.name == "Consultation")
        service_type = consultation.service_type_for_authorization

        # 3. Consent: this sends the SMS.
        await sha.consent.authorize(patient, service_type, [consultation.code])
        otp = Otp(read_otp_from_patient())  # your UI asks the patient for the code

        # 4. Open the claim.
        session = await sha.claims.open_visit(patient, service_type, [consultation.code], otp)
        token_to_persist = session.consent_token.value  # save this if the visit spans requests

        # 5. Build it.
        await session.add_doctor(PractitionerRef.registered("A1234", RegulationBody.KMPDC))
        await session.add_diagnosis("1A00", consultation.code)
        await session.add_line(consultation.code, Money.kes("1500"), quantity=1, diagnoses=["1A00"])
        await session.attach(Attachment.from_path("invoice.pdf", DocumentType.INVOICE), consultation.code)

        # 6. Check, then submit once.
        preview = await session.preview()
        await session.send_discharge_otp(patient)
        discharge_otp = Otp(read_otp_from_patient())

        try:
            claim = await session.submit(
                preview.invoice_number,
                discharge_reason=DischargeReason.RECOVERED,
                otp=discharge_otp,
            )
        except SubmissionOutcomeUnknownError:
            claim = await session.preview()
        return claim.consent_token.value
```

### 16.2 Inpatient with discharge (The final submit)

```python
# 1. Open inpatient visit
session = await sha.claims.open_visit(patient, ServiceType.INPATIENT, ["SHA-08-005"], otp)
await session.add_doctor(PractitionerRef.registered("A1234", RegulationBody.KMPDC))
await session.add_diagnosis("JB0Z", "SHA-08-005")
await session.add_line("SHA-08-005", Money.kes("10000"))

# 2. Register next-of-kin if patient cannot receive OTP directly
await session.add_next_of_kin(
    full_name="Jane Doe", id_number="12345678", id_type=NextOfKinIdType.NATIONAL_ID, contact_value="+2547…"
)
await session.send_discharge_otp(patient)

# 3. Final discharge: this IS the final submission. DO NOT call session.submit() afterwards!
claim = await session.discharge(
    reason=DischargeReason.RECOVERED,
    invoice_number="INV-2026-000456",
    otp=read_otp(),
)
print("Inpatient claim submitted successfully, tracking:", claim.invoice_number)
```

### 16.3 Critical care, where SHA pays by the day (Single line rule)

```python
session = await sha.claims.open_visit(patient, ServiceType.INPATIENT, ["SHA-03-001"], otp)  # ICU CARE
await session.add_doctor(doctor)
await session.add_diagnosis("JB0Z", "SHA-03-001")

# RULE: Only ONE claim line per diem is allowed across the entire stay
await session.add_line("SHA-03-001", Money.kes("25000"))

claim = await session.preview()
bed = next(i for i in claim.interventions if i.is_per_diem)
allowance = bed.per_diem_allowance  # Money | None — what SHA covers for the stay so far

# Anything above the per diem allowance is billed to the patient / excess copay
if allowance is not None and claim.total_amount and claim.total_amount > allowance:
    excess = claim.total_amount - allowance
```

### 16.4 Something that needs pre-authorisation

```python
session = await sha.claims.open_visit(patient, ServiceType.INPATIENT, ["SHA-08-006"], otp)  # Cesarean
pa = await session.request_preauth(
    "SHA-08-006",
    service_start=start,
    service_end=end,
    items=[PreauthItem("CS", "Cesarean section", 1, Money.kes("30000"))],
    diagnoses=["JB0Z"],
    doctors=[PractitionerRef.registered("A1234", RegulationBody.KMPDC)],
    notification_email="claims@yourfacility.example",
    attachments=[Attachment.from_path("preauth.pdf", DocumentType.PREAUTH_FORM)],
    details=SurgicalDetails(procedure_name="Elective Lower Segment C-Section"),
)
if pa.awaiting_doctor:
    await session.request_doctor_consent(
        "SHA-08-006", PractitionerRef.registered("A1234", RegulationBody.KMPDC)
    )

# Poll or await callback:
for p in await session.preauths():
    if p.is_approved:
        print("Payer approved preauth:", p.final_approved)
    elif p.needs_clarification:
        print("Payer notes:", p.preauth_notes)
```

### 16.5 Minors fingerprint capture via `sha.biometrics`

```python
from sha_claim.domain.biometrics import CaptureStation

station = CaptureStation(workstation_id="STN-01", device_id="DEV-FINGERPRINT-USB", agent_id="OP-007")

# Check status first
status = await sha.biometrics.enrollment_status(child_patient_id)
if not status.is_enrolled:
    # Trigger scanner enrolment on station
    job = await sha.biometrics.enrol(child_patient_id, position=1, station=station)
    print(f"Scan fingerprint on station {station.workstation_id}, job {job.job_id}")

# Match fingerprint during clinical visit
match_attempt = await sha.biometrics.match(child_patient_id, station=station, position=1)
result = await sha.biometrics.match_status(match_attempt.match_id)
if result.is_matched:
    print("Child biometric matched successfully!")
```

### 16.6 Biometric patient discharge (Fingerprint instead of OTP)

```python
# Discharge authenticated using biometric device GUID
auth_guid = "bio-auth-98765-xyz"

claim = await session.discharge(
    reason=DischargeReason.RECOVERED,
    invoice_number="INV-2026-000789",
    discharge_auth_guid=auth_guid,  # Pass biometric GUID in place of OTP
)
```

### 16.7 Smart Access: Private insurer swipe-to-claim session

```python
from smart_access import AsyncSmartClient, RulesCheckRequest, ClaimInvoice, ClaimInvoiceLine

async with AsyncSmartClient.from_env() as smart:
    # 1. Resume active card-swipe session created by physical Smart POS terminal
    sessions = await smart.sessions.list()
    active_sess = sessions[0]
    claim_session = smart.session(active_sess.session_id)

    # 2. Member eligibility & pool balances
    member = await claim_session.get_members()
    print("Member name:", member.full_name, "Benefit pool:", member.pool_balance)

    # 3. Validate billing rules before submission
    validation = await claim_session.validate_rules(
        RulesCheckRequest(
            member_number=member.member_number,
            diagnosis_codes=["A09"],
            lines=[{"code": "CONS-01", "amount": 2500}],
        )
    )
    if not validation.passed:
        raise RuntimeError(f"Rule check failed: {validation.rejection_reason}")

    # 4. Submit invoice to private insurer
    result = await claim_session.post_claim(
        ClaimInvoice(
            invoice_number="INV-SMART-001",
            lines=[ClaimInvoiceLine(item_code="CONS-01", quantity=1, unit_price=2500)],
        )
    )
    print("Electronic voucher generated:", result.voucher_number)
```

---

## 17. Testing code that uses the SDK

You have three levels, cheapest first.

**Fake the SDK's port.** `ClaimSession` and the resources depend on `Protocol`s; hand them fakes.
See `tests/unit/test_session_and_submit.py` for complete fakes you can copy.

**Fake the HTTP layer.** Give the real client a mocked `httpx` server with `respx`:

```python
import httpx, respx
from sha_claim import AsyncSHAClient, SHASettings

settings = SHASettings(client_id="x", client_secret="y", base_url="https://uat.example/uat-middleware")


@respx.mock
async def test_my_code():
    respx.post(f"{settings.api_root}/tenants/token").mock(
        return_value=httpx.Response(200, json={"access_token": "T", "expires_in": 3600})
    )
    respx.get(f"{settings.api_root}/patients/eligibility").mock(return_value=httpx.Response(200, json={...}))
    async with AsyncSHAClient(settings) as sha:
        ...
```
Realistic payloads for every endpoint are in `docs/api/spec/examples.json` (the portal's samples) and
`tests/fixtures/` (recorded from UAT, sanitised).

**Hit UAT.** Set `RUN_LIVE=1` and real credentials in `.env`; see `tests/live/`.

---

## 18. Gotchas & operational lessons

1. **CAPITATION interventions must be authorised as `ServiceType.CAPITATION`, not `OUTPATIENT`** —
   the server rejects the latter even though the docs don't list CAPITATION for that endpoint. Use
   `InterventionCoverage.service_type_for_authorization` and you never think about it.
2. **`authorize` without an OTP is what sends the SMS.** Don't ask the patient for a code before you've
   called it. `open_visit` with an OTP but no pending authorization fails with *"OTP was not found"*.
3. **`submit` is attempted once.** On `SubmissionOutcomeUnknownError`, `preview()` — never blindly retry.
4. **Persist `consent_token.value`, not the object's `str()`** — `str()` is redacted on purpose.
5. **`Money` refuses floats.** `Money.kes("1500.50")` or `Money.kes(1500)`.
6. **Diagnosis codes are validated locally.** `"malaria"` raises before any request.
7. **Server status strings (`workflow_state`, `claim_auth_status`) are raw `str`**; preauth `status` is strongly typed via `PreauthStatus` enum with 11 confirmed states.
8. **Lenient enums**: `PaymentMechanism("SOMETHING NEW")` doesn't raise; check `.is_known` if you care.
9. **Every result has `.extra`** with unmodelled server fields. Read-only.
10. **Reads retry, writes don't.** If you wrap a write in your own retry, you own the duplicate.
11. **The facility comes from your credentials, or from the scope you set.** No method takes a facility
    argument: either the token carries it, or you wrap the call in `facility_scope(...)` / set
    `SHA_FACILITY_ID`. The two headers always travel together, never one alone.
12. **`per_diem_allowance` is `None`, not zero, when SHA hasn't published a rate.** Don't coerce it — a
    zero on an ICU stay bills the patient for the bed. §9.1.
13. **ePrescriptions are blocked on UAT by `patient_instruction`.** 36 candidate values rejected, including
    every member of DHA's own published value set; no enumeration exists in any published source. `dispense`
    works once a prescription exists. `WORKFLOWS.md` §6.1 has the elimination table — don't re-guess it.
14. **Pre-auth nested arrays:** strongly typed with polymorphic `PreauthDetails` (`ImagingDetails`, `OncologyDetails`, `SurgicalDetails`, etc.).
15. **Inpatient submit is `discharge()`:** Never call `session.submit()` after `session.discharge()`. DHA rejects with *"claim of service type INPATIENT cannot be submitted, use appropriate route for the claim"*.
16. **Per-diem single claim line:** Only ONE claim line per diem is permitted across an entire claim. Additional bed days are paid through accrual and `per_diem_allowance`.
17. **Biometric discharge field:** Pass `discharge_auth_guid` (not `auth_guid`) to `session.discharge()` or `session.submit()`.
18. **Inpatient resubmission consent exemption:** When resubmitting reworked inpatient lines, pass `resubmission=True` to `discharge()` to bypass OTP / biometric consent requirement.
19. **`BIOMETRICS_NOT_FOUND_OTP_ALLOWED`:** When biometric verification fails with this status, prompt the UI for OTP and call `authorize()` with OTP immediately.
20. **Dual package isolation:** `sha_claim` and `smart_access` reside in the same wheel but are strictly decoupled behind Clean Architecture boundaries.

---

## 19. Contributing & Clean Architecture compliance

The repository enforces strict architectural boundaries using `import-linter`, `ruff`, and `mypy --strict`.

- **Dependencies point inward only:** Frameworks/Drivers &rarr; Interface Adapters &rarr; Use Cases &rarr; Entities (Domain).
- **Domain independence:** No domain module may import from `adapters`, `infrastructure`, `client`, or third-party HTTP/ORM libraries.
- Run verification before committing:
  ```bash
  ruff check .
  mypy --config-file pyproject.toml src tests
  pytest tests -m "not live"
  lint-imports
  ```

---

## 20. Appendix — result objects

Generated from the code. All are frozen dataclasses: read fields, don't mutate. `extra` holds unmodelled server fields.

### 15.1 Objects the SDK returns

#### `Eligibility`

Eligibility(patient_id: 'PatientId | None', full_name: 'str', status: 'EligibilityStatus | None', status_description: 'str', schemes: 'tuple[Scheme, ...]', date_of_birth: 'date | None' = None, gender: 'str' = '', age: 'int | None' = None, is_alive: 'bool | None' = None, whitelisted_for_otp: 'bool' = False, facility_biometrics_enforced: 'bool' = False, extra: 'Mapping[str, Any]' = <factory>)

| Field | Type | Required |
|---|---|---|
| `patient_id` | `PatientId | None` | yes |
| `full_name` | `str` | yes |
| `status` | `EligibilityStatus | None` | yes |
| `status_description` | `str` | yes |
| `schemes` | `tuple[Scheme, ...]` | yes |
| `date_of_birth` | `date | None` | no |
| `gender` | `str` | no |
| `age` | `int | None` | no |
| `is_alive` | `bool | None` | no |
| `whitelisted_for_otp` | `bool` | no |
| `facility_biometrics_enforced` | `bool` | no |
| `extra` | `dict` | no |

Properties: `member_found`

#### `Scheme`

Scheme(name: 'str', scheme_id: 'int | None', member_type: 'str', policy_number: 'str', policy_period: 'DateRange', coverage: 'Coverage')

| Field | Type | Required |
|---|---|---|
| `name` | `str` | yes |
| `scheme_id` | `int | None` | yes |
| `member_type` | `str` | yes |
| `policy_number` | `str` | yes |
| `policy_period` | `DateRange` | yes |
| `coverage` | `Coverage` | yes |

#### `Coverage`

Coverage(status: 'CoverageStatus | None', message: 'str', reason: 'str', period: 'DateRange')

| Field | Type | Required |
|---|---|---|
| `status` | `CoverageStatus | None` | yes |
| `message` | `str` | yes |
| `reason` | `str` | yes |
| `period` | `DateRange` | yes |

#### `DateRange`

DateRange(start: 'date | None', end: 'date | None')

| Field | Type | Required |
|---|---|---|
| `start` | `date | None` | yes |
| `end` | `date | None` | yes |

#### `BenefitPackage`

BenefitPackage(code: 'str', name: 'str')

| Field | Type | Required |
|---|---|---|
| `code` | `str` | yes |
| `name` | `str` | yes |

#### `SubBenefit`

SubBenefit(code: 'str', name: 'str', parent_code: 'str', access_point: 'str')

| Field | Type | Required |
|---|---|---|
| `code` | `str` | yes |
| `name` | `str` | yes |
| `parent_code` | `str` | yes |
| `access_point` | `str` | yes |

#### `InterventionCoverage`

InterventionCoverage(code: 'InterventionCode', name: 'str', payment_mechanism: 'PaymentMechanism | None', needs_preauth: 'bool', needs_doctor_authorization: 'bool', access_point: 'str', overall_tariff: 'Money | None', applicable_schemes: 'tuple[str, ...]', fund: 'str' = '', sub_benefit_code: 'str' = '', extra: 'Mapping[str, Any]' = <factory>)

| Field | Type | Required |
|---|---|---|
| `code` | `InterventionCode` | yes |
| `name` | `str` | yes |
| `payment_mechanism` | `PaymentMechanism | None` | yes |
| `needs_preauth` | `bool` | yes |
| `needs_doctor_authorization` | `bool` | yes |
| `access_point` | `str` | yes |
| `overall_tariff` | `Money | None` | yes |
| `applicable_schemes` | `tuple[str, ...]` | yes |
| `fund` | `str` | no |
| `sub_benefit_code` | `str` | no |
| `extra` | `dict` | no |

Properties: `service_type_for_authorization`

#### `UtilizationBalance`

`GET /patients/benefits/utilization` — how much of a benefit the member (and household) has left.

| Field | Type | Required |
|---|---|---|
| `intervention_code` | `InterventionCode | None` | yes |
| `patient_id` | `str` | yes |
| `limit_scope` | `str` | yes |
| `individual_max` | `Money | None` | yes |
| `individual_utilised` | `Money | None` | yes |
| `household_max` | `Money | None` | yes |
| `household_utilised` | `Money | None` | yes |
| `available_amount` | `Money | None` | yes |
| `eligible` | `bool | None` | yes |
| `next_availability` | `str` | no |
| `funds` | `tuple[FundLimit, ...]` | no |
| `extra` | `dict` | no |

Properties: `individual_remaining`

#### `FundLimit`

FundLimit(fund_type: 'str', max_amount: 'Money | None', utilised_amount: 'Money | None', available_amount: 'Money | None')

| Field | Type | Required |
|---|---|---|
| `fund_type` | `str` | yes |
| `max_amount` | `Money | None` | yes |
| `utilised_amount` | `Money | None` | yes |
| `available_amount` | `Money | None` | yes |

#### `BedOccupancy`

BedOccupancy(facility_name: 'str', level: 'str', total_beds: 'int', total_inpatient_visits: 'int', normal_beds: 'int' = 0, icu_beds: 'int' = 0, hdu_beds: 'int' = 0, dialysis_beds: 'int' = 0, baby_cots: 'int' = 0, extra: 'Mapping[str, Any]' = <factory>)

| Field | Type | Required |
|---|---|---|
| `facility_name` | `str` | yes |
| `level` | `str` | yes |
| `total_beds` | `int` | yes |
| `total_inpatient_visits` | `int` | yes |
| `normal_beds` | `int` | no |
| `icu_beds` | `int` | no |
| `hdu_beds` | `int` | no |
| `dialysis_beds` | `int` | no |
| `baby_cots` | `int` | no |
| `extra` | `dict` | no |

Properties: `occupancy_rate`

#### `Authorization`

Snapshot of `POST /claims/authorize` / `GET /claims/authorizations`.

| Field | Type | Required |
|---|---|---|
| `guid` | `str` | yes |
| `token` | `str` | yes |
| `auth_code` | `str` | yes |
| `status` | `AuthorizationStatus | None` | yes |
| `label` | `str` | yes |
| `is_open` | `bool` | yes |
| `benefit_type` | `str` | yes |
| `beneficiary` | `PatientId | None` | yes |
| `beneficiary_name` | `str` | yes |
| `provider_fid` | `str` | yes |
| `interventions` | `tuple[AuthorizedIntervention, ...]` | yes |
| `expiry` | `datetime | None` | no |
| `overall_preauth_finalised` | `bool` | no |
| `record_id` | `int | None` | no |
| `extra` | `dict` | no |

Properties: `is_pending`, `needs_preauth`

#### `AuthorizedIntervention`

AuthorizedIntervention(code: 'InterventionCode', name: 'str', needs_preauth: 'bool', payment_mechanism: 'PaymentMechanism | None', sub_benefit_code: 'str' = '')

| Field | Type | Required |
|---|---|---|
| `code` | `InterventionCode` | yes |
| `name` | `str` | yes |
| `needs_preauth` | `bool` | yes |
| `payment_mechanism` | `PaymentMechanism | None` | yes |
| `sub_benefit_code` | `str` | no |

#### `VirtualClaim`

VirtualClaim(consent_token: 'ConsentToken', guid: 'ClaimGuid | None', claim_id: 'int | None', workflow_state: 'str', claim_auth_status: 'str', service_type: 'ServiceType | None', patient_name: 'str', member_number: 'str', payer_name: 'str', scheme_name: 'str', currency: 'str', total_amount: 'Money | None', net_amount: 'Money | None', total_copay: 'Money | None' = None, total_discount: 'Money | None' = None, invoice_number: 'InvoiceNumber | None' = None, visit_number: 'str' = '', visit_start: 'datetime | None' = None, visit_end: 'datetime | None' = None, interventions: 'tuple[ClaimIntervention, ...]' = (), diagnoses: 'tuple[ClaimDiagnosis, ...]' = (), attachments: 'tuple[ClaimAttachment, ...]' = (), invoices: 'tuple[Invoice, ...]' = (), is_negative: 'bool' = False, is_zero: 'bool' = False, extra: 'Mapping[str, Any]' = <factory>)

| Field | Type | Required |
|---|---|---|
| `consent_token` | `ConsentToken` | yes |
| `guid` | `ClaimGuid | None` | yes |
| `claim_id` | `int | None` | yes |
| `workflow_state` | `str` | yes |
| `claim_auth_status` | `str` | yes |
| `service_type` | `ServiceType | None` | yes |
| `patient_name` | `str` | yes |
| `member_number` | `str` | yes |
| `payer_name` | `str` | yes |
| `scheme_name` | `str` | yes |
| `currency` | `str` | yes |
| `total_amount` | `Money | None` | yes |
| `net_amount` | `Money | None` | yes |
| `total_copay` | `Money | None` | no |
| `total_discount` | `Money | None` | no |
| `invoice_number` | `InvoiceNumber | None` | no |
| `visit_number` | `str` | no |
| `visit_start` | `datetime | None` | no |
| `visit_end` | `datetime | None` | no |
| `interventions` | `tuple[ClaimIntervention, ...]` | no |
| `diagnoses` | `tuple[ClaimDiagnosis, ...]` | no |
| `attachments` | `tuple[ClaimAttachment, ...]` | no |
| `invoices` | `tuple[Invoice, ...]` | no |
| `is_negative` | `bool` | no |
| `is_zero` | `bool` | no |
| `extra` | `dict` | no |

Properties: `preauth_outstanding`, `lines`

#### `ClaimIntervention`

ClaimIntervention(code: 'InterventionCode', name: 'str', payment_mechanism: 'PaymentMechanism | None', needs_preauth: 'bool', preauth_exists: 'bool', workflow_state: 'str', sub_benefit_code: 'str' = '', fund: 'str' = '', overall_tariff: 'Money | None' = None, applicable_document_types: 'tuple[str, ...]' = (), required_preauth_document_types: 'tuple[str, ...]' = (), bill_from: 'datetime | None' = None, bill_to: 'datetime | None' = None, accrued_per_diem_days: 'int' = 0, accrued_per_diem: 'Money | None' = None, keph_level_tariff: 'Money | None' = None, extra: 'Mapping[str, Any]' = <factory>)

| Field | Type | Required |
|---|---|---|
| `code` | `InterventionCode` | yes |
| `name` | `str` | yes |
| `payment_mechanism` | `PaymentMechanism | None` | yes |
| `needs_preauth` | `bool` | yes |
| `preauth_exists` | `bool` | yes |
| `workflow_state` | `str` | yes |
| `sub_benefit_code` | `str` | no |
| `fund` | `str` | no |
| `overall_tariff` | `Money | None` | no |
| `applicable_document_types` | `tuple[str, ...]` | no |
| `required_preauth_document_types` | `tuple[str, ...]` | no |
| `bill_from` | `datetime | None` | no |
| `bill_to` | `datetime | None` | no |
| `accrued_per_diem_days` | `int` | no |
| `accrued_per_diem` | `Money | None` | no |
| `keph_level_tariff` | `Money | None` | no |
| `extra` | `dict` | no |

Properties: `preauth_outstanding`, `is_per_diem`, `per_diem_allowance`

#### `ClaimDiagnosis`

ClaimDiagnosis(code: 'Icd11Code | None', name: 'str', intervention_code: 'InterventionCode | None', record_id: 'int | None' = None, is_flagged: 'bool' = False, recorded_on: 'datetime | None' = None, extra: 'Mapping[str, Any]' = <factory>)

| Field | Type | Required |
|---|---|---|
| `code` | `Icd11Code | None` | yes |
| `name` | `str` | yes |
| `intervention_code` | `InterventionCode | None` | yes |
| `record_id` | `int | None` | no |
| `is_flagged` | `bool` | no |
| `recorded_on` | `datetime | None` | no |
| `extra` | `dict` | no |

#### `ClaimLine`

ClaimLine(guid: 'LineGuid | None', intervention_code: 'InterventionCode | None', item_code: 'str', item_name: 'str', quantity: 'Decimal', unit_price: 'Money | None', total_amount: 'Money | None', net_amount: 'Money | None', copay: 'Money | None' = None, scheme_code: 'str' = '', charge_date: 'date | None' = None, is_active: 'bool' = True, doctor_name: 'str' = '', rebate_amount: 'Money | None' = None, sponsor_net: 'Money | None' = None, patient_net: 'Money | None' = None, benefit_exceeded: 'bool' = False, extra: 'Mapping[str, Any]' = <factory>)

| Field | Type | Required |
|---|---|---|
| `guid` | `LineGuid | None` | yes |
| `intervention_code` | `InterventionCode | None` | yes |
| `item_code` | `str` | yes |
| `item_name` | `str` | yes |
| `quantity` | `Decimal` | yes |
| `unit_price` | `Money | None` | yes |
| `total_amount` | `Money | None` | yes |
| `net_amount` | `Money | None` | yes |
| `copay` | `Money | None` | no |
| `scheme_code` | `str` | no |
| `charge_date` | `date | None` | no |
| `is_active` | `bool` | no |
| `doctor_name` | `str` | no |
| `rebate_amount` | `Money | None` | no |
| `sponsor_net` | `Money | None` | no |
| `patient_net` | `Money | None` | no |
| `benefit_exceeded` | `bool` | no |
| `extra` | `dict` | no |

#### `Invoice`

An invoice inside a virtual claim (lines are grouped by invoice on the server side).

| Field | Type | Required |
|---|---|---|
| `invoice_id` | `str` | yes |
| `invoice_number` | `InvoiceNumber | None` | yes |
| `invoice_type` | `str` | yes |
| `workflow_state` | `str` | yes |
| `dispatch_status` | `str` | yes |
| `total_amount` | `Money | None` | yes |
| `net_amount` | `Money | None` | yes |
| `copay` | `Money | None` | no |
| `discount` | `Money | None` | no |
| `lines` | `tuple[ClaimLine, ...]` | no |
| `invoice_date` | `date | None` | no |
| `extra` | `dict` | no |

#### `ClaimAttachment`

ClaimAttachment(attachment_id: 'AttachmentId | None', title: 'str', attachment_type: 'str', intervention_code: 'InterventionCode | None', description: 'str' = '', extra: 'Mapping[str, Any]' = <factory>)

| Field | Type | Required |
|---|---|---|
| `attachment_id` | `AttachmentId | None` | yes |
| `title` | `str` | yes |
| `attachment_type` | `str` | yes |
| `intervention_code` | `InterventionCode | None` | yes |
| `description` | `str` | no |
| `extra` | `dict` | no |

#### `PayerClaimRecord`

A row from `GET /claims/preview/payer` — the claim as the payer's system sees it (camelCase on the wire).

| Field | Type | Required |
|---|---|---|
| `guid` | `str` | yes |
| `provider_claim_no` | `str` | yes |
| `tracking_number` | `str` | yes |
| `workflow_state` | `str` | yes |
| `workflow_display_name` | `str` | yes |
| `claim_type` | `str` | yes |
| `is_inpatient` | `bool` | yes |
| `proposed_value` | `Money | None` | yes |
| `proposed_value_less_copays` | `Money | None` | yes |
| `total_copay` | `Money | None` | yes |
| `member_name` | `str` | no |
| `member_number` | `str` | no |
| `scheme_name` | `str` | no |
| `created` | `datetime | None` | no |
| `extra` | `dict` | no |

Properties: `status`

#### `NextOfKinContact`

NextOfKinContact(guid: 'str', full_name: 'str', id_number: 'str', contact_value: 'str', contact_type: 'str', is_verified: 'bool', is_confirmed: 'bool', is_main_contact: 'bool', owner_type: 'str' = '', extra: 'Mapping[str, Any]' = <factory>)

| Field | Type | Required |
|---|---|---|
| `guid` | `str` | yes |
| `full_name` | `str` | yes |
| `id_number` | `str` | yes |
| `contact_value` | `str` | yes |
| `contact_type` | `str` | yes |
| `is_verified` | `bool` | yes |
| `is_confirmed` | `bool` | yes |
| `is_main_contact` | `bool` | yes |
| `owner_type` | `str` | no |
| `extra` | `dict` | no |

#### `LineResubmission`

LineResubmission(line: 'LineGuid | None', status: 'str', message: 'str', resubmitted_at: 'datetime | None' = None)

| Field | Type | Required |
|---|---|---|
| `line` | `LineGuid | None` | yes |
| `status` | `str` | yes |
| `message` | `str` | yes |
| `resubmitted_at` | `datetime | None` | no |

#### `Preauthorization`

Snapshot of a pre-authorisation record (camelCase on the wire).

| Field | Type | Required |
|---|---|---|
| `guid` | `str` | yes |
| `token` | `str` | yes |
| `intervention_code` | `InterventionCode | None` | yes |
| `status` | `str` | yes |
| `doctor_review_status` | `str` | yes |
| `needs_doctor_approval` | `bool` | yes |
| `doctor_approved` | `bool` | yes |
| `doctors_required` | `int` | yes |
| `is_request_phase` | `bool` | yes |
| `is_response_phase` | `bool` | yes |
| `total_estimated` | `Money | None` | yes |
| `interim_approved` | `Money | None` | yes |
| `final_approved` | `Money | None` | yes |
| `service_start` | `datetime | None` | no |
| `service_end` | `datetime | None` | no |
| `provider_notification_email` | `str` | no |
| `member_name` | `str` | no |
| `description` | `str` | no |
| `countdown` | `int | None` | no |
| `record_id` | `int | None` | no |
| `extra` | `dict` | no |

Properties: `awaiting_doctor`, `decided`

#### `Prescription`

Prescription(guid: 'str', code: 'str', status: 'str', doctor_review_status: 'str', intervention_code: 'InterventionCode | None', dosage: 'tuple[Dosage, ...]', record_id: 'int | None' = None, extra: 'Mapping[str, Any]' = <factory>)

| Field | Type | Required |
|---|---|---|
| `guid` | `str` | yes |
| `code` | `str` | yes |
| `status` | `str` | yes |
| `doctor_review_status` | `str` | yes |
| `intervention_code` | `InterventionCode | None` | yes |
| `dosage` | `tuple[Dosage, ...]` | yes |
| `record_id` | `int | None` | no |
| `extra` | `dict` | no |

#### `Dosage`

A dosage line as the server stores it.

| Field | Type | Required |
|---|---|---|
| `medication` | `str` | yes |
| `medication_identifier` | `str` | yes |
| `dose_quantity` | `Decimal | None` | yes |
| `dose_unit` | `str` | yes |
| `frequency` | `int | None` | yes |
| `period_unit` | `str` | yes |
| `duration` | `str` | yes |
| `duration_unit` | `str` | yes |
| `route` | `str` | no |
| `start_date` | `date | None` | no |
| `end_date` | `date | None` | no |
| `price` | `Money | None` | no |
| `status` | `str` | no |
| `extra` | `dict` | no |

#### `Dispense`

Dispense(record_id: 'int | None', status: 'str', dosages: 'tuple[Dosage, ...]', extra: 'Mapping[str, Any]' = <factory>)

| Field | Type | Required |
|---|---|---|
| `record_id` | `int | None` | yes |
| `status` | `str` | yes |
| `dosages` | `tuple[Dosage, ...]` | yes |
| `extra` | `dict` | no |

#### `EmergencyProtocol`

EmergencyProtocol(code: 'ProtocolCode', name: 'str', protocol_type: 'str', classification: 'str', status: 'str', tariff: 'Money | None', guid: 'str' = '', extra: 'Mapping[str, Any]' = <factory>)

| Field | Type | Required |
|---|---|---|
| `code` | `ProtocolCode` | yes |
| `name` | `str` | yes |
| `protocol_type` | `str` | yes |
| `classification` | `str` | yes |
| `status` | `str` | yes |
| `tariff` | `Money | None` | yes |
| `guid` | `str` | no |
| `extra` | `dict` | no |

#### `StoredFile`

Result of `POST /uploads`. The documented response is `{}`; the id/path surface when the server sends them.

| Field | Type | Required |
|---|---|---|
| `file_id` | `FileId | None` | yes |
| `path` | `str` | no |
| `extra` | `dict` | no |

#### `DownloadLink`

DownloadLink(url: 'str', message: 'str' = '', extra: 'Mapping[str, Any]' = <factory>)

| Field | Type | Required |
|---|---|---|
| `url` | `str` | yes |
| `message` | `str` | no |
| `extra` | `dict` | no |

### 15.2 Objects you construct (commands)

`Required = yes` means you must pass it. Each validates in its constructor and raises `ValueError`; when passed through a `ClaimSession` method the same problem surfaces as `RequestValidationError`.

#### `NewClaimLine`

Command for `POST /claims/lines`.

| Field | Type | Required |
|---|---|---|
| `intervention_code` | `InterventionCode` | yes |
| `unit_price` | `Money` | yes |
| `quantity` | `Decimal | int` | yes |
| `scheme_code` | `SchemeCode | None` | no |
| `charge_date` | `date | None` | no |
| `diagnoses` | `tuple[Icd11Code, ...]` | no |

Properties: `total`

#### `LineEdit`

Command for `PATCH /claims/lines/edit` (after payer review).

| Field | Type | Required |
|---|---|---|
| `line` | `LineGuid` | yes |
| `quantity` | `int | None` | no |
| `unit_price` | `Money | None` | no |
| `scheme_code` | `SchemeCode | None` | no |

#### `Discharge`

Command for `POST /claims/discharge` (inpatient). The OTP comes from `send_discharge_otp`.

| Field | Type | Required |
|---|---|---|
| `discharge_date` | `date` | yes |
| `reason` | `DischargeReason` | yes |
| `invoice_number` | `InvoiceNumber` | yes |
| `otp` | `Otp` | yes |

#### `NextOfKin`

Command for `POST /patients/next-of-kin/contacts` — who consents when the beneficiary cannot.

| Field | Type | Required |
|---|---|---|
| `full_name` | `str` | yes |
| `id_number` | `str` | yes |
| `id_type` | `NextOfKinIdType` | yes |
| `contact_value` | `str` | yes |

#### `PreauthRequest`

Command for `POST /preauths`. Validates what the server would certainly reject.

| Field | Type | Required |
|---|---|---|
| `intervention_code` | `InterventionCode` | yes |
| `service_start` | `datetime` | yes |
| `service_end` | `datetime` | yes |
| `items` | `tuple[PreauthItem, ...]` | yes |
| `diagnoses` | `tuple[Icd11Code, ...]` | yes |
| `doctors` | `tuple[PractitionerRef, ...]` | yes |
| `provider_notification_email` | `str` | yes |
| `attachments` | `tuple[Attachment, ...]` | no |

Properties: `estimated_total`

#### `PreauthItem`

A billed item on the pre-auth request.

| Field | Type | Required |
|---|---|---|
| `code` | `str` | yes |
| `description` | `str` | yes |
| `quantity` | `Decimal | int` | yes |
| `unit_price` | `Money` | yes |

Properties: `total`

#### `DoctorConsentRequest`

Command for `POST /claims/doctor-consent`.

| Field | Type | Required |
|---|---|---|
| `intervention_code` | `InterventionCode` | yes |
| `request_type` | `DoctorConsentRequestType` | yes |
| `practitioner` | `PractitionerRef` | yes |
| `service_type` | `ServiceType | None` | no |
| `emergency_claim_id` | `str | None` | no |

#### `MedicationOrder`

One prescribed medication (an `items[]` entry of `POST /prescriptions`).

| Field | Type | Required |
|---|---|---|
| `generic_concept_code` | `str` | yes |
| `dose_quantity` | `Decimal | int` | yes |
| `dose_unit` | `str` | yes |
| `frequency` | `int` | yes |
| `period_unit` | `str` | yes |
| `duration` | `int` | yes |
| `duration_unit` | `str` | yes |
| `start_date` | `date` | yes |
| `end_date` | `date | None` | no |
| `patient_instruction` | `str` | no |
| `additional_instruction` | `str` | no |
| `needs_refill` | `bool` | no |
| `refill_count` | `int` | no |

#### `PrescriptionRequest`

PrescriptionRequest(intervention_code: 'InterventionCode', items: 'tuple[MedicationOrder, ...]', prescriber: 'PractitionerRef | None' = None)

| Field | Type | Required |
|---|---|---|
| `intervention_code` | `InterventionCode` | yes |
| `items` | `tuple[MedicationOrder, ...]` | yes |
| `prescriber` | `PractitionerRef | None` | no |

#### `DispensedProduct`

An `actual_products[]` entry of `POST /prescriptions/dispenses`.

| Field | Type | Required |
|---|---|---|
| `product_code` | `str` | yes |
| `quantity` | `Decimal | int` | yes |
| `price` | `Money` | yes |

#### `DispenseRequest`

DispenseRequest(intervention_code: 'InterventionCode', products: 'tuple[DispensedProduct, ...]', dispensers: 'tuple[PractitionerRef, ...]')

| Field | Type | Required |
|---|---|---|
| `intervention_code` | `InterventionCode` | yes |
| `products` | `tuple[DispensedProduct, ...]` | yes |
| `dispensers` | `tuple[PractitionerRef, ...]` | yes |

#### `EmergencyCase`

Command for `POST /claims/emergency`. `beneficiary` is None for an unidentified patient.

| Field | Type | Required |
|---|---|---|
| `attending` | `PractitionerRef` | yes |
| `reference_number` | `str` | yes |
| `brought_by` | `BroughtBy` | yes |
| `mode_of_arrival` | `ModeOfArrival` | yes |
| `interventions` | `tuple[InterventionCode, ...]` | yes |
| `beneficiary` | `PatientId | None` | no |
| `otp` | `Otp | None` | no |
| `notes` | `str` | no |

#### `ProtocolLine`

Command for `POST /claims/emergency/protocols` — bills a treatment protocol on an emergency claim.

| Field | Type | Required |
|---|---|---|
| `protocol_code` | `ProtocolCode` | yes |
| `intervention_code` | `InterventionCode` | yes |
| `unit_price` | `Money` | yes |
| `quantity` | `int` | no |
| `diagnoses` | `tuple[Icd11Code, ...]` | no |

#### `EmtClaim`

Command for `POST /claims/emt` — the ambulance / EMT provider's claim for an emergency case.

| Field | Type | Required |
|---|---|---|
| `protocol_code` | `ProtocolCode` | yes |
| `case_number` | `str` | yes |
| `practitioner_registration_number` | `str` | yes |
| `provider_registration_number` | `str` | yes |
| `beneficiary` | `PatientId` | yes |
| `otp` | `Otp` | yes |
| `diagnoses` | `tuple[Icd11Code, ...]` | yes |
| `interventions` | `tuple[InterventionCode, ...]` | yes |
| `attachments` | `tuple[Attachment, ...]` | no |

#### `Attachment`

Attachment(filename: 'str', content: 'bytes', document_type: 'DocumentType', content_type: 'str' = 'application/octet-stream')

| Field | Type | Required |
|---|---|---|
| `filename` | `str` | yes |
| `content` | `bytes` | yes |
| `document_type` | `DocumentType` | yes |
| `content_type` | `str` | no |

Properties: `size`

#### `PractitionerRef`

Identifies a doctor by registration number (preferred) or a national identity document.

| Field | Type | Required |
|---|---|---|
| `identification_number` | `str` | yes |
| `identification_type` | `IdentificationType` | yes |
| `regulation_body` | `RegulationBody` | yes |

### 15.3 Enum values

- **`AuthorizationStatus`** (lenient — unknown values allowed): `PENDING` = `PENDING`
- **`BroughtBy`** (strict): `RELATIVE` = `RELATIVE`, `UNKNOWN` = `UNKNOWN`, `SAMARITAN` = `SAMARITAN`, `PARAMEDICS` = `PARAMEDICS`
- **`CancelReason`** (strict): `WRONG_PATIENT` = `WRONG_PATIENT`, `NO_SERVICE_GIVEN` = `NO_SERVICE_GIVEN`, `WRONG_BENEFIT` = `WRONG_BENEFIT`, `EXPIRED_VISIT` = `EXPIRED_VISIT`, `EXHAUSTED_BENEFIT` = `EXHAUSTED_BENEFIT`, `TIME_BARRED` = `TIME_BARRED`, `OTHER_REASONS` = `OTHER_REASONS`
- **`CoverageStatus`** (lenient — unknown values allowed): `COVERED` = `1`
- **`DischargeReason`** (strict): `RECOVERED` = `RECOVERED`, `REFERRED` = `REFERRED`, `DECEASED` = `DECEASED`, `ABSCONDED` = `ABSCONDED`, `OTHER` = `OTHER`
- **`DoctorConsentRequestType`** (strict): `PREAUTH_DOCTOR_APPROVAL` = `PREAUTH_DOCTOR_APPROVAL_REQUEST`, `EMERGENCY_CLAIM_DOCTOR_APPROVAL` = `EMERGENCY_CLAIM_DOCTOR_APPROVAL_REQUEST`, `PRESCRIPTION` = `PRESCRIPTION_REQUEST`
- **`EligibilityStatus`** (lenient — unknown values allowed): `MEMBER_FOUND` = `10`
- **`IdentificationType`** (strict): `NATIONAL_ID` = `National ID`, `ALIEN_ID` = `Alien ID`, `REFUGEE_ID` = `Refugee ID`, `REGISTRATION_NUMBER` = `registration_number`
- **`ModeOfArrival`** (strict): `AMBULANCE` = `AMBULANCE`, `WALK_IN` = `WALK-IN`, `OTHER` = `OTHER`
- **`NextOfKinIdType`** (strict): `NATIONAL_ID` = `National ID`, `CLIENT_REGISTRY_ID` = `ClientRegistry ID`, `BIRTH_NOTIFICATION` = `Birth Notification`, `BIRTH_CERTIFICATE` = `Birth Certificate`, `ALIEN_ID` = `Alien ID`, `REFUGEE_ID` = `Refugee ID`, `MANDATE_NUMBER` = `Mandate Number`, `TEMPORARY_ID` = `Temporary ID`
- **`PaymentMechanism`** (lenient — unknown values allowed): `CAPITATION` = `CAPITATION`, `CASE_BASED` = `CASE BASED`, `FEE_FOR_SERVICE` = `FEE FOR SERVICE`, `PER_DIEM` = `PER DIEM`
- **`ServiceType`** (strict): `CAPITATION` = `CAPITATION`, `OUTPATIENT` = `OUTPATIENT`, `INPATIENT` = `INPATIENT`, `EMERGENCY` = `EMERGENCY`
- **`DocumentType`** (strict): `BIO_DETAILS` = `BIO_DETAILS`, `BIRTH_NOTIFICATION` = `BIRTH_NOTIFICATION`, `CARE_PLAN` = `CARE_PLAN`, `CASE_NOTE` = `CASE_NOTE`, `CASE_SUMMARY` = `CASE_SUMMARY`, `CERTIFIED_BURIAL_PERMIT` = `CERTIFIED_BURIAL_PERMIT`, `CERTIFIED_COPY_OF_DECEASED_ID` = `CERTIFIED_COPY_OF_DECEASED_ID`, `CLAIM_FORM` = `CLAIM_FORM`, `COVER_LETTER_FROM_EMPLOYER` = `COVER_LETTER_FROM_EMPLOYER`, `CRITICAL_CARE_UNIT_CASE` = `CRITICAL_CARE_UNIT_CASE`, `CT_SCAN` = `CT_SCAN`, `DEATH_NOTICE` = `DEATH_NOTICE`, `DIALYSIS_CHART` = `DIALYSIS_CHART`, `DISCHARGE_SUMMARY` = `DISCHARGE_SUMMARY`, `ENTRY_EXIT_VISA_STAMP` = `ENTRY_EXIT_VISA_STAMP`, `FINAL_BILL` = `FINAL_BILL`, `IMAGING_ORDER` = `IMAGING_ORDER`, `IMAGING_REPORT` = `IMAGING_REPORT`, `INVOICE` = `INVOICE`, `LAB_ORDER` = `LAB_ORDER`, `LAB_RESULTS` = `LAB_RESULTS`, `MAGNETIC_RESONANCE_IMAGING` = `MAGNETIC_RESONANCE_IMAGING`, `MEDICAL_REPORT` = `MEDICAL_REPORT`, `OTHER` = `OTHER`, `POST_SERVICE_IMAGING_REPORT` = `POST_SERVICE_IMAGING_REPORT`, `PRE_SERVICE_IMAGING_REPORT` = `PRE_SERVICE_IMAGING_REPORT`, `PREAUTH_FORM` = `PREAUTH_FORM`, `PRESCRIPTION` = `PRESCRIPTION`, `REQUEST_FORM_BY_RELEVANT_CONSULTANT` = `REQUEST_FORM_BY_RELEVANT_CONSULTANT`, `RHESUS_FACTOR` = `RHESUS_FACTOR`, `THEATRE_NOTES` = `THEATRE_NOTES`
- **`RegulationBody`** (strict): `KMPDC` = `KMPDC`, `COC` = `COC`, `NCK` = `NCK`

---

## Design in one paragraph

The server owns the claim: you open a *virtual claim*, receive a `consent_token`, mutate the claim
call by call, then submit. The SDK mirrors that faithfully — it holds **snapshots**, not a local
state machine — and only rejects locally what the server will certainly reject. Reads are retried
with backoff; `submit` is attempted exactly once. It **stores nothing**: no database, no polling, no
background tasks — your `on_event` hook is where audit logging and metrics live. Layers follow Clean
Architecture and are enforced by `import-linter`. Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

Treat the `consent_token` like a password — it lets anyone bill against that patient's visit. Persist
`token.value`, never `str(token)`, which is redacted on purpose.

## Develop

```bash
make install      # venv + editable install with dev extras
make check        # ruff, mypy --strict, import-linter, pytest (≥ 90 % coverage)
make live         # RUN_LIVE=1: smoke tests against DHA UAT (needs .env)
```

## License

Apache-2.0
