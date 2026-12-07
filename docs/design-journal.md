# Design journal: how we got to this system

This is the story of the thinking, kept as we go. `decisions.md` records *what* we chose; this file
records *how we reached it*: the questions we asked, what we learned, and why each step followed.
It is the source for the "how we built it" section of the final write-up and demo.

Method we follow throughout:

1. **Understand the human first.** Who does this work today, how do they think, how do they reach a
   conclusion, where are they strong, where do they fail?
2. **Replicate the strong parts faithfully** as agents, contracts and checks.
3. **Improve on the weak parts by 10x**, mostly with things a person can't do cheaply: check every
   claim, recompute every number, run every critic every time, never forget context.
4. **Look for what already exists** before building, and build only the step beyond it.

---

## Entry 1 · What problem are we actually solving? (6 Dec 2026)

**The question.** The brief (two pages) asks for "a multi-agent RFP response system": three agents that
turn a client RFP into a proposal a CEO would sign off. The test client is Horizon Retail Group, a
fictional grocer with 150 stores, weak forecasts, stockouts and waste.

**How the work happens today, with people.** A CEO with a hard problem goes to a consulting firm
(McKinsey, BCG, PwC, KPMG…). There are two stages, and the difference matters:

| Stage | What happens | What the consultants have |
|---|---|---|
| A. RFP / proposal (the pitch) | The client sends a short brief. Firms reply with a proposal to win the work. | Only the brief and public knowledge. No internal data. |
| B. Engagement (the job) | The winning team spends months inside the company: SOPs, data, interviews. | Everything. |

**What we realised.** The brief asks for stage A. The input is one page: 8 KPIs, a scope list, 6 hard
rules. That is why the brief demands "assumptions and data gaps flagged": a good proposal is honest
that it hasn't seen the data yet, and its first phase *is* the diagnostic.

**Decision.** Build stage A properly. Treat stage B (reading the client's SOPs, data, policies, with
retrieval and tabular querying) as the next product: "the same agents, given access to the client's
data, become the engagement team."

**General or specific?** The brief says "build the system, not a retail platform." So the engine is
general (any RFP in, a proposal out) and it is proven on one RFP. Today the engine is general but the
evidence base is grocery-specific; that is a stated limit, not a hidden one.

## Entry 2 · Who is the user? (6 Dec 2026)

We first pictured selling this to CEOs and CFOs instead of consultants. On reflection, the person who
*operates* it is the proposal team (an engagement lead, a partner); the CEO is the person who *reads*
the output. A "second opinion for CEOs" tool is a later extension. This shaped the UI rework: the
console speaks to a proposal owner (plain steps, an Overview with the verdict, the money ask and
which targets are realistic), not to an engineer.

## Entry 3 · Where the wisdom comes from (6 Dec 2026)

**The question.** How does an agent get a senior consultant's judgement, not a chatbot's?

**Our idea.** A knowledge funnel: fundamentals (books, method), expert practice (how top firms work),
cases (who faced this problem and what happened), research (papers for newer ideas), recent news.
Sources must be ranked: a white paper or peer-reviewed study is not a Facebook post.

**What already existed in the system.** An evidence pack of 50 sources, each typed (academic,
government, industry body, analyst, company report, vendor, media), graded A–D, with the exact quote
checked against the saved page. Claims whose quote can't be found are dropped. No social media.

**Gaps we found.** No explicit fundamentals layer, no structured case library, no live news, and
**zero GCC sources** (12 US, 5 UK, the rest global).

## Entry 4 · Same question, same answer (6 Dec 2026)

**The concern.** If the system says "do A, B, C" today and "do U, V, W" tomorrow for the same brief, a
CEO can't trust it.

**What we tested.** Two fresh, paid runs of the same brief:
- identical numbers and verdicts ($7.73M of the $8M cap; 5 targets "Stretch", 3 "Unrealistic";
  14/14 checks), because code computes them;
- different headline wording.

**What research says.** Even at temperature 0, LLM servers aren't deterministic: Qwen3-235B gave 80
different outputs in 1,000 runs because results depend on batch size (Thinking Machines, 2025).
Through an API you can't fix that, so you engineer stability around the model.

**Decision.** Substance is fixed in code; wording may vary. An unchanged brief replays exactly from the
cache. Still to do: lock the chosen levers and their order once they pass review, vote across runs on
key decisions, and report a run-to-run stability score.

## Entry 5 · What the assessor told us on the call (6 Dec 2026)

Not in the PDF:
- the solution must be **compliant**;
- pick a region; they are **targeting the GCC**;
- show **scalability** in the code;
- it must be **production grade**, end to end.

**Implications we identified.**
- GCC evidence is missing.
- Briefs go to DeepSeek's API, a data-residency problem for GCC clients.
- No Arabic.
- One machine with files on disk.

## Entry 6 · Testing it as a real user (6 Dec 2026)

Watching one real run through the new screens showed that an unchanged brief returned in 3 seconds
for $0 while the dialog promised "2–5 minutes, $0.15–0.40". We made the dialog honest and added
"Redo every step from scratch". Lesson: a product must tell the user the truth about cost and time.

## Entry 7 · Don't rebuild what exists: the deep research (6 Dec 2026)

**Why.** There's no point building from scratch if others have already figured it out. We need to
know what exists, learn from it, and go a step beyond.

**How.** Six parallel research tracks: market products and firms' internal tools; open source and
agent skills; academic research; how consultants actually work (plus the books whose methods could
power critics); the GCC domain and law; production architecture. Notes:
`../research_notes/AI consulting proposal systems GCC/`; report:
`../reports/AI consulting proposal systems GCC.md`.

### How a consultant thinks: replicate, then improve

| Step a consultant takes | What humans do well | Where humans fall short | How the system replicates it | How it can be 10x better |
|---|---|---|---|---|
| Read the brief and the client | Listen, read between the lines | Executives say consultants don't listen and send generic proposals (Source Global Research survey, 400+ executives) | Intake parses every requirement, constraint and KPI into typed objects | Traceability: nothing in the brief can be silently skipped (requirement → evidence → slide) |
| Day-1 hypothesis | A partner's instinct gives a 70–80%-right answer on day one | Instinct goes untested; anchoring | The Strategy agent drafts the answer first (pyramid, SCQA) | Generate several competing storylines, score them, keep the best; state what would disprove each |
| Issue tree (MECE) | A structured breakdown | Gaps and overlaps go unchecked | Research agent decomposes into root causes and levers | MECE and coverage checked automatically |
| Find evidence and benchmarks | Firm knowledge, networks | Slow; citation errors (Deloitte Australia 2025 and Newfoundland 2025 reports cited sources that don't exist) | Graded evidence pack with exact quotes | Every quote string-matched to the source; claims without evidence are removed, not hidden |
| Size the value | Analyst spreadsheets | Arithmetic slips, double counting, optimism | Business case computed in code | Same numbers every run; double counting blocked; low/base/high cases always shown |
| Ghost deck (titles first) | Storyboard before analysis | Skipped under time pressure | Ghost deck is a required step, reviewed before any slide is written | Title-only tests run every time (does it read as a story from the titles alone?) |
| Partner review | Experienced judgement | Partners are busy; reviews are uneven | Partner and client-CEO critics with checklists and quality gates | Every critic, every check, every run; judge from a different model family; panels of judges |
| Be honest about targets | Good partners push back | Ambitious proposals win, then delivery falls short; only 38% of clients see value above the fee (2017 US study) | Realism verdicts computed against real-world benchmarks | The system cannot upgrade "Unrealistic" to please the client |
| Client changes something | Rework over days | Rework is expensive, inconsistent | Revision flow: restate the change, confirm, rewrite only what's affected | Minutes, with a diff of exactly which slides moved |

Research also gives a warning we design around. In the Harvard/BCG study of 758 consultants, AI
users did about 40% better on tasks inside the AI's competence but were 19 points *less* likely to be
right on a task outside it, because they trusted confident output. So our system must show its
uncertainty, its evidence and its gaps, not just its answer.

### What the research concluded

**What exists.**
- **Big firms automate drafting** (McKinsey Lilli, BCG Deckster, Bain Sage, Big Four agent platforms), but internally and without published checks.
- **RFP tools such as Loopio and Responsive** reuse past answers from a library. A strategy proposal needs a new diagnosis each time, which a library can't give.
- **Deck tools (Gamma, Presenton)** look polished but generic. Tome shut its slides product in 2025.
- **Open source:** research engines are mature (GPT Researcher, STORM, DeerFlow). Consulting-specific agents are small 2026 skill repos.
- **No one combines** claims tied to verified sources, numbers computed in code, consulting storyline logic, Partner and CEO critique, and an audit trail. Our system already does.

**What has already been figured out (so we reuse it).**
- **Critics:** they work when they check against something outside the model (sources, code, tests) or come from a different model family. Same-model debate rarely helps.
- **Personas:** they don't make answers more accurate. They're useful as distinct checklists, so we name critics by *method* (Minto, Zelazny, Rumelt, Duarte) and cite the books rather than impersonating people.
- **Judges are biased:**
  - they favour their own outputs even with a rubric;
  - 55% of A/B verdicts flip when the order is swapped.
  - Fixes: yes/no checklist items, scoring in both orders, and panels of judges from different families.
- **A quote existing isn't enough.** We must also check that the quote *supports* the claim.
- **The top failure is overconfidence** (consulting benchmarks about 57–58%). We need a gate that matches how strongly a claim is worded to how strong its evidence is.
- **Practitioner methods worth taking:**
  - a first-day answer with a stated way to disprove it;
  - an outline of slide titles tested on its own;
  - a sceptic that recomputes every number;
  - a claim dies if two verifiers flag it;
  - a bull vs bear debate, with the Partner deciding.
- **Production:** stay in Python, since the work is waiting on the network. Split the API from the workers. Use Postgres for run state and the queue, Redis for live progress, a model gateway (LiteLLM) with routing by region, and tracing. Kafka, Kubernetes and Temporal go on the roadmap, not into this build.

**GCC specifics we must add.**
- **Peers:** Spinneys and The Sultan Center are closest to our client's size.
- **Margins:** thin; BinDawood's net margin is about 4.3%.
- **Competitor:** Lulu runs RELEX forecasting across 250+ stores.
- **Waste and imports:** Saudi food loss and waste baseline 33.1%; about 62% of GCC food is imported.
- **Seasonality:** Ramadan moves about 11 days a year.
- **Data law:** Saudi Arabia's PDPL limits sending personal data abroad, so DeepSeek's API (China) and global Gemini can't receive client personal data.
- **In-region model options:** Core42, HUMAIN/Groq and Oracle Abu Dhabi running gpt-oss.

**Our step beyond (the build list, ranked).**
1. GCC evidence (about 10 sources through the quote check).
2. A compliance layer: data classes, PII redaction, model routing by region, a compliance slide.
3. A gate matching claim strength to evidence strength.
4. Stable headlines plus a stability score.
5. ARCHITECTURE.md with the plan for 10x and 100x scale.

Then: Ramadan seasonality, the "does the source support it?" check, judging in both orders, charts and a visual review of the rendered slides, and a compose stack with Postgres and Redis.

Full report: `../reports/AI consulting proposal systems GCC.md`.

## Entry 8 · Build everything, in parallel (6 Dec 2026)

**Decision (user).** We have two more days, so we build the whole list, not just the top 5, to production grade, with tests.

**How we organised it.** Seven engineers (agents) worked in parallel, each in its own git worktree and branch, owning separate files:

| Branch | Owns | Why it exists |
|---|---|---|
| `feat/runtime` | Postgres/file run store, job queue, separate workers, resumable runs, cross-replica event streaming, health, metrics, tracing | So a run survives a crash and scales out (assessor: scalability) |
| `feat/infra` | Dockerfiles, docker-compose, Kubernetes (Kustomize, KEDA autoscaling on queue depth, NetworkPolicies), CI/CD, load test, ARCHITECTURE.md | Shows the system can be deployed and scaled, including in-region GCC deployment |
| `feat/gateway` | Model gateway (LiteLLM-compatible), routing by region, data classification, PII redaction, hash-chained audit log, AI register, human approval | Compliance: Saudi PDPL / UAE PDPL / DIFC Reg. 10 |
| `feat/knowledge` | Ingestion, hybrid vector + keyword search (pgvector), knowledge graph, method library, tabular querying | The "knowledge funnel" idea from Entry 3, and groundwork for stage B (reading client data) |
| `feat/gcc` | 15–25 quote-verified GCC sources, GCC benchmarks, Hijri/Ramadan seasonality | The region the assessor targets; zero GCC sources before |
| `feat/quality` | Claim-strength gate, support check, judge panel and both-order judging, method-named critics, best-of-N storylines, stability score | What the research says actually improves accuracy |
| `feat/deck` | Native charts, process-flow diagram, animated HTML deck, visual QA | The CEO deck should build itself, click by click |

**Choices we kept, and why.**
- **Python, not Node or Rust.** The work waits on model answers, so language speed doesn't matter, and the agent ecosystem is Python-first.
- **LangGraph, not our own harness.** A fixed graph keeps hand-offs typed and loops bounded (decision 1), and its Postgres checkpointer gives resumable runs.
- **Kafka and Temporal stay on the roadmap.** At this load (tens to hundreds of runs an hour) they add operating cost without benefit. ARCHITECTURE.md says when they would be justified.

### 8a · Production runtime (feat/runtime)

**What we built.** Runs now go through `horizon_rfp_agents/runtime/`: a run store (files in dev, Postgres in production), a Postgres job queue with separate `horizon worker` processes, runs that resume after a crash, live events that work from any API replica, tenants with API keys, per-tenant limits, and Prometheus, OpenTelemetry and JSON logs. Dev mode still needs nothing installed. Full contract: `docs/runtime.md`.

**Decisions and why.**
- **Queue on Postgres (`SKIP LOCKED` plus leases), not Celery/arq.** Runs already live in Postgres, so a run and its job are written in one transaction. That is one fewer stateful service, and our load is a handful of multi-minute jobs. Sources: Postgres docs, pgqueuer, brandur.org, PlanetScale.
- **Resume with LangGraph's checkpointer, not our own step table.** It is the framework's durable-execution mechanism. With `durability="sync"` every finished node is saved, and re-run model calls come free from the replay cache. Source: LangGraph durable-execution docs.
- **Events: the store is the source of truth; Redis Streams only wakes readers.** A lost message can delay an event but never drop or reorder one. Plain pub/sub was rejected because it loses messages.
- **Run inputs stored as `json`, not `jsonb`.** A test caught this: jsonb reorders keys, which changed the prompts and broke replay-cache hits.

**Tested offline.** A worker process is hard-killed inside QA and a second one resumes at QA with a gap-free event log. Also tested: retry resumes rather than restarts, cancellation, graceful drain, S3 + Redis via moto/fakeredis, and real Postgres via `pgserver`.

## Entry 9 · Putting the pieces together (6 Dec 2026)

**What happened.** The branches were built separately, so the work was in the joins. Merged in this order: GCC evidence, then the gateway and compliance layer, the runtime, the quality layer and the infrastructure. Each merge had to pass the offline test suite before the next one started.

**Joins that needed thought.**
- **Compliance had to follow runs into the workers.** The gateway branch put its hooks (residency policy, redaction, hash-chained audit log, approval) into the old in-process runner. The runtime branch replaced that runner with a queue and workers. Without a fix, every run started from the API would have skipped compliance. The hooks now live in the worker's executor too, and a failed or cancelled run still writes its compliance record.
- **Approval is a release gate, not a start gate.** The pipeline runs in full; the run then waits as `awaiting_approval`, and the deck is withheld (HTTP 409) until a named reviewer approves. That matches how a partner signs off a proposal: they review the finished thing. `awaiting_approval` and `rejected` count as finished, so workers never pick those runs up again.
- **The tenant comes from the API key, not the request.** When API keys are on, the key decides the tenant, so one client cannot claim another client's residency profile. Without keys (local development), the caller may name it.
- **Approval works with cloud storage too.** Approving a run rewrites approval, audit and compliance files. With S3 those files are downloaded to a scratch folder, changed and uploaded again, so the audit chain stays intact whichever store is used.
- **Revisions reuse the baseline's locked levers**, so the worker now fetches `locks.json` along with the baseline's slides. A revised brief keeps the same strategic choices unless the change forces a new one.
- **Infrastructure had assumed the wrong queue.** The infra branch scaled workers on a Redis Streams lag, but the runtime queues jobs in a Postgres table. Workers now autoscale on a count of queued rows; Redis only carries live events. Lesson: parallel builders need the interface written down before they start, not after.

**Expected break.** Every prompt change (GCC evidence, quality gates) means the recorded answers no longer match, so replay misses. One paid live run re-records them; that is the final step before the demo.

**Decision (user, 6 Dec).** The GCC brief (`data/rfp/horizon_gcc.yaml`) is now the default; `HORIZON_RFP=horizon` brings back the original. Consequence the user signed off: on GCC benchmarks the revenue KPI (K-REV) moves from Stretch to Realistic. Model calls still go to DeepSeek and Gemini (the residency profile stays `global`), because we have no in-region model keys. The compliance slide states that processing happened outside the GCC rather than hiding it; `HORIZON_RESIDENCY=gcc` would refuse those calls.

## Entry 10 · The knowledge funnel and the deck that builds itself (6 Dec 2026)

**Knowledge funnel (Entry 3, now built).**
- All evidence, plus any client document (PDF, Word, Excel, CSV, web page), is cut into passages. Each passage is an exact slice of the source, so a quote copied from it still passes the quote check.
- Search combines keyword matching with meaning-based matching. The meaning-based model reads Arabic, which matters for the GCC. On 22 paraphrased test questions the right source ranks first 86% of the time and is in the top five 95% of the time. Keyword search alone scored 73% and 86%.
- A reranker made results slightly worse, so it stays off. We measured that rather than assumed it.
- The knowledge graph links requirements, evidence, benchmarks, costs, numbers and slides. It is built by code, not by a model, so it can answer "what changes if the budget cap moves?" exactly: on the current run, 8 costs, 55 numbers and 12 of 14 slides.
- The consulting method library has 11 methods and 84 rules, each a pass/fail check. 55 rules were checked against a fetched source; 29 come from the books and are labelled as unchecked.
- Client tables are queried by SQL through five safety guards: read-only, one SELECT only, no file or network access, and row and time limits.
- **Retrieval stays off by default for the Research agent.** With it off, prompts are byte-identical and the recorded answers replay; turning it on needs the index built on every machine (6 minutes, about 2 GB of memory). It is a stage-B feature (reading a client's own documents), switched on with `HORIZON_RETRIEVAL=on`.

**Deck.**
- One slide spec drives both PowerPoint and an animated HTML deck, so the two cannot drift apart.
- Charts are native and editable (KPI ranges, benefit waterfall, investment against the cap, scenarios, tornado). The roadmap shades the Ramadan windows, and a supply-chain flow diagram uses the client's own numbers.
- Slides build click by click in both formats.
- A visual check measures overflow, overlap, font size, contrast and density on every slide. It never fails a run, only reports.
- Not verified: PowerPoint itself was not available, so the click builds follow the structure PowerPoint saves but have not been opened in PowerPoint.

---

## Entry 11 · First live runs on the Gulf brief (7 Dec 2026)
- Decision (user): the Gulf (GCC) brief is the default, including the K-REV target moving from Stretch to Realistic.
- Run 1 stopped: Gemini rate limits opened the circuit breaker, and the fallback was also Gemini. Fix: rate limits are waited out, not counted as failures; a spent daily quota is detected from Gemini's error body and skips that model for the day.
- Decision (user): "if Gemini is down or gives an error, use DeepSeek as judge as well as fallback". The judge chain is now: requested judge → other cross-family judge → DeepSeek.
- Run 3 finished at 18/23 checks. Five checks were misfiring (scope check missing negations like "defer" and "out of scope"; claim-strength flagging asks and verdicts; citation check scoring code-owned numbers; judges failing items because code checks failed). Calibrated all five.
- Run 4 stopped when Gemini (503) and DeepSeek (connection errors) failed at the same moment. Fix: when every candidate is down, wait one cooldown and retry the whole chain, up to three times.
- Run 5 (runs/20261207-134136-base) finished: rounds went 14 → 18 → 18 → 18 → 19 of 23; the round-3 deck was kept because round 5 had more blocking issues. Final 18/23, 15 issues disclosed, $0.77 paid, 235 calls (53 fell back to DeepSeek), 23 minutes. Claim strength (G13) and citation support (G8) still fail in most rounds.
- User feedback on the deck: clean and professional but visually basic. Animation should explain the solution (problem → flow → outcome), not decorate existing slides. Next: research premium animated explainer decks.

---

## Entry 12 · Any client brief in, and a console that says what it is (7 Dec 2026)
- Problem (user): the console didn't say what the product is for, and there was nowhere to type a brief. "Generate" always ran the shipped Horizon brief.
- **Home page.** It now opens with "What this is": a consulting team pastes a client's RFP, three agents research it, build the business case and write a CEO-ready deck, and you review and release it. Below that is a three-step strip (give the brief → agents build → you review and release) and one primary action, "Start a new proposal". The Horizon brief is now labelled as the sample.
- **New proposal, in three steps (`/new`).** (1) Choose the sample brief, or paste/upload the client's brief (.txt, .md, .pdf, .docx). (2) Check what we understood: client, profile, the eight KPIs (today → target), scope, budget, horizon, time to value, exclusions. Every field can be edited, gaps are marked "required", and an evidence-fit banner is shown. (3) Options (fresh run, named reviewer), cost and time, then Generate. The old one-click dialog is gone.
- **Intake (`intake.py`, `POST /api/intake`, `/api/intake/check`).** One DeepSeek call through the existing `LLM` gateway (cached, brief spotlighted as untrusted) transcribes the brief into a flat `BriefDraft`. A separate deterministic step builds the `RFP`. The model is told to leave unstated items null and list them. Code never fills a gap: a draft is `ready` only when the engine's inputs are present.
- Finding: the engine is not brief-agnostic yet. The business case reads fixed KPI ids (K-REV, K-GM, K-WASTE, K-LOST, K-INV), the renderer indexes KPIs by position, facts need five profile figures, and gate G0 needs a budget cap. Decision: map every brief onto the eight canonical measures in canonical order, and block until each one plus the profile and budget is filled in. KPIs outside the eight are carried as requirements, unrated (they have no evidence range).
- Finding: the realism ranges in `kpi_ranges*.yaml` are absolute year-3 values for Horizon's baseline, so another client would have been scored against Horizon's numbers. Fix: `realism.rebase` carries each range to the client's baseline. Money ranges scale with it, and rate ranges shift by points, matching how the evidence is stated ("-20% to -35%", "+4 to +6 pts"). The shipped baseline returns the range untouched.
- Prompts and slides said "Horizon" literally. They now use the client's first word (`rfp.client_short`). For "Horizon Retail Group" that is "Horizon", so the shipped brief's prompts are byte-identical. Verified: the GCC recorded run still replays with every call a cache hit. One leftover: a schema field description in `state.py` still says "Horizon data" (changing it would change every cached key).
- `StartRun` takes an optional `rfp`. With none, it follows exactly the old path. With one, it validates the RFP, stores it as the run's inputs and as `rfp.json`, and the executor runs it. Custom briefs are offered live runs only, because a replay has no recording for them.
- Honesty about fit: a sector check marks a brief **strong** (grocery/food retail), **partial** (other retail, distribution, CPG) or **weak** (anything else, shown as lower confidence). A warning appears when store count is far from the 50–150-store size that the cost lines assume.
- Tests (`tests/test_intake.py`, fake LLM): extraction, RFP build, gap listing, sector coverage, uploads, API intake and check, StartRun with a custom RFP, the default path unchanged, rebased ranges, and the whole graph plus deck rendering offline on a custom brief.
- Pre-existing, not from this change: `test_recorded_run_replays_fully_through_the_compliance_layer` replays the original brief (the test conftest sets `HORIZON_RFP=horizon`), but the shipped cache now holds the GCC run. It passes with `HORIZON_RFP=horizon_gcc`.

---

## Entry 12 · The studio inside Claude and ChatGPT (7 Dec 2026)
- **User feedback:** the console didn't explain what the platform is for, and "Generate proposal" never asked for
  a brief. A parallel session added a home-page explainer and a brief-intake flow: paste or upload, check what
  was understood, then generate.
- **Decks:** the restyle (midnight, royal blue and gold, embedded Geist) and an animated walkthrough
  (`story.html`) built from the run's facts. In the walkthrough, motion explains the problem and the fix; the
  detailed deck stays the decision document.
- **User request:** "make an MCP for the app to connect it with Claude or ChatGPT… very advanced in terms of
  visuals as well as functionality".
- **Research:**
  - MCP Apps (SEP-1865, stable 2026-01-26) is the shared standard for interactive UI in Claude, ChatGPT, VS
    Code and Goose. A tool links a `ui://` resource through `_meta.ui.resourceUri`; the view talks JSON-RPC over
    `postMessage` (`ui/initialize`, `ui/notifications/tool-result`, `tools/call`, `ui/message`,
    `ui/open-link`, `ui/update-model-context`, `ui/request-display-mode`).
  - Tools with `visibility: ["app"]` are hidden from the model.
  - The Python SDK 2.x ships an `Apps` extension, so we used it rather than hand-rolling the protocol.
- **Design:**
  - The server is a thin, stateless client of our HTTP API, so tenancy, the release gate and the audit log apply
    unchanged.
  - One view, four screens (home, brief check, live progress, dashboard). Data only arrives through the host:
    no network, no CDN, host theme variables honoured. The view keeps the model informed of what the user is
    looking at.
  - Live runs need an explicit confirmation step in the view, and the tool refuses to "demo" a custom brief.
- **Checked:**
  - 5 server tests against a fake API.
  - All screens rendered through a stand-in host in dark, light and 420 px.
  - A Streamable HTTP probe shows the server advertising `io.modelcontextprotocol/ui`.
- **Not yet checked:** inside the real Claude and ChatGPT apps. That needs the server connected as a connector.

---

## Entry 13 · A client's own brief, end to end (7 Dec 2026)
- **First live run on a custom brief:** Northwind Grocers (80 stores, $320M revenue, $5M cap), via the new intake
  flow. The deck was about Northwind throughout. It passed 16 of 23 checks, took 27 minutes and cost $0.54.
- **The real limit it exposed:** cost lines were fixed amounts priced for Horizon's $8M budget. The cautious case
  came to $7.58M, breaking Northwind's $5M cap (G3 and G4 failed) even after optional lines were dropped.
- **Fix:**
  - Cost lines are now priced against a reference client (`cost_reference`: 150 stores, $500M) and scaled by the
    mean of the store and revenue ratios, clamped to 0.35-2.0.
  - Volume-driven lines (SaaS, apps, change, cloud) scale linearly. Platform and integration lines (data, systems
    integration, internal FTEs) scale by the square root, because part of their cost is fixed.
  - Every scaled line says so in its note.
  - For the reference client the factor is exactly 1.0, and the output is byte-identical, so recorded replays
    still work.
- **Result:** Northwind's low/base/high cases come to $4.85M / $4.65M / $4.82M, all under the $5M cap; the base
  case keeps its full rollout.
- **Still open from that run:** one model-typed figure (G6), missing assumptions/benchmarks sections (G10), and
  the Partner and CEO judges asking for revisions.
- **Walkthrough:** scene titles now name each run's client.
- **Product renamed:** now **Mandate** ("Horizon" was the client's name), with a new logo.

## Entry 14 · Anyone can run it on a laptop (7 Dec 2026)
- **The question:** how does a reviewer run Mandate locally without our keys and without the full production
  stack? `compose.yaml` needs about ten secrets and seven services, which is the wrong first experience.
- **What we found:**
  - The API needs nothing external. With no `DATABASE_URL` it keeps runs as files and runs jobs in its own process.
  - The image already contains the recorded model answers, so a demo run costs $0 and needs no key.
- **Decision:** add `compose.local.yaml` (`make local`) with just two containers, the console and the API, plus a
  one-shot step that loads the submission proposals.
  - Nothing is published beyond 127.0.0.1.
  - Keys for live runs come from the reviewer's own `.env` at start-up and never enter an image.
  - **We do not ship our key.**
- **Login removed:** the console's password gate was also removed, at the owner's request. Production puts SSO in
  front of it instead.
- **Checks done here:**
  - The pinned base images exist with exactly the pinned digests.
  - The API ran with production dependencies only and no browser, and a demo run succeeded: 18/23 checks, $0,
    14 slides, deck and walkthrough written.
  - The compose file validates against the Compose specification.
- **Then tested for real:** we installed Docker 29.1 and Compose 2.40 and ran `compose.local.yaml`.
  - Both images built (API about 1 GB, console about 300 MB).
  - The seed step loaded the proposals, the API reported healthy, and the console answered with no sign-in.
  - A demo run inside the containers succeeded: 18/23 checks, $0, 14 slides, 9 seconds. Deck, PowerPoint,
    walkthrough and trace all downloaded.
  - The console was also checked in Chrome.
  - Ports can be changed (`MANDATE_PORT`, `MANDATE_API_PORT`) for machines where 3000/8000 are taken.

---

## Entry 14 · The submission presentation, and an open console (7 Dec 2026)

**The question.** The brief asks for the deck the system generated, and that exists. What was missing is a
short deck about the *system*, for the live demo: how we thought, what we built, what it produced.

**How.** We told the story in the order the work should have happened, even though the real path looped
back several times: understand the brief and the job → learn the craft (research) → design (replicate, then
improve) → build (graph, three agents, guardrails, traceability) → prove (a real run, the output, a client
change, production, limits). Every number on it is read from the submission run's own files; sources are
described by type, not by name. The run is shown as a real screen capture of the console replaying the
submission run. An independent reviewer agent fact-checked the slides against the run files before we
finished. Files: `docs/presentation/index.html` (open in a browser, arrow keys) and
`docs/presentation/Mandate-presentation.pdf`.

**Also.** The console's password gate was removed at the user's request: the console has no sign-in of its
own now. Production should put single sign-on in front of it. The home page's cost tile said "~$0.15",
which no recent run supports; it now says "under $1", matching the live run ($0.77).

## Open threads
- Turn the research into a ranked build list (before the deadline vs. roadmap).
- GCC evidence pack and seasonality (Ramadan, Hijri calendar).
- Compliance architecture (in-region models, PII masking, audit log).
- Scale-out shape (API and workers, Postgres, Redis, model gateway).
- Animated, visual deck.
- Determinism: lock levers, vote across runs, stability score.
