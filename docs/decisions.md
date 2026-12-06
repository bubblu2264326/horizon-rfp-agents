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
