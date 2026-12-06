# Quality layer: gates, critics, judges, refinement and stability

The client told us cost is not a constraint; accuracy, reliability and consistency are. This document
explains every check that stands between a draft and the CEO, what it catches, and the research behind it.
Sources are from `research_notes/AI consulting proposal systems GCC/` (academic_research.md,
consulting_method_personas.md, open_source_and_skills.md) and the report built from them.

Four findings shaped the design:

1. **Critics help only when grounded** in an external signal (code, retrieval, a different model family).
   Same-model self-critique often does no better than voting and can make answers worse
   (Huang et al. 2023, arXiv 2310.01798; Zhang et al. 2025, arXiv 2502.08788). So code decides everything
   code can decide, and every LLM judge is from a different family than the writer.
2. **Judges are biased.** They prefer their own family even with rubrics (Pombal et al. 2026,
   arXiv 2604.06996: >50% more likely to pass their own failed criterion; Awuni et al. 2026,
   arXiv 2609.17857: 3.4–8.4 pt same-family lift, **55.4% of AB/BA verdicts flip on order swap**).
   Decomposed yes/no checklists agree with humans better than holistic scores (TICK, arXiv 2410.03608);
   panels of diverse judges beat one big judge (PoLL, arXiv 2404.18796).
3. **Quote exists ≠ quote supports the claim.** The recipe is atomic-claim decomposition (FActScore/SAFE),
   then an entailment check per claim (MiniCheck, arXiv 2404.10774), with the verifier kept away from the
   writer's reasoning (factored Chain-of-Verification, arXiv 2309.11495).
4. **Overconfidence is the top failure** of AI consulting memos (Top-MC benchmark, Nov 2026): agents
   acknowledge uncertainty and then recommend further than the evidence allows.

Personas do not raise accuracy (Wharton GAIL 2025, arXiv 2512.05858; Zheng et al. 2024,
arXiv 2311.10054), but distinct checklists do (ChatEval, arXiv 2308.07201). So critics are named by
**method**, carry citations, and are checklists, not impersonations (consulting_method_personas.md §7).

---

## The gates

| Gate | What it checks | Tier | Blocks? |
|---|---|---|---|
| G0–G7, G9, G10, G12 | Unchanged (RFP parsed, quotes match source, coverage, business-case invariants, cap, scope, number provenance, realism labels, format, must-cover, client language) | code | yes |
| **G8 Support** | each cited atomic claim is entailed by its verbatim quote; two verifiers remove a claim | LLM ×2 | no (routes fixes; removals are applied) |
| **G11-partner / G11-ceo** | Partner and CEO sign-off as binary items with evidence pointers, judged by a cross-family panel | LLM panel | yes |
| **G13 Claim strength** | wording certainty ≤ what the evidence grade / realism verdict allows | code (+ optional LLM) | yes |
| **G14-\*** | seven method critics (YAML checklists in `data/critics/`) | code + LLM | no (major findings route) |
| **G15 Sceptic** | every number on the slides re-derived from source data; displays and speaker notes checked | code | yes |

The catalogue is served to the console at `GET /api/config` (`gates`) from `gates.GATE_CATALOGUE`.

### G13 Claim strength (`quality/claim_strength.py`)

Targets the Top-MC overconfidence finding (academic_research.md §9: "add an evidence-strength vs
claim-strength gate"). Only **outcome** claims are checked (a verb that moves a KPI, value or cash);
actions we control ("we will run the pilot") may be firm.

1. A deterministic lexicon classifies the wording: *hedged* (could, up to, to be tested, a vendor claims),
   *moderate* (expected, our base case models, a study reports), *firm* (will, delivers, bare present tense),
   *absolute* (guarantee, eliminate, ensure, risk-free). Hedges win over modals; absolutes win over all.
2. Each sentence's anchors set the strongest wording allowed; the lowest anchor wins:

   | Anchor | Allowed |
   |---|---|
   | evidence graded A or B (`{{ev.*}}`, or the slide's citations for a quantified claim) | firm |
   | evidence graded C | moderate (attribute it) |
   | evidence graded D / vendor | hedged |
   | business-case projection (`bc.*`, `lv.*`, `br.*`) | moderate ("our base case models") |
   | client target, verdict Realistic / Stretch / Unrealistic | firm / moderate / hedged |
   | any outcome | never absolute |

   A sentence that says a target will be *missed* ("short of the target") is not a promise and is exempt.
3. Optional LLM classifier (`HORIZON_CLAIM_STRENGTH_LLM=1`) on the cheap verifier; it can only make the
   gate stricter (the stronger of lexicon and LLM is used).

The writer's prompt states the same calibration rules, so the gate mostly confirms rather than rewrites.

### G8 Support (`quality/support.py`)

1. Split every slide statement into atomic claims (sentence ends, semicolons, dashes, "while/whereas/but";
   fragments under four words fold back).
2. Keep factual ones: those with `{{ev.*}}` / `{{real.*}}` facts or benchmark language, on slides that cite
   evidence. Plans and recommendations are not entailment targets.
3. Each verifier sees **only** the claims and the verbatim quotes (pack quote + verified research quotes,
   with recorded values) of the cited sources: no speaker notes, no must-prove, no research statements.
4. Verdicts: supported / partial / unsupported / not_factual. A "supported" or "partial" verdict must copy a
   span that exists in the quotes shown, or it is recorded as *unanchored* and not trusted.
5. **Two-verifier rule** (mckinsey-strategy-team: "a weakness two or more verifiers agree on kills the
   claim"): when both verifiers say unsupported, the bullet is **deleted by code** before the critics see the
   deck (never emptying a column; titles and takeaways are routed instead). One flag routes a fix.
   With a single verifier configured, nothing is ever deleted.

Verifiers: `Profile.support_verifiers` (budget: Gemini Flash-Lite + Gemini Hydrogen), filtered to families
other than the writer's.

### G11 Partner and CEO sign-off (`quality/judges.py`, `data/critics/partner.yaml`, `ceo.yaml`)

- Every item is binary with an id (P1–P10, C1–C8). A **FAIL must name the slide and quote a verbatim span**
  from it (or `DECK` for an absence). Fails that do not validate are discarded as unanchored: negative items
  are the most bias-prone (Pombal et al.), so the judge has to show its evidence.
- Each item is decided by **majority across the panel**; the first panel member (the chair) breaks ties.
  Issues survive only if their item failed in aggregate, or (for issues without an item) if a majority
  raised them. A failed item with no concrete issue still reaches the writer.
- Panel: `Profile.judge_panel` (budget: Gemini Hydrogen chair + Gemini Flash-Lite). Members of the writer's
  family are dropped while a cross-family member remains; the `deepseek-only` profile degrades to one judge.
- Items code can decide are decided by code and override the panel: C1 "page one uses my numbers",
  C7 "the same funding ask opens and closes the deck".
- The CEO checklist is the 7-point CEO rubric of consulting_method_personas.md §5 plus "I would sign as is".

### Pairwise comparisons, both orders (`judges.pairwise`)

Used to break ties between candidate storylines. Every panel judge compares A-vs-B **and** B-vs-A; only
order-consistent verdicts count; no consistent verdict means a tie (the first-ranked candidate is kept).
The log records consistent and inconsistent votes, a direct measure of position bias.

### G14 Method critics (`quality/critics.py`, `data/critics/*.yaml`)

Each YAML file has the method, the role, citations, and binary items; `check: det:<name>` items run in
code, the rest go to the panel chair in one batched call per critic, under the same pointer rules.

| Critic | Method and sources | Deterministic items (code) | Judgement items (LLM) |
|---|---|---|---|
| `pyramid` | Minto, *The Pyramid Principle* | governing thought one sentence ≤40 words; recommendation on slide 1–2; full-sentence action titles; ≤15-word titles; 2–5 points per column | no orphan slides; SCQA summary; deliberate ordering |
| `storyboard` | Stratrix storyboard tests; Umbrex | Swap (near-duplicate titles); Proportion (background ≤¼ of body); ends with an ask; rejected options get a slide; biggest risk gets a slide | Paragraph test; Scale test; Fear test |
| `strategy_kernel` | Rumelt, *Good Strategy/Bad Strategy* | guiding policy names what we will NOT do; fluff/buzzword detector | diagnosis; coherent actions; goals ≠ strategy |
| `chart_craft` | Zelazny, *Say It With Charts*; Knaflic | catalogue exhibits, none repeated; ≥3 exhibits; comparison type (time series / component / item) matches the title | right column interprets the exhibit |
| `story` | Duarte, *Resonate* | titles cross what-is / what-could-be ≥2 times; client is the hero | call to action and future state |
| `domain` | Lee et al. 1997 (bullwhip); Chopra & Meindl; Hyndman & Athanasopoulos | bullwhip causes named; fresh vs ambient efficiency/responsiveness; WAPE/MAPE/bias at a level and lag, OSA, waste %; S&OP/IBP cadence | incentives aligned |
| `procurement` | NZ Gov procurement, Canada TBS evaluation guides | every requirement mapped; traceability appendix; slide count; every hard constraint visibly addressed | each requirement answered with substance |

The storyboard tests are written to run on the **ghost deck** (titles + must-prove) as well as on the
finished deck, which is what makes best-of-N storyline scoring cheap.

### G15 Sceptic (`quality/sceptic.py`)

The "skeptic EM" of 30x-mckinsey-research-deck re-derives every number on the pages. G6 already proves
each number came from the facts registry; the sceptic asks whether the registry is right:

- re-derives 134 of the 160 registry facts from the RFP, realism ranges, evidence pack and the **raw
  lever flows and cost lines**, with its own NPV/payback/ROI arithmetic (deliberately not the engine's);
  realism verdicts are recomputed, not copied;
- checks each fact's display string states its value (rounding, %, $B, % change of today);
- flags any number spoken in the speaker notes that matches no registry figure.

A mismatch is a blocker that points at the engine, never at slide wording.

---

## Multi-cycle refinement (`graph.py`)

**Best-of-N storylines.** `storyboard` writes `SETTINGS.ghost_candidates` (default 3) ghost decks in
parallel, each with a different opening mandate (lead with the recommendation / the verdict / the value…).
Each is scored title-only: deterministic items of every critic plus the Storyboard and Pyramid judgement
items. Lowest (major failures, all failures) wins; ties go to the both-order pairwise comparison.
Rationale: verifier-guided selection over plans beats sequential revision for harder problems
(Snell et al. 2024, arXiv 2408.03314; academic_research.md §8: "best-of-N at the storyline level").

**Bull/bear debate, Partner approves.** `skeleton_review` runs `SETTINGS.debate_rounds` (default 1) of a
TradingAgents-style debate (arXiv 2412.20138): the bull argues for the storyline on the writer's model,
the bear attacks it on a different family (adversarial debate helps a judge find the truth when debaters
have evidence: Khan et al. 2024, arXiv 2402.06782). The Partner panel sees both, plus the code storyboard
findings, and approves or sends back; only bear points the Partner accepts become issues.

**QA loop until clean, plateau or cap.** Each round runs G8 (with removals) → code gates → G11 panel →
G14 critics, scores the deck `(blocking fails, serious issues, failed gates, findings)`, and stops when
everything passes (`clean`), when the best score has not improved for `SETTINGS.plateau_patience` rounds
(`plateau`, default 2; avoids over-fitting the judge, academic_research.md §8), or at
`SETTINGS.max_critique_rounds` (`cap`, default 5, was 2). Every round is logged with its score; the
best-scoring round ships and its open issues are disclosed.

## Stability

Hosted APIs are not batch-invariant, so identical prompts can return different wording. We make the
load-bearing decisions functions of computed state and then measure what is left.

- **Computed headline** (`quality/stability_inputs.py`). The governing thought is a template filled from
  the realism verdicts and the business case: *"Fund a {{bc.g0_y1}} stage-gated pilot now: three of your
  eight targets (gross margin, forecast accuracy and on-shelf availability) are not achievable and five are
  stretches; the base case is modelled to pay back {{bc.payback_cash}} on cash."* The writer may polish it;
  the polish is rejected unless every placeholder, KPI name, count and verdict phrase survives, no number
  is typed, and it stays ≤40 words. Every candidate storyline is built on this sentence.
- **Lever lock.** After research, the lever set is chosen by rule (business-case families by recurring
  value; within each, earliest time to value, lowest data maturity, id; then the two quickest enablers) and
  put in every Strategy prompt. When the Partner approves the storyline the levers, governing thought and
  verdicts are frozen into `locks` (state + `locks.json`). A revision run loads the baseline's locks: the
  same levers in the same order, and the same headline unless the verdicts changed.
- **Measured stability.** `horizon stability --runs N [--mode replay|live]` runs the brief N times and
  scores mean pairwise agreement on levers (order-aware), KPI verdicts, the `{fact: display}` pairs on the
  slides, and headline similarity (secondary: titles, gate outcomes), plus a majority vote across runs.
  The score is written into each run's `manifest.json` (`stability`) and `runs/<stamp>-stability.json`.

## Configuration

| Setting | Env | Default | Effect |
|---|---|---|---|
| `max_critique_rounds` | `HORIZON_MAX_ROUNDS` | 5 | QA round cap |
| `plateau_patience` | `HORIZON_PLATEAU_PATIENCE` | 2 | stop after this many rounds without improvement |
| `ghost_candidates` | `HORIZON_GHOST_CANDIDATES` | 3 | best-of-N storylines |
| `debate_rounds` | `HORIZON_DEBATE_ROUNDS` | 1 | bull/bear exchanges before Partner approval (0 = off) |
| `max_skeleton_rounds` | – | 2 | storyline reviews before locking |
| `pairwise_tiebreak` | – | on | both-order pairwise on tied candidates |
| `method_critics_llm` | – | on | judgement items of G14 critics |
| `claim_strength_llm` | `HORIZON_CLAIM_STRENGTH_LLM` | off | LLM certainty classifier for G13 |
| `headline_polish` | – | on | writer polishes the computed headline (validated) |
| `judge_parallel` | – | 3 | concurrent judge calls (free-tier rate limits) |
| `run_budget_usd` | `HORIZON_RUN_BUDGET_USD` | 5.0 | hard paid-spend stop (was 1.50) |
| `Profile.judge_panel` | – | Hydrogen (chair), Flash-Lite | G11 panel |
| `Profile.support_verifiers` | – | Flash-Lite, Hydrogen | G8 verifiers |

## Calls and cost per run (estimate, profile `budget`)

| | DeepSeek (writer, paid) | Gemini (judges, free tier here) | Total calls |
|---|---|---|---|
| Research | 7 | – | 7 |
| Storyline (3 candidates, headline, scoring, tie-break, debate, Partner ×1–2) | 5–7 | 11–17 | 16–24 |
| Slides | 14 | – | 14 |
| Each QA round | revisions: 0–16 | 13 (2 support, 4 sign-off, 7 critics) | 13–29 |
| **Clean in 1 round** | ~27 | ~25 | **~52** |
| **Typical, 3 rounds** | ~41 | ~50 | **~90** |
| **Worst case, 5 rounds** | ~90 | ~75 | **~165** |

Cost: paid (DeepSeek only, ≈$0.01 per writer call, ≈$0.08 for research) ≈ **$0.25 clean / $0.45 typical
/ $1.0 worst case**. At list prices including Gemini (Hydrogen ≈ $0.05 per critic call on a full deck)
≈ **$1.0 / $2.3 / $4**. Before this layer: 51 calls, $0.41 paid, $0.78 list. `horizon stability --runs N`
costs N times this live, $0 in replay. The binding constraint on the free tier is Gemini's rate limit,
not money; production should use a paid Gemini tier (or add a third family to the panel).

## Testing offline

`tests/fake_llm.py` is a deterministic `FakeLLM` with the same `structured(...)` signature. It answers by
schema from the prompt and the real evidence pack, carries a gate-clean 14-slide "good deck", and takes
per-purpose overrides so tests can script failures (a partner that always fails P5, verifiers that reject a
claim, a position-biased pairwise judge, a polish that drops a fact). The whole graph runs offline in
seconds: `tests/test_refinement.py`, `tests/test_stability.py` (including `horizon stability` end to end).

## Known limits

- The lexicon of G13 and the regex checks of G14 are heuristics; they were tuned on the good-deck fixture
  and will need tuning on live output. Each fails towards routing a fix, never towards a silent pass.
- Judges are not yet calibrated against human labels (track Cohen's kappa on ~30 labelled slides).
- Both panel members are Gemini models; a third family would make the panel genuinely diverse.
- The recorded replay cache misses for every changed prompt; a live run is needed to refresh it.
