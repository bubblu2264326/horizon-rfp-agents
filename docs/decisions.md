# Design decisions

Short records of the choices that shape the system, and what we gave up for each.

## 1. A fixed graph, not free-form agent chat
**Decision.** LangGraph `StateGraph` with code-controlled routing; agents never decide who speaks next.
**Why.** The brief scores orchestration and guardrails. A fixed graph makes every hand-off a typed
Pydantic contract we can validate, log and test, and loop limits are guaranteed by code.
**Cost.** Less "emergent" behaviour. We accept that: a proposal process is a known workflow.

## 2. Code owns every number
**Decision.** Models write numbers only as `{{fact_key}}` placeholders resolved from a registry built
by the deterministic business-case engine. Gate G6 rejects any typed digit.
**Why.** Hallucinated or mis-added numbers are the fastest way to lose a CEO. Arithmetic in code is
testable (golden tests) and identical on every run.
**Cost.** The writer cannot invent a convenient number; if it isn't in the registry, the slide says
so qualitatively or flags a data gap. That is the intended behaviour.

## 3. Grounding by verbatim quote, checked by string match
**Decision.** An evidence claim survives only if its quote is found in the cached source text (G1).
An LLM entailment check (G8) is advisory on top.
**Why.** String matching cannot be talked into a false positive. LLM judges can.
**Cost.** Paraphrased-but-true claims are dropped; the evidence pack must hold the source text.

## 4. Writer and judge on different model families
**Decision.** DeepSeek writes; Gemini judges (Partner and CEO checklists).
**Why.** Same-family judges prefer their own outputs. Different families also give a fallback path.
**Cost.** Two API keys. The `deepseek-only` profile exists, with the trade-off documented.

## 5. Realism is computed, not judged
**Decision.** Target vs evidence-backed change ratio decides Realistic / Stretch / Unrealistic; G7
checks slide wording against the computed verdict.
**Why.** "Is this target realistic?" is the RFP's central question; it must not change between runs.

## 6. Critique loop capped at two rounds; leftovers disclosed
**Decision.** QA routes issues to the owning agent (Research or Strategy) for at most two rounds;
anything still open goes to the speaker notes and the trace.
**Why.** Unbounded loops cost money and rarely converge. Honest disclosure beats a fake "all green".

## 7. Runs are jobs with an ordered event stream
**Decision.** `RunService` executes runs on a bounded worker pool; an `EventBus` publishes sequenced
events to `events.jsonl` and to SSE subscribers, resumable with `Last-Event-ID`.
**Why.** The same stream drives the CLI, the web console and the audit trail; reconnects are lossless;
finished runs replay their timeline from disk. Scaling out swaps the pool for a queue and the bus for
pub/sub without changing the API.
**Not adopted yet.** LangGraph checkpointers (runs are minutes long and replay from cache) and
OpenTelemetry GenAI spans (the convention is still marked "Development"); both are natural next steps.

## 8. Record/replay for every model call
**Decision.** A SQLite cache keyed by (model, effort, prompt, schema); `replay` mode refuses to call
providers.
**Why.** Deterministic tests and demos at $0, and an exact audit of what each model said.

## 9. Human confirms revised requirements
**Decision.** A model proposes a typed `RequirementDiff`; a person confirms; code applies it.
**Why.** A revision changes what the client is promised. The model may misread the request, so it
never edits the RFP directly, and anything conflicting with the scope is flagged as out of scope.

## 10. Residency is enforced by our router, not delegated to the gateway
**Decision.** Every call is routed by a rule-based router over a YAML policy: endpoints declare where
they process prompts, whether they may train on them and the highest data class they are cleared for;
residency profiles (`global`, `gcc`, `gcc-sa`) declare allowed regions and routes per role. Nothing is
sent unless `Policy.check` passes; otherwise `PolicyViolation`. A LiteLLM / Cloudflare gateway is
supported as one endpoint addressed by role aliases, with its region declared.
**Why.** GCC clients need proof that personal data never left the country and confidential data never
reached a provider that trains on it. A gateway's own fallbacks can silently cross regions; a refusal in
our code is testable and lands in the audit log.
**Cost.** Two configs to keep in sync (policy + gateway); the router trusts the declared gateway region.

## 11. Redact with checksummed regexes; keep clean prompts byte-identical
**Decision.** Offline regex + checksum detectors (GCC phones, Saudi ID/Iqama, Emirates ID, IBAN, cards,
secrets, names with context) with reversible per-call tokenisation; Presidio is an optional plug-in.
**Why.** No model download, deterministic, Arabic honorifics covered, and the record/replay cache keeps
working because clean text is returned unchanged.
**Cost.** Bare person names in free text are missed; the report says so.

## 12. Audit log stores hashes, chained; compliance report per run
**Decision.** One hash-chained (optionally HMAC-keyed) `audit.jsonl` per run with no prompt text, a
`compliance.json` AI register modelled on DIFC Regulation 10, and an optional human approval gate that
withholds the deck until a named reviewer approves.
**Why.** Tamper evidence and an AI register are what a GCC buyer's DPO asks for; hashes keep the log free
of personal data so it can outlive the artefacts. See docs/compliance.md.

## 13. Knowledge layer: local hybrid search, deterministic graph, retrieval behind a flag
**Decision.** Evidence and client documents are indexed locally (fastembed `multilingual-e5-small` on CPU,
BM25 + vectors fused with RRF; SQLite for dev, Postgres + pgvector HNSW for production). The knowledge
graph is built deterministically from the typed artefacts, not by LLM entity extraction. The Research
agent uses retrieval only with `HORIZON_RETRIEVAL=on`.
**Why.** No client text leaves the machine (GCC residency); hybrid + contextual headers is the strongest
cheap retrieval recipe; our graph questions (coverage, support, impact of a change) are over entities we
already hold in typed form. Off by default keeps prompts byte-identical, so replay caches stay valid.
**Cost.** First index takes minutes on CPU; no GraphRAG-style global summaries. See docs/knowledge.md.
