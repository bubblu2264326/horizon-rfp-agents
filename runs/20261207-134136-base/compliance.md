# AI use and compliance — run 20261207-134136-base

- **Residency profile:** `global` — Development and synthetic data. Any processing region. Training-on-data providers are tolerated up to `confidential` (and flagged in the compliance report); personal data is refused by every endpoint that is not cleared for it.
- **Tenant:** — (home region not set); actor system
- **Highest data class processed:** confidential; personal data sent to models: no
- **Human review:** not_required
- **Audit chain:** 246 records, head `aeddc5f0e39aae6f3979175e516e85519414684b3f6e4eb1127d24390d2fa8ba` (SHA-256); verify with `horizon audit verify 20261207-134136-base`

## AI register (models used)

| Endpoint | Operator | Model | Region | In GCC | Trains on prompts | Roles | Data classes | Live | Cached | Failed |
|---|---|---|---|---|---|---|---|---|---|---|
| deepseek | DeepSeek API (Hangzhou DeepSeek AI) | deepseek-flash | CN | no | unknown | research, strategy | confidential | 67 | 29 | 0 |
| gemini | Google Gemini API (AI Studio, free tier) | gemini-4-hydrogen | GLOBAL | no | true | judge | confidential | 6 | 10 | 53 |
| gemini | Google Gemini API (AI Studio, free tier) | gemini-3.5-flash-lite | GLOBAL | no | true | judge, verifier | confidential | 56 | 3 | 11 |

## Inputs and classification

- rfp: **confidential**
- revision_request: **confidential**
- evidence_pack: **public**
- business_case_assumptions: **confidential**
- benchmarks: **public**

## Redaction

Enabled: yes. Engine: regex + checksum (Luhn, ISO 13616) v1; names by honorific/field/tenant list. Items masked: 0  across 0 call(s). Placeholders are restored in outputs from an in-memory vault that is never persisted.

_Limitations:_ Structured identifiers (email, GCC phone, Saudi ID/Iqama, Emirates ID, IBAN, card, secrets) are detected with checksums. Person names are caught only with an honorific, a labelled field or a tenant-supplied list; bare names in free text may pass through.

## Policy decisions

Route decisions: {"unavailable": 244, "allowed": 486}. Refused calls: 0.

## Findings

- **warning** `TRAINING_PROVIDER`: deepseek (DeepSeek API (Hangzhou DeepSeek AI)) may use prompts for training (training_on_data=unknown); acceptable for synthetic or public data only.
- **warning** `TRAINING_PROVIDER`: gemini (Google Gemini API (AI Studio, free tier)) may use prompts for training (training_on_data=true); acceptable for synthetic or public data only.
- **warning** `OUTSIDE_GCC`: deepseek processes in CN (outside the GCC). Not suitable for GCC client data without a transfer basis; use residency 'gcc'.
- **warning** `OUTSIDE_GCC`: gemini processes in GLOBAL (outside the GCC). Not suitable for GCC client data without a transfer basis; use residency 'gcc'.
- **info** `NO_HUMAN_GATE`: Release did not require human approval (set HORIZON_REQUIRE_APPROVAL=1 for client work).
- **info** `AUDIT_UNKEYED`: Audit chain uses plain SHA-256; set HORIZON_AUDIT_KEY for an HMAC-keyed chain.

## Framework mapping

| Framework | Requirement | Status | Evidence |
|---|---|---|---|
| DIFC DP Regulation 10 | Register of AI systems used, with purpose and processing location | met | compliance.json `models` + audit.jsonl |
| DIFC DP Regulation 10 | Notice and explainability to the recipient | met | compliance appendix slide (`slide`), trace.html evidence trail |
| DIFC DP Regulation 10 | Human oversight before outputs are relied on | partial | `human_review` |
| DIFC DP Regulation 10 | Autonomous Systems Officer for high-risk processing | client | deployer's organisational duty |
| SDAIA AI Ethics Principles | Privacy & security: minimise personal data sent to models | met | `redaction` |
| SDAIA AI Ethics Principles | Accountability & transparency: traceable decisions | met | hash-chained audit log, `policy.decisions` |
| KSA PDPL / UAE PDPL | No cross-border transfer of personal data without a legal basis | met | personal data sent: no |
| KSA PDPL / UAE PDPL | DPA, sub-processor list, SCCs, controller-register filing | client | contractual; see docs/compliance.md |

_Status `client` = the client's or deployer's responsibility (contracts, officers, filings); see docs/compliance.md. This report is generated from the run's audit log and is not legal advice._
