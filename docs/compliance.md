# Compliance: model routing, data residency and the AI register

How Horizon keeps GCC client data where it is allowed to be, what it records about every model call, and
what stays the client's (or deployer's) responsibility. Code: `src/horizon_rfp_agents/gateway/` and
`src/horizon_rfp_agents/compliance/`. Legal statements come from the research notes of 6 Dec 2026
(`research_notes/AI consulting proposal systems GCC/gcc_domain_compliance.md`); most rest on secondary
sources and are marked **(unverified)** where the notes flag them. This is engineering documentation, not
legal advice: check the regulator's text before a statement goes on a client slide.

---

## 1. What happens on every model call

```
agent ── LLM.structured(agent, purpose, spec, system, user, schema)
           │ 1 classify    input class (RFP → confidential) → payload class
           │ 2 redact      emails, GCC phones, Saudi ID/Iqama, Emirates ID, IBAN, cards, secrets, names → [[KIND_n]]
           │ 3 route       residency profile + tenant → ordered endpoints; each checked by policy.check()
           │               none allowed → PolicyViolation (nothing leaves the process)
           │ 4 cache       key = hash(model, effort, redacted system, redacted messages, temperature)
           │ 5 call        retries (full-jitter backoff) + per-endpoint circuit breaker + timeout, then next endpoint
           │ 6 restore     placeholders → values (secrets stay masked); validate against the schema
           │ 7 record      ledger (cost.json) + hash-chained audit.jsonl + session summary
           ▼
run end ── compliance.json / compliance.md (AI register), approval gate if required
```

The default configuration (`HORIZON_RESIDENCY=global`, no gateway) reproduces the original behaviour
byte for byte: same providers, same prompts, same cache keys. A test replays the shipped recording
through the whole compliance layer and requires every call to hit the cache
(`tests/test_compliance.py::test_recorded_run_replays_fully_through_the_compliance_layer`).

## 2. Data classification

`compliance/classification.py`. Four ordered classes, in the spirit of Saudi NDMO's "classify first, then
decide where data may go" (residency in KSA now follows NDMO classification rather than NCA CCC
in-Kingdom subcontrols, research notes B1; secondary source):

| Class | Examples | Default for |
|---|---|---|
| `public` | evidence pack, benchmarks, public web | `evidence`, `public_web`, `benchmark`, `prompt_template` |
| `internal` | model output about the client | `generated` |
| `confidential` | RFP, client uploads, store KPIs, supplier terms | `rfp`, `client_upload`, `revision_request`, `business_case`, **any unknown kind** (fail closed) |
| `personal` | loyalty / CRM / employee extracts, anything with residual PII | `customer_extract` |

A prompt carries the highest class of its inputs. Every agent prompt includes RFP content, so the run's
base class is `confidential` (`ComplianceSession.base_class`); a caller can pass
`structured(..., data_class="public")` for a prompt built only from public material. If PII is found
and redaction is **off**, the payload becomes `personal`.

**Judgement call.** A payload whose identifiers were tokenised is treated as `confidential`, not
`personal`: the mapping never leaves the process, so the model provider cannot re-identify anyone.
Under GDPR-style laws pseudonymised data can still be personal data for the controller; a client DPO who
prefers the stricter reading should set `HORIZON_REDACTION=off` for personal extracts (then the payload
is classed `personal` and routed only to in-country, no-training endpoints), or tag the input
`customer_extract`.

## 3. Residency-aware routing

### 3.1 Policy file

`gateway/policy.yaml` (override with `HORIZON_POLICY_FILE`). Endpoints declare **facts**, residency
profiles declare **rules** and **routes**:

```yaml
endpoints:
  humain-gpt-oss:
    provider: openai_compat          # deepseek | gemini | openai_compat
    base_url: ${HUMAIN_BASE_URL}     # unset → "not configured", skipped and logged
    model: ${HUMAIN_MODEL:-openai/gpt-oss-120b}
    region: SA                       # where prompts are PROCESSED (GLOBAL = anywhere)
    training_on_data: false          # true | false | unknown (unknown is enforced as true)
    max_data_class: personal         # highest class the contract clears it for
residency:
  gcc:
    allowed_regions: [SA, AE, QA, BH, OM, KW]
    personal_regions: [home]         # personal data only in the tenant's home country
    allow_training_up_to: none       # never send data to a provider that may train on it
    routes: {research: [gateway, humain-gpt-oss, core42-gpt-oss, oci-abudhabi-gpt-oss], ...}
```

Shipped endpoints (in-region URLs are placeholders you set by environment):

| Endpoint | Operator | Region | Trains on prompts | Cleared up to | Notes |
|---|---|---|---|---|---|
| `deepseek` | DeepSeek API | CN | unknown → treated as yes | confidential | development only; never personal data (B1, B4) |
| `gemini` | Gemini API free tier | GLOBAL | yes | confidential | free-tier prompts may be used to improve Google products ([Gemini API terms](https://ai.google.dev/gemini-api/terms-archive/terms_05_20_25); [rate limits](https://ai.google.dev/gemini-api/docs/rate-limits)) |
| `gateway` | LiteLLM / Cloudflare AI Gateway | `LLM_GATEWAY_REGION` (default GLOBAL) | `LLM_GATEWAY_TRAINING` (default unknown) | `LLM_GATEWAY_MAX_CLASS` | alias per role: `horizon-<role>` |
| `humain-gpt-oss` | HUMAIN / Groq, Dammam | SA | no | personal | gpt-oss in sovereign Saudi DCs ([Arab News](https://www.arabnews.pk/node/2610991/business-economy); secondary) |
| `core42-gpt-oss` | Core42 Compass | AE | no | personal | gpt-oss-120B hosted in UAE ([Core42](https://www.core42.ai/compass/documentation/compass-models)) |
| `oci-abudhabi-gpt-oss` | OCI Generative AI | AE | no | personal | dedicated clusters in Abu Dhabi ([OCI](https://docs.oracle.com/iaas/releasenotes/generative-ai/gpt-oss-abudhabi.htm)) |
| `falcon-arabic` | self-hosted vLLM, Falcon-H1 Arabic | AE (configurable) | no | personal | Arabic-capable; leads the Open Arabic LLM Leaderboard ([TII/HF](https://huggingface.co/blog/tiiuae/falcon-h1-arabic)) |
| `jais-arabic` | self-hosted vLLM, Jais 2 | AE (configurable) | no | personal | Arabic-capable (Jais 2 size: single secondary source) |

"No training" and "cleared for personal" on in-region endpoints are **contract assumptions**: they hold
only once a DPA with a no-training clause is signed with that operator (see section 9). Prices on
in-region endpoints are indicative placeholders.

Profiles:

| Profile | Allowed regions | Personal data | Training providers | Routes |
|---|---|---|---|---|
| `global` (default) | any | anywhere an endpoint is cleared for it (none of the dev providers is) | tolerated up to `confidential`, flagged in the report | gateway if configured, else the dev profile's DeepSeek writer / Gemini judge |
| `gcc` | SA, AE, QA, BH, OM, KW | tenant home country only | never | gpt-oss in KSA/UAE; judge on a different family (Falcon-H1 / Jais) |
| `gcc-sa` | SA only | SA only | never | HUMAIN only (for the strictest reading, e.g. if the 2026 SDAIA draft is finalised) |

Personal data from Saudi Arabia sent to a UAE endpoint is still a cross-border transfer, which is why
`gcc` restricts personal data to `home` rather than to "the GCC".

### 3.2 The rule (enforced in code)

`Policy.check(endpoint, data_class, ctx)` returns the reasons a payload may **not** go to an endpoint;
the router calls only endpoints with no reasons and raises `PolicyViolation` when none is left. The
reasons are:

1. the data class is above the endpoint's `max_data_class`;
2. the endpoint's processing region is outside the profile's `allowed_regions`;
3. the payload is `personal` and the region is not in `personal_regions` (`home` = the tenant's home
   country; unknown home → nowhere, fail closed);
4. the endpoint may train on prompts (`true` or `unknown`) and the class is above
   `allow_training_up_to`.

`PolicyViolation` is never retried, never swallowed by the fallback loop, and is recorded in the
ledger (`error="policy_violation"`), the audit log (`decision="refused"`, with every route decision) and
the compliance report (`policy.refusals`). A run in `gcc` with no in-region endpoint configured fails
closed on its first call instead of silently using DeepSeek.

### 3.3 Residency context and tenants

Precedence: explicit argument (`ComplianceSession(residency=...)`) > tenant resolver hook >
`tenants:` in the policy file > `HORIZON_RESIDENCY` / `HORIZON_HOME_REGION` > `global`.

```python
from horizon_rfp_agents.gateway import set_tenant_resolver
set_tenant_resolver(lambda tenant: db.lookup(tenant))   # -> {"residency": "gcc", "home_region": "SA"} or None
```

A run gets its tenant from `POST /api/runs {"tenant": "..."}` or `HORIZON_TENANT`.

### 3.4 The gateway

`OpenAICompatProvider` talks to a LiteLLM proxy or Cloudflare AI Gateway (the
`.../compat/chat/completions` endpoint with `provider/model` names ([Cloudflare](https://developers.cloudflare.com/ai-gateway/usage/chat-completion/));
Cloudflare now recommends its REST API for new work). Horizon addresses one **alias per role**
(`horizon-research`, `-strategy`, `-judge`, `-verifier`, `-fallback`, `-arabic`), so moving a tenant
between regions is a gateway config change, not a code change. `deploy/litellm/config.gcc.yaml` is an
example in which every alias resolves to in-Kingdom deployments; a test keeps its aliases in step with the
roles.

The router trusts the gateway's **declared** region (`LLM_GATEWAY_REGION`). Undeclared, it is `GLOBAL`,
so under `gcc` the gateway is refused and the direct in-region endpoints are used. Keep gateway-side
fallbacks inside the declared region; a cross-region fallback in the gateway would bypass this policy.
LiteLLM's reliability features (`num_retries`, ordered `fallbacks`, `allowed_fails`/`cooldown_time`
cooldowns, `request_timeout`) are documented at [docs.litellm.ai/docs/proxy/reliability](https://docs.litellm.ai/docs/proxy/reliability);
keep gateway retries at 1 so the two layers do not multiply. Run metadata goes to the gateway as
`x-horizon-*` headers and LiteLLM `metadata.tags`, for per-tenant spend logs. Turn off gateway message
logging (`turn_off_message_logging`): the audit log keeps hashes only.

### 3.5 Resilience

`gateway/resilience.py`:

- **Retries:** `max_attempts=3`, full-jitter exponential backoff (`uniform(0, min(cap, base·2^n))`,
  base 1 s, cap 20 s), as recommended in [AWS, "Exponential Backoff and Jitter"](https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/).
  A provider's `Retry-After` is honoured. Only transient errors (timeouts, connection errors,
  408/409/425/429/5xx) are retried; 400/401/403 fail fast.
- **Circuit breaker per endpoint**, shared by all runs in the process: closed → open after 3 consecutive
  transient failures → half-open after 30 s with one trial call ([Fowler, CircuitBreaker](https://martinfowler.com/bliki/CircuitBreaker.html)).
  This is the same mechanism as LiteLLM's deployment cooldown. An open circuit skips the endpoint without
  calling it and moves to the next allowed candidate.
- **Timeouts:** per endpoint (`timeout_s`, default 120 s, from `Settings.timeout_s`).
- **Routing decisions** (allowed / refused / unavailable, with reasons), retries and failures are in
  `cost.json` (`route_decisions`, `endpoint`, `region`, `data_class`, `error`) and in `audit.jsonl`.

## 4. Redaction

`compliance/redaction.py`. **Choice:** regex plus checksum validation, offline, no new dependency;
Microsoft Presidio is the reference open-source engine, but its NER is English-first, Arabic needs a
custom NLP engine, and it would add spaCy models to the image ([Presidio FAQ](https://microsoft.github.io/presidio/faq/)).
It plugs in through `Redactor(extra_detectors=(presidio_detector(),))` when needed.

| Kind | Detection |
|---|---|
| `EMAIL` | RFC-ish address pattern |
| `PHONE` | `+966/+971/+974/+973/+968/+965` or `00` prefix; KSA/UAE local mobile `05x xxx xxxx` |
| `SA_NATIONAL_ID` | 10 digits starting 1 (citizen) or 2 (Iqama), Luhn-valid |
| `AE_EMIRATES_ID` | `784-YYYY-NNNNNNN-C`, Luhn-valid |
| `IBAN` | ISO 13616 mod-97, GCC lengths (SA 24, AE 23, QA 29, BH 22, KW 30, OM 23) |
| `CARD` | 13–19 digits, Luhn-valid |
| `SECRET` | OpenAI/Anthropic-style `sk-`, Google `AIza`, AWS `AKIA`, GitHub, Slack, JWT, bearer tokens, PEM private keys |
| `PERSON` | honorific + capitalised name (Mr, Dr, Eng., Sheikh, H.E., ...), Arabic honorifics (السيد، الدكتور، المهندس، الشيخ...), labelled fields (`Name:`, `Contact:`), and a tenant name list (`HORIZON_REDACT_NAMES_FILE`) |

- **Reversible tokenisation.** Values become `[[KIND_n]]`; the `Vault` holding the mapping exists for
  one call, in memory only. Output placeholders are restored (JSON-escaped) before schema validation.
  Secrets are never restored. Validation errors sent back to the model in repair turns are redacted too.
- **Byte-identical when clean.** No detection → the very same string is returned, so cache keys of
  existing prompts do not change (tested on the shipped RFP and evidence pack, and by the full replay).
- **Deterministic.** Numbering follows first appearance, so the same prompt always redacts to the same
  bytes and still caches.
- **No PII at rest in the cache.** The cache stores the redacted payload; the restored result is rebuilt
  on every hit.
- **Limits.** Bare names in free text are not caught; non-GCC phone formats need an international
  prefix from the list. The compliance report states this.

## 5. Tamper-evident audit log

`compliance/audit.py`. One append-only chain per run (`runs/<id>/audit.jsonl`):

```
hash_i = SHA-256(hash_{i-1} || canonical_json(record_i without "hash"))      genesis = 64 × "0"
       = HMAC-SHA-256(HORIZON_AUDIT_KEY, ...)                                when the key is set
```

Events: `run_start`, `llm_call` (one per sent call, cache hit, failed endpoint or refusal), `run_end`,
`human_review`. An `llm_call` record holds: `seq, ts, run_id, tenant, actor, residency, home_region,
agent, purpose, role, provider, operator, endpoint, model, region, training_on_data, data_class,
input_class, redactions, redaction_enabled, prompt_sha256, response_sha256, cache_key, input_tokens,
output_tokens, usd, repairs, fallback, retries, decision (sent | cache_hit | failed | refused),
route_decisions, error, prev, hash`. **No prompt or response text**: only SHA-256 of the redacted payload
as sent, so the audit log itself holds no personal data and can be kept longer than the artefacts.

`horizon audit verify <run|path|latest>` (exit 1 on failure) or `GET /api/runs/{id}/audit/verify`
detects edits, deletions, insertions and re-ordering. A plain chain cannot detect truncation of its
tail, so the head hash and record count are anchored in `compliance.json`; records appended later (an
approval decision) extend the chain past the anchor and are still verified. With `HORIZON_AUDIT_KEY`
set, someone with write access but no key cannot rebuild a consistent chain (keyed hash chains:
Schneier & Kelsey 1999; [Crosby & Wallach, USENIX Security 2009](https://www.usenix.org/legacy/event/sec09/tech/full_papers/crosby.pdf)).
For stronger guarantees, ship the head hash to a WORM store or an external timestamping service.

**Storage interface** (for the runtime's Postgres store): `AuditStore` has three methods,
`append(run_id, record)`, `read(run_id)`, `last(run_id)`. `FileAuditStore` and `MemoryAuditStore` ship;
a Postgres implementation is one table:

```sql
CREATE TABLE audit_log (run_id text NOT NULL, seq bigint NOT NULL, record jsonb NOT NULL,
                        hash char(64) NOT NULL, PRIMARY KEY (run_id, seq));
REVOKE UPDATE, DELETE ON audit_log FROM app_role;   -- append-only
```

## 6. AI register and compliance report

Every run writes `compliance.json` (machine-readable) and `compliance.md` (human-readable), also when it
fails (for example on a `PolicyViolation`). API: `GET /api/runs/{id}/compliance`, and both files under
`/api/runs/{id}/files/`. CLI: `horizon compliance <run> [--json]`.

### 6.1 Schema `horizon.compliance/v1` (contract for the deck renderer and the console)

| Field | Type | Meaning |
|---|---|---|
| `schema` | `"horizon.compliance/v1"` | bump on breaking change |
| `run_id`, `generated_utc`, `run_status`, `tenant`, `actor` | str | |
| `residency` | obj | `profile`, `description`, `home_region`, `allowed_regions[]`, `personal_data_regions[]`, `training_providers_tolerated_up_to`, `policy_file` |
| `data` | obj | `inputs{name: class}`, `classes_processed{class: calls}`, `highest_class`, `personal_data_sent_to_models` (bool) |
| `models[]` | list | the **AI register**: `endpoint, operator, provider, model, region, in_gcc, cross_border` (vs tenant home; null if unknown), `training_on_data, roles[], agents[], purposes[], data_classes[], calls, live_calls, cache_hits, failed_calls` |
| `redaction` | obj | `enabled, engine, totals{KIND: n}, calls_with_redactions, vault, limitations` |
| `policy` | obj | `decisions{allowed, refused, unavailable}`, `refusals[{agent, purpose, reason}]`, `violations` |
| `human_review` | obj | `required, status (not_required / awaiting_approval / approved / rejected), requested_utc, reviewer, decided_utc, note` |
| `audit` | obj | `file, records, head, keyed, verify` (anchor for truncation detection) |
| `findings[]` | list | `{severity: warning / info, code, message}`; codes: `TRAINING_PROVIDER, OUTSIDE_GCC, REDACTION_OFF, POLICY_REFUSALS, NO_HUMAN_GATE, AUDIT_UNKEYED` |
| `frameworks[]` | list | `{framework, requirement, status: met / partial / pending / client, evidence}` |
| `slide` | obj | **read this for the appendix slide** (below) |

`slide` (stable, client-facing):

```json
{"title": "How AI was used to prepare this proposal",
 "residency": "gcc", "processing_regions": ["AE", "SA"], "all_processing_in_gcc": true,
 "models": ["openai/gpt-oss-120b via HUMAIN / Groq (Dammam, KSA) (SA)", "..."],
 "highest_data_class": "confidential", "personal_data_sent_to_models": false,
 "redactions_total": 3, "policy_refusals": 0, "human_review": "approved", "reviewer": "Partner A",
 "audit_head": "6d02e6e4c9f4c7f9",
 "bullets": ["Models: ...; processed in AE, SA.", "Highest data class sent: ...", "3 personal-data / secret item(s) masked ...",
             "Human review: approved by Partner A.", "Every model call is in a tamper-evident audit log (head ...)."]}
```

Renderers should use `slide.bullets` as-is (or the individual fields) and fall back to nothing if
`compliance.json` is absent (runs made before this feature). The run summary in `status.json` /
`GET /api/runs/{id}` also carries `summary.compliance = {residency, human_review, policy_refusals}`, and a
`compliance` event is emitted on the run's event stream.

## 7. Human-in-the-loop release gate

`compliance/approval.py`. Enable per run (`POST /api/runs {"require_approval": true}`) or globally
(`HORIZON_REQUIRE_APPROVAL=1`). The run then ends in status **`awaiting_approval`**: artefacts are
written, but `deck.pptx` / `deck.pdf` return **409** until a named reviewer approves.

```
POST /api/runs/{id}/approve  {"reviewer": "Partner A", "note": "checked numbers"}  -> status succeeded
POST /api/runs/{id}/reject   {"reviewer": "Partner A", "note": "..."}             -> status rejected
horizon approve|reject <run> --reviewer NAME [--note ...]
```

A decision is accepted once (409 afterwards), appended to the audit chain (`human_review`) and
reflected in `approval.json`, `status.json` and `compliance.json`. The reviewer name comes from the
request body; behind the console's auth proxy it should be taken from the authenticated user instead
(open item). This is DIFC Regulation 10's human oversight and SDAIA's "humanity" principle in practice,
and it complements the existing confirm-before-apply step for revised requirements (decision 9).

## 8. Country-by-country obligations and how the system meets them

Default to the strictest regimes (KSA, Oman) and treat the rest as configuration (research report,
"Compliance turns on personal data").

| Jurisdiction | Obligation relevant here | How Horizon meets it | Client / deployer responsibility |
|---|---|---|---|
| **Saudi Arabia: PDPL** (enforceable since Sept 2024; Transfer Regulations revised Sept 2024; no published adequacy list) ([King & Spalding](https://www.kslaw.com/news-and-insights/international-personal-data-transfers-under-saudi-arabias-data-protection-law)) | Cross-border transfer of personal data needs a legal basis (SCCs/BCRs + risk assessment) | `gcc`/`gcc-sa`: personal data only to endpoints in the tenant's home country; refused otherwise; redaction removes structured identifiers first; register shows `cross_border` per model | Transfer risk assessment, SCCs for any residual transfer, controller-register filing if the 2026 SDAIA draft is finalised **(draft status unverified)** ([Bird & Bird](https://www.twobirds.com/en/insights/2026/japan/saudi-arabia-sdaia-returns-with-a-revised-draft-of-changes-to-the-data-protection-regulations)) |
| Saudi Arabia: SDAIA GenAI guidance | Do not put restricted data into public GenAI services that may retain inputs ([Cre8 IT](https://createit.sa/insights/saudi-data-residency-sovereignty/); secondary) | training-on-data endpoints refused in `gcc`; free-tier Gemini flagged `TRAINING_PROVIDER` | Classify inputs under NDMO; mark anything restricted as `personal`/`confidential` |
| Saudi Arabia: NCA CCC-2:2024 / NDMO | Residency follows data classification (in-Kingdom cloud subcontrols removed; secondary source) ([GRC Vantage](https://www.grcvantage.com/web/blog/nca-ccc-cloud-cybersecurity-controls)) | `gcc-sa` profile pins all processing to SA | Applies directly only to government / CNI; a private grocer opts in |
| Saudi Arabia: SDAIA AI Ethics Principles | Privacy & security, transparency, accountability, human oversight | redaction + residency; register + trace; audit chain; approval gate | Governance roles, impact assessment |
| **UAE onshore: Federal PDPL** (Decree-Law 45/2021; no Executive Regulations as of Nov 2026) ([business-ciso](https://business-ciso.com/blog/uae-pdpl-executive-regulations-status)) | Principles apply; cross-border detail unsettled | `gcc` keeps processing in-GCC and Emirati personal data in AE (`home_region: AE`) | Monitor the Executive Regulations and the new AI and Data Authority **(reported Jun 2026; secondary only)** |
| **DIFC: DP Regulation 10** ([DIFC](https://www.difc.com/business/registrars-and-commissioners/commissioner-of-data-protection/regulation-10)) | Notice, purpose, explainability, AI-system register, Autonomous Systems Officer for high-risk processing; enforcement/certification reported from 2026 **(vendor sources)** | `compliance.json` is the register (models, purposes, locations); `slide` is the notice; `trace.html` the explanation; approval gate the oversight | Appoint the ASO, publish notices, certification if required |
| ADGM | GDPR-style DP Regulations 2021 | same controls as DIFC | ADGM-specific filings |
| **Oman: PDPL** (fully enforceable 5 Feb 2026; restricts transfers) ([aurosecurity](https://www.aurosecurity.com/gcc-data-privacy-laws-in-2026)) | Treat as strict | `gcc` with `home_region: OM` refuses personal data everywhere until an Omani endpoint is configured (fail closed) | Configure an in-Oman endpoint or a documented transfer basis |
| **Qatar: PDPPL** (Law 13/2016) | Relatively liberal on transfers ([nhimg](https://nhimg.org/gulf-states-data-protection-laws-guide)) | `gcc` | QFC entities follow the QFC regime |
| **Bahrain: PDPL** (Law 30/2018) | Foreign processors need a local representative | `gcc` | Appoint the representative |
| **Kuwait** | No comprehensive law; CITRA sectoral rules (regulation number disputed) | `gcc` | Sector checks |
| Any provider: free/unpaid tiers | Free-tier prompts may be used to improve products and seen by human reviewers ([Gemini API terms](https://ai.google.dev/gemini-api/terms-archive/terms_09_25_25)) | `training_on_data: true` → refused in `gcc`, flagged in `global` | Use paid / enterprise tiers with no-training terms |
| Global cross-region inference (Bedrock Global, Azure OpenAI Global) | Data at rest in-region, inference possibly elsewhere ([AWS](https://aws.amazon.com/blogs/machine-learning/introducing-amazon-bedrock-global-cross-region-inference-for-anthropics-claude-models-in-the-middle-east-regions)) | Declare such endpoints `region: GLOBAL`, never as the at-rest region | Do not certify "UAE hosting" for global deployments |

A private grocery retailer is neither government nor critical national infrastructure, so government
hosting mandates do not apply directly. RFP text, store KPIs and supplier terms are confidential but
usually not personal; loyalty or customer extracts are personal (research notes B1).

## 9. What remains the client's (or deployer's) responsibility

The system enforces technical controls; these are contractual or organisational and cannot be done in
code:

1. **DPAs** with the client (Horizon's operator as processor) and with each model operator, including a
   **no-training / no-retention clause**. The policy's `training_on_data: false` and
   `max_data_class: personal` for in-region endpoints are only true once these exist.
2. **Sub-processor list with regions**: generate it from the policy file's endpoints (operator,
   region) and the run's `models[]`; notify clients on change.
3. **SCCs / transfer safeguards** for any residual transfer (e.g. a frontier model on a global endpoint
   used after redaction and with client consent), plus the KSA transfer risk assessment.
4. **KSA controller-register filing** if the 2026 SDAIA draft is finalised **(unverified)**.
5. **DIFC Autonomous Systems Officer**, notices and certification where Regulation 10 applies.
6. **Data-subject requests and retention**: deleting a run's artefacts and cache entries; the audit log
   holds hashes only and can be retained.
7. **Classification of uploads**: marking customer extracts as `customer_extract` / `personal`.
8. **Key management** for `HORIZON_AUDIT_KEY` and provider keys (a KMS/HSM in production).

## 10. Configuration contract

| Variable | Default | Effect |
|---|---|---|
| `HORIZON_RESIDENCY` | `global` | `global`, `gcc`, `gcc-sa` (or any profile in the policy file) |
| `HORIZON_TENANT` | unset | tenant for residency resolution and audit |
| `HORIZON_HOME_REGION` | unset | tenant home country (ISO-2) when not set per tenant |
| `HORIZON_POLICY_FILE` | `gateway/policy.yaml` | alternative policy |
| `HORIZON_REDACTION` | `on` | `off` disables masking (payloads with PII are then `personal`) |
| `HORIZON_REDACT_NAMES_FILE` | unset | newline-separated names to always mask |
| `HORIZON_AUDIT_KEY` | unset | HMAC key for the audit chain |
| `HORIZON_REQUIRE_APPROVAL` | off | release gate for every run |
| `HORIZON_ACTOR` | `system` | who started the run (audit) |
| `LLM_GATEWAY_URL`, `LLM_GATEWAY_KEY` | unset | OpenAI-compatible gateway (LiteLLM `/v1`, Cloudflare `.../compat`) |
| `LLM_GATEWAY_REGION`, `LLM_GATEWAY_TRAINING`, `LLM_GATEWAY_MAX_CLASS` | `GLOBAL`, `unknown`, `confidential` | declared facts about what the aliases resolve to |
| `LLM_GATEWAY_ALIAS_PREFIX` | `horizon-` | alias = prefix + role |
| `HUMAIN_BASE_URL/_API_KEY/_MODEL`, `CORE42_*`, `OCI_GENAI_*`, `FALCON_*`, `JAIS_*` | unset | in-region endpoints |

## 11. Open items

- Reviewer identity should come from authentication, not the request body; the API has no authz of its
  own (the console has no sign-in today; production puts SSO in front of it).
- Person-name recall is limited without NER; Arabic NER (e.g. a CAMeL Tools or Presidio custom engine)
  is the next step for customer extracts.
- The gateway's region is a declaration; a production deployment should verify it (e.g. the gateway
  reports each deployment's `model_info.region` and the router checks the response header).
- In-region endpoint names, model ids and prices are placeholders; Gemini availability in Doha / Dammam
  is unverified (B4).
- The audit head is anchored locally; external anchoring (WORM bucket, RFC 3161 timestamp) is not built.
- The console does not yet show `awaiting_approval` or the compliance report; the API is ready.
