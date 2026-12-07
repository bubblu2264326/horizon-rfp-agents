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

## 13. Claim strength must not exceed evidence strength (G13)
**Decision.** Code classifies the certainty of every outcome sentence (hedged / moderate / firm /
absolute) and caps it by the weakest anchor: evidence grade (A/B firm, C moderate, D hedged), business-case
projection (moderate), realism verdict (Realistic firm, Stretch moderate, Unrealistic hedged). Absolutes
are never allowed. An optional LLM classifier can only make the gate stricter.
**Why.** Overconfidence is the most common failure of AI consulting memos (Top-MC, 2026). See
`docs/quality.md`.

## 14. Support is checked by entailment, and two verifiers can remove a claim (G8 v2)
**Decision.** Cited statements are split into atomic claims; two verifiers from a family other than the
writer's judge each claim against the verbatim quotes only. A "supported" verdict must copy a span of the
quote. When both say unsupported, code deletes the bullet; one flag routes a fix.
**Why.** A quote that exists may still not support the sentence (FActScore, MiniCheck, factored CoVe).
**Supersedes** the "advisory" part of #3.

## 15. Judges answer binary items with evidence pointers, as a panel, in both orders
**Decision.** Partner and CEO sign-off are checklists of yes/no items; a fail must name the slide and quote
it, or it is discarded. Items are decided by panel majority (chair breaks ties). Candidate comparisons
run A-vs-B and B-vs-A; only consistent verdicts count. Items code can decide are decided by code.
**Why.** Checklists agree with humans better than scores (TICK); judges favour their own family and
flip on order (Pombal 2026; Awuni 2026); diverse panels beat one judge (PoLL).

## 16. Method critics are YAML checklists with citations; code decides what it can (G14)
**Decision.** Seven critics named by method (Pyramid, Storyboard, Strategy kernel, Chart craft, Story,
Domain, Procurement) live in `data/critics/*.yaml`. Items tagged `det:` run in code; the rest go to the
chair in one call per critic. Major findings route; they do not block.
**Why.** Personas do not raise accuracy; distinct, grounded checklists do. YAML keeps them reviewable by
non-engineers.

## 17. A sceptic re-derives every number (G15)
**Decision.** Independent code recomputes the registry (NPV, payback, ROI, realism) from the RFP, the
evidence pack and the raw lever flows, checks every display string, and flags unmatched numbers in the
speaker notes. Any mismatch blocks.
**Why.** G6 proves a number came from the registry; only an independent recomputation proves the
registry is right.

## 18. Best-of-N storylines and a bull/bear debate before Partner approval
**Decision.** Three ghost decks with different opening mandates are scored by the critics (pairwise tie
break); the winner is argued for and against on different model families, and the Partner panel approves.
**Why.** Selecting among plans with a verifier beats revising one plan (Snell 2024); debate helps a judge
find weaknesses (Khan 2024; TradingAgents).

## 19. Iterate until clean, plateau or cap (5)
**Decision.** QA repeats until every gate passes, the best score has not improved for two rounds, or five
rounds. Every round is logged; the best round ships.
**Why.** The client prioritises accuracy over cost; the plateau stop prevents over-fitting the judge.
**Supersedes** #6 (two rounds).

## 20. Stability by construction, then measured
**Decision.** The governing thought is a template filled from computed verdicts (the writer may only
polish it, under validation); the lever set is chosen by rule and locked when the Partner approves, and
revisions reuse the locks. `horizon stability --runs N` scores agreement on levers, verdicts, numbers and
headline and writes it into each manifest.
**Why.** Hosted models are not deterministic; decisions that matter must not depend on sampling.

## 21. Knowledge layer: local hybrid search, deterministic graph, retrieval behind a flag
**Decision.** Evidence and client documents are indexed locally (fastembed `multilingual-e5-small` on CPU,
BM25 + vectors fused with RRF; SQLite for dev, Postgres + pgvector HNSW for production). The knowledge
graph is built deterministically from the typed artefacts, not by LLM entity extraction. The Research
agent uses retrieval only with `HORIZON_RETRIEVAL=on`.
**Why.** No client text leaves the machine (GCC residency); hybrid + contextual headers is the strongest
cheap retrieval recipe; our graph questions (coverage, support, impact of a change) are over entities we
already hold in typed form. Off by default keeps prompts byte-identical, so replay caches stay valid.
**Cost.** First index takes minutes on CPU; no GraphRAG-style global summaries. See docs/knowledge.md.

## 22. An MCP server with in-chat views, as a thin client of the API
**Decision.** `horizon mcp` exposes five model-visible tools (studio, read brief, generate, show, review) and
three app-only tools. They are bound to one `ui://horizon/studio.html` MCP Apps view through the Python SDK's
`Apps` extension. Every tool returns text plus `structuredContent`. The server calls the HTTP API and holds no
model keys.
**Why.** The proposal team already works in Claude or ChatGPT. MCP Apps is the shared standard in both, so one
view serves every host, while text keeps other clients working. Going through the API keeps tenancy, the release
gate, residency and the audit log in one place.
**Cost.** The HTTP transport has no sign-in yet (it must sit behind an authenticating proxy, or OAuth must be
added). The view cannot embed the deck itself (frame and network access stay closed), so it links out to it.

## 23. Cost lines scale with the client's size
**Decision.** Cost lines are priced for a reference client (150 stores, $500M). Other clients get the same line
items, scaled by size: volume-driven lines linearly, platform and integration lines by the square root. The factor
is clamped to 0.35-2.0 and disclosed on each line.
**Why.** Fixed Horizon-sized costs made every smaller client breach its cap (Northwind: $7.58M against $5M),
regardless of the brief. Scaling is exactly 1.0 for the reference client, so the shipped brief and its replays are
unchanged.
**Cost.** It is a rule of thumb, not a quote. The note on each line says the figure needs vendor pricing in the
diagnostic.

