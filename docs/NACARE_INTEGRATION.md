# Using `sha-claim` inside NaCare (`Nacare/backend`)

*Plan, 2026-09-20. Additive only: no existing DHA file is removed or modified until the product team retires it.*

## 0. What is already there

`Nacare/backend` has a hand-rolled DHA integration:

| Existing | Lines | Role |
|---|---|---|
| `app/gateways/dha_gateway.py` | 328 | `IDHAHIEGateway` ABC, ~55 methods returning `Dict[str, Any]` |
| `app/infrastructure/dha_http_adapter.py` | 1013 | httpx calls, own token cache, own error mapping, `X-Facility-Id` headers, audit → `hie_logs` |
| `app/use_cases/dha_claims/*` | 8 files | thin pass-throughs to the gateway (dicts in, dicts out) |
| `app/routes/claims.py`, `app/routes/hie.py` | 1124 + 261 | FastAPI routes at `/api/v1/claims/dha/...` |
| `app/domain/entities/claim_session.py`, `value_objects/dha_consent.py`, `policies/dha_billing_policy.py`, `value_objects/pmf_tariff.py` | | a local claim state machine + rules that duplicate server knowledge |

It works, and it also encodes things the SDK now owns better: typed results instead of dicts, spec-drift
tests, submit-once, error unwrapping, redaction, the CAPITATION rule. The plan is a **strangler**: build
the SDK-backed path beside the old one under a new URL prefix, move the frontend over screen by screen,
and let the old path fall silent. Nothing is deleted in this plan.

Three facts from the probe that shape the plan:

1. **`POST /claims/otp` exists** (the old adapter uses it; the eclaims portal doesn't list it) and on
   **UAT it returns the OTP in the response body**. This unblocks live end-to-end testing (Q11) and is
   the first thing to add to the SDK.
2. Client-registry endpoints (`GET /patients`, `GET /patients/contacts`, `GET /professionals`,
   `GET /facilities/search`) exist on UAT under the same base URL but are not on the eclaims pages.
   NaCare uses them for lookups. → SDK `registries` resource, after (1).
3. The old adapter sends `X-Facility-Id` / `X-Facility-Id-Type: fr-code` on every call. UAT accepts
   calls **with or without** them; the token already carries `facility_id`. Keep as an optional SDK
   setting for multi-facility tenants, default off.

## 1. Layout — agreed: a `sha/` sub-package per layer

```
app/
├── domain/sha/
│   └── claim_journey.py        # NaCare's *stateful* record of a visit (see §3). The only new domain code.
├── gateways/sha/
│   ├── journey_repository.py   # port: persist/load ClaimJourney
│   └── event_sink.py           # port: persist SDKEvent (audit)
├── use_cases/sha/
│   ├── check_eligibility.py
│   ├── start_visit.py          # authorize → (OTP) → open_visit → persist journey
│   ├── build_claim.py          # add_line / add_diagnosis / attach …  → refresh snapshot
│   ├── finalise_claim.py       # preview → blockers → submit (once) → persist
│   ├── track_claim.py          # payer_status / preauths → persist state change
│   └── …emergency, preauth, prescriptions
├── infrastructure/sha/
│   ├── client.py               # ONE AsyncSHAClient for the app lifetime (FastAPI lifespan) + settings mapping
│   ├── event_sink.py           # SDKEvent → existing `hie_logs` table (reuses crud.create_hie_log)
│   ├── journey_repository.py   # SQLAlchemy impl; consent_token encrypted at rest
│   └── errors.py               # SHAClaimError → HTTPException mapping (one place)
├── routes/sha/
│   ├── eligibility.py          # /api/v1/sha/eligibility/…
│   ├── consent.py              # /api/v1/sha/consent/…
│   ├── claims.py               # /api/v1/sha/claims/…
│   ├── emergency.py            # /api/v1/sha/emergency/…
│   └── schemas.py              # response models (thin: dataclasses → pydantic)
└── models.py                   # + SHAClaimJourney, (hie_logs already exists)
```

**One deliberate exception to "use cases depend only on ports":** NaCare use cases import
`sha_claim` types (`AsyncSHAClient`, `ClaimSession`, `VirtualClaim`, …) directly. Re-declaring an
`ISHAGateway` in front of the SDK would re-wrap 49 typed operations in dicts and throw away exactly
what the SDK provides. The SDK *is* the port: it exposes `Protocol`s, every collaborator is injectable,
and tests use `respx` or a fake `ClaimGateways`. Treat it like SQLAlchemy — a boundary library, not
business logic. The old `IDHAHIEGateway` stays untouched for the old routes.

## 2. Routes — agreed: `/api/v1/sha/**`

Old routes stay at `/api/v1/claims/dha/**`. New ones:

| Route | Use case | SDK call |
|---|---|---|
| `GET  /api/v1/sha/eligibility?id_number&id_type` | `CheckEligibility` | `sha.eligibility.check` |
| `GET  /api/v1/sha/eligibility/{cr}/interventions?sub_benefit` | | `sha.eligibility.interventions` |
| `POST /api/v1/sha/consent/authorize` | `StartVisit.authorize` | `sha.consent.authorize` → journey `AUTHORIZING` |
| `POST /api/v1/sha/consent/otp` | | `sha.consent.send_otp` *(after SDK adds it)* |
| `POST /api/v1/sha/claims` `{journey_id, otp}` | `StartVisit.open` | `sha.claims.open_visit` → journey `OPEN`, token stored encrypted |
| `POST /api/v1/sha/claims/{journey_id}/diagnoses` | `BuildClaim` | `session.add_diagnosis` |
| `POST /api/v1/sha/claims/{journey_id}/lines` | | `session.add_line` |
| `POST /api/v1/sha/claims/{journey_id}/attachments` (multipart) | | `session.attach` |
| `GET  /api/v1/sha/claims/{journey_id}/preview` | `FinaliseClaim.preview` | `session.preview` + `submission_blockers()` in the response |
| `POST /api/v1/sha/claims/{journey_id}/submit` | `FinaliseClaim.submit` | `session.submit` → journey `SUBMITTED` (or `SUBMIT_UNKNOWN` → preview) |
| `POST /api/v1/sha/claims/{journey_id}/close` | | `session.close` → `CLOSED` |
| `GET  /api/v1/sha/claims/{journey_id}/payer-status` | `TrackClaim` | `session.payer_status` |
| `POST /api/v1/sha/claims/{journey_id}/preauths` … | | `session.request_preauth` … |
| `POST /api/v1/sha/emergency` | | `sha.emergency.open_case` |

Routes are keyed by **NaCare's `journey_id`, never by `consent_token`**. The token is a credential;
it lives encrypted in the DB and is loaded by the use case via `sha.claims.resume(token)`. It should
never appear in a URL, a log line, or a browser.

## 3. Persistence — `ClaimJourney` (this is where NaCare's state lives; the SDK has none)

```python
@dataclass
class ClaimJourney:
    journey_id: UUID
    patient_cr: str  # PatientId.value
    encounter_id: str  # NaCare's own encounter / FHIR Encounter id
    service_type: str
    state: JourneyState  # AUTHORIZING → OPEN → SUBMITTED | CLOSED | SUBMIT_UNKNOWN
    consent_token_enc: bytes | None  # encrypted; decrypt only inside the repository
    authorization_guid: str | None
    claim_guid: str | None
    invoice_number: str | None
    last_snapshot: dict | None  # dataclasses.asdict(VirtualClaim) from the last preview/submit
    last_payer_state: str | None
    created_at / updated_at
```

The existing `domain/entities/claim_session.py` has a richer local model (line items, diagnoses,
totals). Don't extend it for the SDK path: the SDK path takes those from the server snapshot
(`VirtualClaim`) so they can't drift from what SHA will pay. `ClaimJourney` stores *identity and
state*, not a second copy of the claim.

Audit: `infrastructure/sha/event_sink.py` writes every `SDKEvent` to the existing `hie_logs` table,
so the audit trail is continuous with the old adapter's `_log_audit`.

## 4. Wiring

```python
# infrastructure/sha/client.py
from sha_claim import AsyncSHAClient, SHASettings, Environment


def build_settings() -> SHASettings:  # no env renames: map DHA_* → SHASettings
    return SHASettings(
        client_id=settings.dha_client_id,
        client_secret=settings.dha_client_secret,
        base_url=settings.dha_base_url.removesuffix("/api/v1"),
        environment=Environment.UAT if "ilm-dev" in settings.dha_base_url else Environment.PRODUCTION,
    )


# main.py lifespan
@asynccontextmanager
async def lifespan(app):
    app.state.sha = AsyncSHAClient(build_settings(), on_event=HIELogEventSink(SessionLocal).write)
    yield
    await app.state.sha.aclose()


# routes/sha/deps.py
def get_sha(request: Request) -> AsyncSHAClient:
    return request.app.state.sha
```

One client per process (it owns a connection pool and the token cache). Not one per request — the
old adapter did that and re-fetched tokens.

## 5. Error mapping (one function, `infrastructure/sha/errors.py`)

| SDK error | HTTP | Body |
|---|---|---|
| `RequestValidationError` | 422 | `violations[]` |
| `BadRequestError` | 400 | `message`, `trace_id` |
| `PermissionDeniedError` | 403 | `trace_id` |
| `NotFoundError` | 404 | |
| `AuthenticationError` | 502 | "SHA credentials rejected" + `trace_id` (never the token) |
| `RateLimitedError` | 429 | `Retry-After` |
| `TransportError` | 503 | `trace_id` |
| `SubmissionOutcomeUnknownError` | 409 | "submission outcome unknown — journey marked SUBMIT_UNKNOWN; call preview" |
| `UnexpectedResponseError` | 502 | |

## 6. Install

Until `sha-claim` is on PyPI, add to `requirements.txt`:
```
sha-claim @ git+ssh://git@<host>/<org>/sha_claim.git@<tag>
```
or for local development `pip install -e ../../sha_claim`. Pin a tag; the SDK is `0.x`.

## 6a. Status — Stage 1 shipped (2026-09-20)

Live-verified through the FastAPI app against UAT: eligibility → interventions → `POST /consent/otp` (clears
dangling PENDING authorizations, sends OTP, opens a journey) → `POST /claims/{journey}/open` (verifies OTP,
persists the journey with the consent token Fernet-encrypted, snapshot with the token redacted) →
`GET /claims`, `GET /consent/authorizations/{cr}`. Every SDK HTTP attempt lands in `hie_logs` as `SHA_*`.
Files: `app/{domain,gateways,use_cases,infrastructure,routes}/sha/`, `models.SHAClaimJourney`,
migration `a1c3e5f7b9d1`, `tests/sha/`. Nothing legacy touched except `main.py` (lifespan + 3 `include_router`).

**Shared journey state (2026-09-21).** Reception is many people at many desks, so the browser never holds the
journey. `GET /claims/current?patient_cr=` returns the one journey still in progress (`OTP_SENT | OPEN |
SUBMIT_UNKNOWN`, newest first) or `null`; the frontend reads it through TanStack (`useShaJourney`: refetch on
focus, 15 s poll while `OTP_SENT`, invalidated after every mutation). Two rules keep "current" single-valued:
a new OTP marks older `OTP_SENT` journeys for the patient `CLOSED` (superseded), and `POST /consent/otp` is
refused with 409 — before any DHA call — while a journey is `OPEN`/`SUBMIT_UNKNOWN`, because DHA's
open-visit is idempotent and would silently attach a second journey to the same invoice. Verified live: desk A
sends the OTP, desk B (empty browser) sees `OTP_SENT` and opens the visit, desk C's reload sees `OPEN`.
UAT note: member `123456` (`CR5274957287918-1`) has no phone contact on DHA's side (`contact id 0 doesn't
exist`), so OTP tests use `CR7678914660684-5`.

**Check-in = start of the SHA visit (2026-09-21).** SHA is opt-in per visit by picking a scheme tile; then ≥1
intervention, OTP sent, OTP typed → the Check-In button opens the SHA visit first (fail-fast), creates the
Encounter with `sha-journey-id`/`sha-scheme` extensions, and `POST /claims/{id}/encounter` binds it. The journey
also stores `scheme`/`scheme_policy_number` (migration `b2d4f6a8c0e2`). **Emergency:** picking only ECCIF
interventions (`InterventionCoverage.is_emergency`, SDK 0.1.8) — or an Emergency encounter class — switches to
`POST /api/v1/sha/emergency/open` (no OTP; attending doctor's HWR registration + brought_by/mode_of_arrival;
notes defaulted). Contract-tested; not live-verifiable from the UAT facility (not accredited for emergency care,
see WORKFLOWS §9.7). Errors reach the desk as plain language via `infrastructure/sha/friendly.py`
(`{code, message, hint, technical, trace_id}`).

Two SDK defects found and fixed by this stage: `slots=True` dataclasses used zero-arg `super()` (breaks on
Python < 3.14); `ConsentToken` serialised to its raw value in snapshots (now redacted).

**Stage 2 & Production Hardening (2026-11-20, SDK v0.1.57):**
- Full claim lifecycle delivered: diagnoses, billing lines, line resubmission (`resubmit_lines()`), attachments, doctor registration checks, preview + `submission_blockers`.
- **Inpatient discharge enforcement:** Inpatient claims submit exclusively via `POST /claims/discharge` (never `submit()`), with optional biometric authorization GUID (`discharge_auth_guid`) and consent exemption on line rework (`resubmission=True`).
- **Single per-diem rule:** ICU/HDU/NICU critical care bed tariffs enforce at most one claim line per diem.
- **Biometrics & Minors:** Station-based biometric fingerprint capture via `sha.biometrics` and `CaptureStation` integrated for minors and patients unable to provide national ID.
- **Dual Gateway (`sha_claim` + `smart_access`):** Private insurer claims (Jubilee, APA, Britam, etc.) routed through `smart_access` using `AsyncSmartClient` and `SmartClaimSession` alongside public DHA AfyaConnect claims.

## 7. Delivery status

| Step | Scope | Status |
|---|---|---|
| A | SDK: `consent.send_otp()`, multi-facility headers, full lifecycle live on UAT | ✅ Completed |
| B | NaCare: `infrastructure/sha/client.py`, event sink → `hie_logs`, error mapping, `/api/v1/sha/eligibility/*` | ✅ Completed |
| C | NaCare: `ClaimJourney` model + migration, consent + open-visit routes | ✅ Completed |
| D | NaCare: build / preview(+blockers) / submit / close / payer-status / line resubmission | ✅ Completed |
| E | NaCare: preauth, SHR clinical bundles, callbacks, emergency routes | ✅ Completed |
| F | NaCare: Smart Access integration for private health insurers | ✅ Completed (v0.1.57) |
| G | Frontend: all hospital billing & check-in screens active on `/api/v1/sha/**` | ✅ Active in Production |

## 8. What the old code does that the new path must not lose

- Audit rows in `hie_logs` per call → covered by `on_event` sink.
- `DHA_DEFAULT_FACILITY_FR_CODE` header → optional SDK setting (step A).
- `/claims/otp` send-OTP → step A.
- Registry lookups (`search_patient`, `search_practitioner`, `search_facility`) → step G; until then the
  old routes remain the way to do them.
- `dha_claims_base_url` (`qa-mis.apeiro-digital.com`) is declared but **never used** by the adapter
  (only assigned). Nothing to carry over.
