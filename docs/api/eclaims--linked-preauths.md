# Linked pre-auths — inpatient stays (DHA, 2026-12-23)

> **Source:** DHA's workflow guide, circulated with the inpatient-claims notice of 2026-12-23
> (https://claude.ai/artifact/3UX2vLYa4Fqqh57BPYXyFZ). The page is not part of the developer portal, so it
> is not in [spec/](spec/) and `test_spec_drift` does not see it. **This copy was rebuilt from notes taken
> while reading it, not saved byte for byte.** Endpoints, field names and quoted error texts were checked
> one by one; prose is paraphrased. Shapes are pinned by `tests/contract/adapters/test_linked_preauths.py`.

First applies to POMSF's `PMF-07-001` (Management of medical cases). Any intervention whose visit entry
reports `links_approved_preauths: true` follows these rules.

## The idea

The admission pre-auth covers the first nights. Every further night needs an **extension** pre-auth. The
pre-auths of one stay form a **chain**, and each approved extension carries the chain's running total. So
**bill each chain once, against its latest approved pre-auth**: the `FINALISED` one with the highest
`approvalSequence`.

## Workflow

| Step | Call | Notes |
|---|---|---|
| 1. Start visit | `POST /api/v1/claims/visit` (JSON) | `service_type: INPATIENT`, `patient_id`, `intervention_codes`, `otp`. The intervention reports `links_approved_preauths: true`. |
| 2. Raise pre-auths | `POST /api/v1/preauths` (multipart) | Admission needs no extension documents. An extension needs `CASE_SUMMARY` **and** `PROFORMA_INVOICE` in `attachments`. There is **no** parent-pre-auth field: the chain is implied by the visit (`consent_token`) and `intervention_code`. |
| 3. Read the chain | `GET /api/v1/preauths?consent_token=…&intervention_code=…&ordering=approval_sequence` | Each row carries `approvalSequence`, `status`, `finalApprovedAmount`. |
| 4. Bill | `POST /api/v1/claims/lines` | `consent_token`, `intervention_code`, `unit_price`, `quantity`, **`preauth_guid`** = the latest `FINALISED`. **Send no line dates**: the line takes `bill_from`/`bill_to` from the pre-auth. |
| 5. Preview | `POST /api/v1/claims/preview` | |
| 6. Discharge | `POST /api/v1/claims/discharge` | `discharge_date`, `invoice_number`, `discharge_reason`, `discharge_status`, `otp`. |
| Switch | `POST /api/v1/claims/interventions/switch` | `existing_intervention_code`, `new_intervention_code`, **`retain_bill_items: true`** (false silently deletes the old lines), `bill_from`, `bill_to`. Response: `{"message": "intervention switched successfully"}`. |
| Cancel | `POST /api/v1/preauths/cancel` | `consent_token`, `intervention_code`, `preauth_guid`. Without `preauth_guid` the first cancellable pre-auth is chosen. |

## The eight chain rules

1. An extension's `service_start` is replaced by the chain's start (sent 22 Nov, returned 20 Nov).
2. Admission night limits: 3 nights at KEPH levels 3 and 4, 5 at level 5, 7 at level 6.
3. Each extension's `service_end` must be later than the previous approved end.
4. Extensions need `CASE_SUMMARY` and `PROFORMA_INVOICE`.
5. An extension carries the previous approval forward as one item (4,000 + 4,000 → `unitPrice` 8,000).
6. On approval, the previous pre-auth becomes `FINALISED_UTILISED`.
7. Only one pre-auth per chain may be in review. A second POST returns the pending one with HTTP 200.
8. Switching away ends the chain; switching back starts a new one at sequence 1.

## Statuses

| Status | Meaning |
|---|---|
| `PENDING_DOCTOR_APPROVAL` | The named doctor must confirm. |
| `ACTIVE` | With the payer. |
| `CLARIFICATION_AFTER_AUTOMATIC_CHECKS` | Fix what the note says and re-POST; the guid stays the same. |
| `FINALISED` | Approved and live: bill against it. |
| `FINALISED_UTILISED` | Superseded by a later approval in the chain: **never bill**. |
| `REJECTED` | Raise a new pre-auth. |
| `CANCELLED` | The previous approved pre-auth becomes live again. |

## Early-discharge calculator

Call **after discharge and before submitting**, when the patient left before the authorised end date.

- **Path:** the guide's curl example uses
  `https://ilm-dev.dha.go.ke/uat-middleware/api/v1/claims/early-discharge/calculate`. Its heading prints the
  singular `/api/v1/claim/early-discharge/calculate` on `<claims-engine-host>`. The SDK uses the plural on
  the normal base URL; **confirm on UAT**.
- **Request (JSON, camelCase):** `preAuthClaimId` (an approved pre-auth's guid), `actualDischargeDate`
  (`yyyy-MM-dd`), optional `admissionDate` (must match SHA's exactly).
- **Response (200, KES):** `interventionCode`, `amountToBill`, `originalPreAuthAmount`, `originalFirstCharge`,
  `revisedFirstCharge`, `firstChargeReduction`, `firstChargeType` (`THRESHOLD` | `PER_DIEM` | `UNCHANGED` |
  `NONE`), `authorizedPerDiemDays`, `actualPerDiemDays`, `authorizedDischargeDate`, `actualDischargeDate`,
  `civilServant`.
- **Formula:** `amountToBill = originalPreAuthAmount - (originalFirstCharge - revisedFirstCharge)`. Days
  exclude the discharge day, minimum 1. Worked example: 100,000 - (40,000 - 15,000) = 75,000.
- Bill `amountToBill` on the line; for PMF it is the whole amount, not the SHIF share.
- **Errors:** HTTP 400 `CLAIM-400`: pre-auth not found, not approved, discharge after the authorised end,
  discharge before admission, admission date mismatch, multi-service pre-auth, missing SHIF tariff. 401
  unauthenticated.

## Error texts (verbatim)

- `Kindly bill <name> (<code>) against its latest approved preauth <guid> before discharging.` (inside
  `failed to discharge patient: …`; read back by `unbilled_chain_in`)
- `Kindly note can not add virtual claim line, there is no approved preauth for intervention <name>(PMF-07-001)`
- `Linked preauth <guid> was not found.`
- `Adding KSH 9,000.00 will amount to KSH 9,000.00 which exceeds the approved preauthorization.`
- `AuthorizationIntervention not found.`
- `Kindly note, preview the claim first before submission.`
- `Kindly note, you can not discharge on a future date.`
- `Cannot submit the length of stay extension, missing the following documents <documents>`
- `Actual discharge date <date> cannot be after the authorized preauthorization end date <date>.`
- `Authentication is required.` (401)

## Worked examples in the guide

1. One admission, 20–21 Nov, 4,000.
2. Admission plus one extension, 20–23 Nov: billed once as 8,000 against the extension.
3. A stay interrupted by surgery (`SHA-19-080`) on 24 Nov, then a second `PMF-07-001` chain 25–28 Nov.
   Claim items: chain 1 at 8,000, the surgery, chain 2 at 6,000.

## In the SDK

| Guide | SDK |
|---|---|
| `links_approved_preauths` | `ClaimIntervention.links_approved_preauths` |
| `approvalSequence`, `FINALISED_UTILISED` | `Preauthorization.approval_sequence`, `.is_utilised`; `PreauthStatus.FINALISED_UTILISED`; `is_approved` is False for it |
| Read the chain | `session.preauths(intervention)` |
| Latest `FINALISED` | `latest_billable_preauth(preauths, code)`, `billable_preauths(...)` (one per chain) |
| `preauth_guid` on a line | `session.add_line(..., preauth_guid=...)`; refuses `charge_date` with it |
| `preauth_guid` on cancel | `session.cancel_preauth(code, preauth_guid=...)` |
| Early discharge | `session.early_discharge_quote(guid, discharge_date, admission_date=...)` → `EarlyDischargeQuote` |
| Discharge refusal | `unbilled_chain_in(message)` → `UnbilledChain(intervention_code, intervention_name, preauth_guid)` |
