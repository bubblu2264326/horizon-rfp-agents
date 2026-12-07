<img src="docs/img/mandate-mark.svg" width="56" align="left" alt="">

# Mandate: a three-agent proposal system

*From client brief to signed mandate.* Mandate is the product; the Python package and CLI keep their original
name (`horizon_rfp_agents`, `horizon`). Horizon Retail Group is the test client from the brief.

Three AI agents work together and challenge each other to turn a client RFP into an evidence-backed
executive deck that a CEO could sign off. In this repo the input is the **Horizon Retail Group** grocery
supply-chain RFP. The system:

- breaks the RFP into numbered requirements;
- diagnoses root causes against a **verified evidence pack** (50 sources, every quote string-matched to
  the cached source);
- computes the business case **in code**;
- writes a 13–15-slide two-column deck;
- has it critiqued by a Partner and the client CEO running on a **different model family**;
- iterates through quality gates;
- produces `deck.pptx` (native charts, click builds), an animated self-contained `deck.html` (see
  [docs/deck.md](docs/deck.md)), `trace.html` (requirement → evidence → slide) and a cost ledger.

> **Results** (run `20261206-172114-base`): 14-slide deck; **all 14 quality gates passed**, including
> the Partner and client-CEO critiques, after 2 QA rounds; 0 open issues; **$0.14** paid live, 1 min 50 s.
> Revising the cap from $8M to $6M re-ran in 1 QA round with 14/14 gates and a slide-by-slide change
> report. See [Results](#10-results) for the revision demo and the run-to-run history.

---

## 1. Quick start

**Fastest: Docker. No keys, nothing to install but Docker.**

```bash
docker compose -f compose.local.yaml up --build    # or: make local
```

Open http://localhost:3000. The console opens on the submission proposals. A demo run replays the whole
pipeline from recorded model answers in about 15 seconds, for $0, with no API key. For live runs on a new or
changed brief, put your own `DEEPSEEK_API_KEY` and `GEMINI_API_KEY` in `.env` (copy `.env.example`) and run the
command again: the keys are read at start-up and never built into an image. Stop with `make local-down`. The
full production-shaped stack (Postgres, Redis, workers, gateway, TLS) is `compose.yaml`; see `docs/runbook.md`.

**Without Docker:**

```bash
# 1. install (uv: https://docs.astral.sh/uv/)
uv sync
# 2. keys: DeepSeek (paid, ~$0.20-0.45 per run) + Gemini AI Studio (free tier) in .env
cp .env.example .env    # then paste your keys
# 3. run end to end on the RFP
uv run horizon run
# 4. live demo of a revised requirement (natural language -> typed diff -> confirm -> re-run + change report)
uv run horizon revise "The board has cut the investment cap to 6 million dollars"
uv run horizon revise --file data/rfp/revisions/osa_95.yaml --yes
# 5. no API keys? Replay the recorded run for $0 (deterministic)
uv run horizon replay
# tests: business-case invariants + adversarial guardrail tests (offline)
uv run pytest -q
# orchestration graph (Mermaid)
uv run horizon graph
# web console: API on :8000 + Next.js on :3000 (Node 20.9+)
make install && make dev          # then open http://localhost:3000
```

Outputs go to `runs/<timestamp>-<label>/`: `deck.pptx`, `deck.html`, `deck_qa.json`, `trace.html`, `manifest.json` (models, input
hashes, gates, cost), `gates.json`, `critiques.json`, `claims.json`, `business_case.json`, `facts.json`,
`slides.json`, `cost.json` (every LLM call), plus `change_report.json` for revisions.

### Web console

`make dev` starts the API (`horizon serve`, FastAPI) and the web console (Next.js 16, React 19,
Tailwind v4, Motion, React Flow). It is written for the person who owns the proposal, not for engineers:

- **Home:** the client brief (targets today vs asked, the rules the proposal must respect), one
  *Generate proposal* button (with time and cost shown before you commit, or an instant free demo
  replayed from the recorded run), and past proposals listed by their one-line answer.
- **Watching it build:** plain-language steps ("Researching root causes", "Partner reviews the
  storyline"...) with what each agent is doing right now, and the storyline appearing as it is drafted.
  The agent graph and raw event log sit behind a *Technical view* toggle.
- **The proposal:** an Overview with the verdict (ready for partner review or not), the recommendation
  and the ask, a Realistic / Stretch / Unrealistic verdict for every client target, the business case
  against the cap, and the Partner and CEO sign-off. Then Slides (click for the source of every number),
  Review (each check by round), Evidence trail, What changed (for client changes), Activity and Cost.
  *Download PowerPoint* and the evidence report are one click away.
- **Client change:** describe it in your own words, see how it was understood ("Rule C-01 updated: at
  most $6M"), confirm, and only the affected slides are rewritten. Out-of-scope requests are shown as
  not applied.

**On a phone or another machine:** `make share` builds the console and serves it on your network at
`http://<this-machine's-ip>:3000`. The browser only talks to Next.js, which proxies `/api/*` to the
Python service, so the API itself stays bound to localhost. Anyone on the same network can start live
runs (which spend model credit), so use it on a trusted network.

**Away from your network:** run `make share`, then `make tunnel` ([cloudflared](https://github.com/cloudflare/cloudflared)) and open the
`https://…trycloudflare.com` link it prints.
The console has no sign-in of its own, so share the link only with people you trust. If Cloudflare's free tunnel is unavailable, `make tunnel-ssh`
gives a `https://…lhr.life` link over plain SSH instead.

### How a run executes (production design)

```
browser ──POST /api/runs──▶ FastAPI ──▶ RunService (bounded worker pool) ──▶ LangGraph pipeline
   ▲                                          │                                   │ node_start/node_end,
   └──── GET /api/runs/{id}/events (SSE) ◀── EventBus ◀──────────────────────────┘ gates, llm_call ...
                                              └──▶ runs/<id>/events.jsonl, status.json, artefacts
```

- **Runs are jobs, not requests.** `POST /api/runs` returns `202` with a run id at once; the run executes
  on a bounded worker pool so concurrent requests queue instead of overloading the model providers.
- **One ordered event stream per run.** Every node transition, gate result and model call is an event
  with a sequence number, written to `events.jsonl` and pushed to subscribers over Server-Sent Events.
  A browser that reconnects sends `Last-Event-ID` and resumes exactly where it left off; finished runs
  replay their timeline from disk. The CLI and the web console share the same `service.execute` path.
- **Deterministic and cheap to re-run.** Every model call is recorded; `replay` mode re-executes the whole
  graph from the recording for $0, which is how tests, demos and audits run.
- **Hard spend limit.** A per-run budget is checked before every call; each `llm_call` event carries the
  running spend, which the console shows against the budget.
- **Human in the loop where it matters.** A revised requirement is proposed by a model as a typed diff
  but applied only after a person confirms it, by code.
- **Scaling out is a deployment change.** Swap the worker pool for a queue consumer (Redis/RQ, Cloud
  Tasks) and the in-process bus for pub/sub; the API and event contract stay the same.

### Compliance: residency, redaction, audit (GCC clients)

Every model call goes through a residency-aware router and a compliance layer
([docs/compliance.md](docs/compliance.md)):

- **Routing by policy, enforced in code.** `HORIZON_RESIDENCY=global|gcc|gcc-sa` (or per tenant) selects
  which endpoints each role may use. `gcc` sends client data only to in-region gpt-oss / Falcon-H1 / Jais
  endpoints (HUMAIN, Core42, OCI Abu Dhabi; URLs by env) and personal data only to the tenant's home
  country; anything else raises `PolicyViolation` before a byte leaves. An OpenAI-compatible gateway
  (LiteLLM / Cloudflare AI Gateway: `LLM_GATEWAY_URL`) is addressed by role aliases (`horizon-research`...).
  Retries with jittered backoff, per-endpoint circuit breakers and timeouts; every routing decision is logged.
- **PII and secrets masked before any call** (emails, GCC phones, Saudi ID/Iqama, Emirates ID, IBAN, cards,
  keys, names with context), restored in the output; clean prompts stay byte-identical, so replay still works.
- **Tamper-evident audit log** per run (`audit.jsonl`, hash-chained, no prompt text):
  `uv run horizon audit verify latest`.
- **AI register** per run (`compliance.json` + `compliance.md`, modelled on DIFC Regulation 10): models, regions,
  data classes, redactions, policy decisions, human review.
- **Human release gate:** `HORIZON_REQUIRE_APPROVAL=1` ends runs in `awaiting_approval`; the deck is withheld
  until `POST /api/runs/{id}/approve` (or `horizon approve <run> --reviewer NAME`).

**In Claude or ChatGPT (MCP).** `uv run horizon mcp` (stdio) or `uv run horizon mcp --http` serves the studio as
an MCP server with **MCP Apps** views. Hosts that support them render interactive screens inside the chat: the
brief check, live agent progress, and a proposal dashboard (funding path, targets against evidence, money, every
quality check). Text-only clients get plain answers. See [docs/mcp.md](docs/mcp.md).

---

## 2. How the problem is broken down

| Layer | Artefact | Where |
|---|---|---|
| RFP → typed requirements | 19 requirements (`R-01..R-19`: 7 SOW pillars, 4 output requirements, 8 KPI targets), 6 constraints (`C-01..C-06`), 8 KPIs | `data/rfp/horizon.yaml` |
| Issue tree | Governing question, MECE branches mapped to requirement IDs, 5–7 root causes, each with a diagnostic test | Research agent → `research.json` |
| Workstreams | One analysis per SOW pillar: levers, time to value, data maturity needed, risks, data gaps, ideas rejected for breaching constraints | Research agent |
| Value tree | Each dollar sits on exactly one node: waste (COGS), lost-sales margin (revenue at contribution margin), holding cost (opex), inventory (one-off cash). Forecast accuracy, OSA and OTIF are **enablers valued at $0** | `data/assumptions/business_case.yaml` |
| Target realism | Verdict computed from evidence ranges: required change ÷ evidence-backed change (≤1× Realistic, <1.5× Stretch, ≥1.5× Unrealistic) | `data/benchmarks/kpi_ranges.yaml`, `realism.py` |
| Storyline | Ghost deck (action titles + "must prove"), reviewed before any content is written | Strategy agent |

The analysis reaches three conclusions a CEO needs to hear, and the deck says them plainly:
- **A +5-point gross margin is unrealistic.** At the target revenue it needs $28.75M of extra margin *from
  the margin rate*. Waste reduction adds about +0.5 pts.
- **97% on-shelf availability equals the average of the best-performing group** in ECR's 2026 study
  (self-reported).
- **"65→85% forecast accuracy" is undefined** until the level, lag and metric are fixed.

The programme is still worth doing. On cash it pays back within year one, but on recurring profit alone
the 3-year NPV is thin. So the deck proposes a **stage-gated pilot** with control stores rather than
promising the targets.

---

## 3. Architecture

```mermaid
graph TD;
  intake["intake (code): G0, realism verdicts, business case, facts registry"] --> research
  research["Agent 1 Research & Analysis (DeepSeek): issue tree, 4 workstreams, KPI rationale, assumption review"] --> storyboard
  storyboard["Agent 2 Strategy: ghost deck"] --> skeleton_review
  skeleton_review["Agent 3 QA (Gemini): storyline review"] -.revise.-> storyboard
  skeleton_review -.ok.-> write_slides["Agent 2: write slides in parallel"]
  write_slides --> qa["Agent 3 QA: code gates G0-G10 + G12, G8 entailment, G11 Partner + CEO"]
  qa -.research issues.-> research_address["Agent 1: answer with evidence or a data gap"]
  research_address --> revise
  qa -.strategy issues.-> revise["Agent 2: rewrite only the affected slides"]
  revise --> qa
  qa -.pass or round cap.-> finalize["render pptx, trace.html, manifest"]
```

**Design rules.** Each rule comes from the research in `../research/`.

1. **Code controls the flow; the LLMs fill typed artefacts.** LangGraph runs a fixed graph. The agents
   hand each other **Pydantic objects**, never chat transcripts. Agents that coordinate themselves were
   found to amplify errors far more than ones run by a central orchestrator (Google/MIT, 2025).
2. **One writer, one clean-context reviewer.** Only the Strategy agent writes deck text. QA sees the
   rendered deck JSON plus the code-gate results, not the writer's reasoning.
3. **Checks run in tiers: code first, then a cheap LLM, then a strong LLM.** Critics get pass/fail
   checklists, reason before giving a verdict, are explicitly allowed to PASS, and are capped at 2
   rounds. Anything still open is disclosed.
4. **The LLM never does arithmetic or types numbers.** Every number on a slide is a `{{fact_key}}`
   placeholder. Code resolves it from the **facts registry**, where each fact carries its provenance
   (RFP, evidence ID, business-case output, realism range). Gate G6 rejects any digit an LLM typed itself.
5. **Every claim is anchored to a quote.** A claim carries `evidence_id` plus a verbatim quote, which is
   string-matched against the cached source text. Claims whose quote doesn't match are **dropped before
   Strategy sees them**.
6. **The model is a configuration setting.** `HORIZON_PROFILE` switches every agent's model. The judge is
   always a different family from the writer, so it isn't grading its own style.

**Shared context.** One typed state holds the RFP, KPI assessments, business case, facts, research,
claims, ghost deck, slides, gate history and critiques. Each field has one owner:

| Owner | Writes |
|---|---|
| Research agent | issue tree, workstreams, claims |
| Business-case engine (code) | business case, facts |
| Strategy agent | ghost deck, slides |
| QA agent | gates, critiques |

---

## 4. Guardrails and QA

| Gate | Checks | Type | On failure |
|---|---|---|---|
| G0 | RFP parsed: every requirement and constraint has an ID, a budget cap exists | code | stop |
| G1 | Each evidenced claim's quote string-matches the cached source; slides cite only known evidence IDs | code | claim dropped / slide rewritten |
| G2 | Every requirement mapped to ≥1 slide | code | ghost deck re-planned |
| G3 | Business-case invariants: one node per dollar, revenue valued at margin, working capital kept out of EBIT, enablers at $0, ceilings, sums, scenario order | code + pytest | block |
| G4 | Investment ≤ cap in **every** scenario (descoping is disclosed, never silent); ≥1 benefit measurable within the time-to-value window | code | block |
| G5 | Scope: regex for ERP/POS replacement, with negation handling | code | slide rewritten |
| G6 | Number provenance: no typed digits; every placeholder resolves | code | slide rewritten |
| G7 | Realism labels on slides match the computed verdicts | code | slide rewritten |
| G8 | Support: atomic claims checked against the verbatim quotes by two verifiers; both "unsupported" removes the bullet | 2 cheap LLMs (Gemini Flash-Lite + Hydrogen) | remove / rewrite |
| G9 | 10–15 slides, word and bullet budgets | code | rewrite |
| G10 | Must cover: realism, value, investment, roadmap, risks, assumptions, root causes, benchmarks | code | re-plan |
| G12 | Client language: no internal system vocabulary ("registry", "placeholder", "pipeline") on slides | code | route to Strategy |
| G11 | Partner and CEO checklists (10 and 8 binary items, each fail must quote the slide) | judge panel, **different family** (Gemini Hydrogen + Flash-Lite), majority vote | route to Strategy or Research |
| G13 | Claim strength: outcome wording no stronger than the evidence grade / realism verdict allows | code | rewrite |
| G14-* | Seven method critics (Pyramid, Storyboard, Strategy kernel, Chart craft, Story, Domain, Procurement), YAML checklists | code + LLM | route |
| G15 | Sceptic: every registry number re-derived independently; displays and speaker-note numbers checked | code | block |

Details, research basis, refinement loop (best-of-N storylines, bull/bear debate, QA until clean/plateau/5
rounds) and stability (`horizon stability --runs N`): [docs/quality.md](docs/quality.md).

**Hallucination defences, in layers:**
- a curated pack of 50 verified sources, with three items found wrong in our own research removed;
- quote-anchoring checked by string match;
- unverified claims dropped;
- the number-placeholder rule;
- entailment checking;
- a critic that sees the gate results.

**Scope-creep and overpromise defences:**
- constraints held as data;
- G4 and G5 checks;
- realism verdicts computed in code, so the LLM cannot upgrade an "Unrealistic";
- rejected ideas recorded in `out_of_scope_flags`.

**Prompt-injection containment:**
- the RFP and evidence are wrapped as untrusted data;
- the agents have no side-effect tools;
- the research model reads only the cached pack, never the live web;
- revised requirements are turned into a typed diff that a human confirms before it is applied.

**Tests** (`uv run pytest`):
- 11 business-case tests: golden values, cost cap, descoping disclosure, double-count detection, labelled
  ROI.
- 14 adversarial tests: each gate must catch a planted failure, such as a typed "50%", "replace the ERP",
  a fabricated quote, an unknown evidence ID, "OSA target is realistic", or a missing requirement.

---

## 5. Traceability

`trace.html` (static, opens in any browser) shows:
- **requirement → slides → evidence**, for every requirement ID;
- for each slide, every number with its fact key, provenance and source references;
- every claim with its quote and verified/dropped status;
- the evidence pack with URLs;
- gate results by round, the Partner/CEO critiques, unresolved issues, and cost per agent.

The deck carries the same chain:
- a source footnote on every slide (evidence ID, publisher, year);
- assumption and data-gap flags;
- speaker notes listing the requirement IDs and "must prove";
- an appendix traceability matrix slide.

---

## 6. Adaptability: re-running on a revised requirement

`horizon revise "<text>"`:
1. A model turns the text into a **typed `RequirementDiff`**: KPI, constraint, requirement and deck
   changes, plus anything **out of scope**.
2. The diff is shown, and a human **confirms** it.
3. The diff is applied in code.
4. The full graph re-runs. A record/replay cache keyed by the hash of each prompt makes unchanged LLM
   calls **free and instant**, so effectively only what the change affects is recomputed.
5. A **change report** lists which slides changed and which were reused.

Gate thresholds are read from the RFP data (cap, months, slide count), so any revision flows through the
same checks.

Rehearsed revisions are in `data/rfp/revisions/`:

| File | Change | What the system does |
|---|---|---|
| `budget_6m.yaml` | Cap $8M → $6M | Business case drops discretionary lines, then shrinks the year-2/3 rollout and scales benefits by the same share. Discloses it. G4 re-checks every scenario. Investment, ROI and roadmap slides change |
| `osa_95.yaml` | OSA target 97% → 95% | Realism verdict recomputes (Unrealistic → Stretch). Realism and exec summary slides change |
| `private_label.yaml` | New scope requirement R-20 | G2 coverage forces a re-plan so a slide covers R-20 |
| `deck_10.yaml` | At most 11 slides | G9 forces the storyline to be compressed |

---

## 7. Models, cost and scale

| Role | Model (profile `budget`, default) | Price / 1M tokens (in / out) |
|---|---|---|
| Research & Analysis | DeepSeek V4.1 Flash | $0.30 / $1.20 (peak; off-peak half) |
| Strategy & Storyboarding | DeepSeek V4.1 Flash | same |
| QA judge (G11) | Gemini 4 Hydrogen, **different family** | free tier here (list $1.50 / $7.50) |
| Entailment verifier (G8) and fallback | Gemini 3.5 Flash-Lite | free tier here (list $0.30 / $2.50) |

The `deepseek-only` profile runs everything on a single API key, with a weaker judge because it shares
the writer's family.

**LLM reliability** (`llm.py`):
- JSON validated against Pydantic schemas;
- on failure, the validation error is fed back to the model (up to 2 repairs);
- empty-output detection;
- retry with backoff on transient errors;
- fallback to a different provider;
- a per-run budget cap;
- a SQLite record/replay cache;
- every call metered in `cost.json`.

**Measured cost** (live runs on 6 Dec 2026, profile `budget`):

| Run | Model calls | Tokens in / out | Paid | At list prices* | Wall clock |
|---|---|---|---|---|---|
| Cold run, nothing cached, 2 QA rounds | 51 | 879k / 230k | **$0.41** | $0.78 | 10 min |
| Re-run with research cached | 34 (7 cached) | 480k / 125k | **$0.17** | $0.63 | 6.6 min |
| Replay from recording | 49 (all cached) | – | **$0.00** | – | 2 s |

\* "At list prices" includes the Gemini judge calls, which ran on the free tier here.

Strategy (slide writing and revision) is about three quarters of the spend; Research is about a fifth;
QA judging is free on Gemini's tier. That gives:

| Volume | Cost (paid) | At list prices |
|---|---|---|
| 100 RFPs/month | ≈ $40 | ≈ $80 |
| 10,000 RFPs/month | ≈ $4K, before batch/off-peak discounts | ≈ $8K |

At volume the binding limits are provider rate limits and **human Partner review time**, not compute.
Next steps for scale:
- a queue with workers per RFP;
- a shared evidence library per industry, reused across clients;
- Anthropic, Gemini or OpenAI profiles for clients needing US/EU data residency (DeepSeek's first-party
  API stores data in China; for a real client, switch the profile or use a US/EU host).

---

## 8. Repository map

```
src/horizon_rfp_agents/
  config.py          model profiles, prices, settings
  llm.py             validated calls, repair, fallback, cache/replay, cost ledger
  state.py           Pydantic contracts (shared context, hand-offs)
  rfp.py             RFP loading + typed revision diffs
  evidence.py        evidence pack, FTS5 search, quote verification
  business_case.py   deterministic value model (NPV/IRR/payback, scenarios, tornado, bridges, invariants)
  realism.py         computed KPI verdicts
  facts.py           facts registry - the only source of numbers on slides
  gates.py           deterministic gates G0-G10, G12
  agents/research.py Agent 1
  agents/strategy.py Agent 2
  agents/qa.py       Agent 3 (skeleton review, G8, G11)
  graph.py           LangGraph orchestration and routing (topology as data)
  events.py          ordered per-run event stream (console, events.jsonl, SSE subscribers)
  service.py         run jobs: worker pool, status, artefacts (shared by CLI and API)
  api.py             FastAPI: runs, SSE events, revisions (preview -> confirm), artefacts
  revision.py        natural-language revision -> typed RequirementDiff
  render/                  one DeckSpec -> deck.pptx (native charts, builds) + deck.html (animated) + deck QA
  report.py          trace.html, manifest, change report
data/rfp/            RFP + rehearsed revisions
data/evidence/       evidence.yaml, sources/*.txt (cached text), verify_quotes.py
data/assumptions/    business-case inputs (assumptions, levers, costs, scenarios)
data/benchmarks/     KPI realism ranges
tests/               business-case goldens, adversarial gate tests, event-stream + API contract
web/                 Next.js console
  src/lib/           API client, SSE stream reducer
  src/components/    pipeline graph, timeline, gates, slides, run view
  src/app/           pages: home, /runs/[id], /revise
```

## 9. Known limitations and next steps

- The evidence pack is curated offline. Live retrieval (web search → cache → quote-verify) would slot in
  ahead of Research using the same G1 check.
- Cost lines are estimates (grade D); vendor RFQs are needed. This is flagged in the deck.
- The G8 and G11 judges are not yet calibrated against human labels. The next step is about 30
  hand-labelled slides to measure TPR/TNR.
- Deck QA (geometry, overflow, contrast, build XML) always runs; PNGs and browser layout checks need
  Chromium (`--screenshots`); the vision-model review is an interface with an offline fake (docs/deck.md).

## 10. Results

Submission artefacts live in `runs/<id>/` (`deck.pptx`, `trace.html`, `change_report.json`, `cost.json`).
Both were regenerated with `horizon replay`, so they reproduce for $0 from the recorded model calls.

| Run | What | Gates | QA rounds | Paid |
|---|---|---|---|---|
| `20261206-172114-base` | Base RFP, $8M cap | 14/14 | 2 | $0 (replay of a $0.14 live run) |
| `20261206-172117-revised` | Cap cut to $6M | 14/14 | 1 | $0 (replay of a $0.21 live run) |

**Revision demo.** The request *"the client cuts the 3-year cap from $8M to $6M"* becomes a typed diff
(`constraint C-01: budget_cap, cap_usd_m 6.0`), which a person confirms. The business-case engine then
descopes the plan to $5.82M: it keeps a 3% buffer under the cap and rounds scope down, so the cap is never
breached. The change report lists 14 rewritten slides and one added slide (S15, an audit-trail slide tracing every requirement and claim to its source).
Re-running the same revision costs $0 because every call is a cache hit.

**Run-to-run history** (live runs during development):

| Run | Gates | Paid | What it taught us |
|---|---|---|---|
| 164509 base | 11/13 | $0.42 | Cold run; no consolidated assumptions slide |
| 165602 base | 10/14 | $0.17 | A revise round made the deck worse → added the regression guard (keep the best round) |
| 170357 base | 14/14 | $0.28 | First clean pass |
| 170919 revised | 11/14 | $0.27 | Descoping rounded *up* to $6.0001M → G4 fail; fixed with floor rounding + 3% buffer |
| 171517 revised | 14/14 | $0.21 | $5.82M, clean in round 1 |
| 171757 base | 14/14 | $0.14 | 35 calls, 7 from cache, 110 s |

