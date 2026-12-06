# Knowledge layer

`src/horizon_rfp_agents/knowledge/` gives the agents four things they did not have:

1. a **searchable knowledge base** over the evidence pack and client uploads (hybrid keyword + vector search,
   metadata filters, provenance down to character offsets and quote spans);
2. **SQL over client data** (CSV/XLSX in DuckDB, read-only and guarded, with a text-to-SQL tool);
3. a **typed knowledge graph** linking requirements, KPIs, constraints, root causes, levers, evidence,
   benchmarks, assumptions, costs, facts and slides, with impact analysis for revisions;
4. a **method & fundamentals library** of checkable rules (Minto, Zelazny, Knaflic, Duarte, Rumelt, Conn &
   McLean, Lee's bullwhip, grocery fundamentals) and a **case library** of real retailer outcomes.

Everything runs locally on CPU. No document text goes to an external API (GCC data residency).

## 1. Using it

```bash
uv run horizon kb ingest                                   # evidence pack, incremental (first run embeds ~2.5k chunks, ~6 min)
uv run horizon kb ingest --path uploads/ --geography KSA   # client PDF/DOCX/XLSX/CSV/MD/TXT/HTML
uv run horizon kb search "why do shelves go empty" -k 5 --min-reliability B --geography UK
uv run horizon kb graph --export runs/kg --gaps            # JSON (web view) + GraphML; coverage gaps
uv run horizon kb graph --impact C-01                      # what breaks if the budget cap changes
uv run horizon kb graph --evidence-for L1                  # evidence behind a business-case lever
uv run horizon kb methods --applies-to kpi --check code    # rules a gate could enforce on KPIs
uv run horizon kb methods --cases --lever waste
uv run horizon kb load-table data.xlsx && uv run horizon kb sql "SELECT region, SUM(waste) FROM data GROUP BY 1"
uv run horizon kb eval                                     # recall@k on the retrieval eval set
HORIZON_RETRIEVAL=on uv run horizon run                    # Research agent gets top-k evidence, not the whole pack
```

Python API (module functions use a process-wide default instance, configured from the environment):

```python
from horizon_rfp_agents import knowledge
hits = knowledge.search("supplier OTIF definition", k=5, min_reliability="B")   # list[SearchHit]
hits[0].text, hits[0].meta.evidence_ids, hits[0].start, hits[0].end, hits[0].quote_spans, hits[0].cite()
knowledge.evidence_for("stockout root causes", k=10)       # ranked evidence items (+ best chunk)
kg = knowledge.graph(run_dir)                              # KnowledgeGraph (NetworkX MultiDiGraph inside)
kg.impact_of("C-01"); kg.evidence_for("LV-SALES-01"); kg.requirements_without("slide"); kg.unsupported("lever")
knowledge.methods(category="storyline"); knowledge.rules(applies_to="kpi", check="code"); knowledge.cases(lever="waste")
knowledge.sql("SELECT * FROM waste WHERE region = ?", params=["West"])
```

HTTP (mounted additively in `api.py`): `GET /api/kb/search?q=&k=&geography=&min_reliability=&source_type=&topic=&year_min=&year_max=&collection=&mode=`,
`GET /api/kb/evidence?q=`, `GET /api/kb/graph?run=latest` (`{nodes, edges, node_types, edge_types, stats}`),
`GET /api/kb/graph/impact?node=C-01`, `GET /api/kb/graph/evidence?node=L1`, `GET /api/kb/methods`, `GET /api/kb/stats`.

Configuration (environment):

| Variable | Default | Meaning |
|---|---|---|
| `HORIZON_KB_BACKEND` | `sqlite` | `sqlite` (embedded, dev) or `postgres` (production) |
| `DATABASE_URL` | – | Postgres URL; needs the `vector` extension (`uv sync --extra postgres`) |
| `HORIZON_KB_DIR` | `.cache/kb` | embedded index, DuckDB file |
| `HORIZON_EMBED_MODEL` | `intfloat/multilingual-e5-small` | any fastembed model; `hash-512` = offline test embedder |
| `HORIZON_RERANK` / `HORIZON_RERANK_MODEL` | `off` / `Xenova/ms-marco-MiniLM-L-6-v2` | local cross-encoder over the fused top 30 |
| `HORIZON_RETRIEVAL` | `off` | Research agent integration (see §6) |
| `HORIZON_KB_LLM_CONTEXT` / `--llm-context` | `off` | LLM-written context sentence per chunk (evidence collection only) |

## 2. Ingestion

`load → clean → chunk → contextual header → embed → index` (`loaders.py`, `chunking.py`, `ingest.py`).

* **Loaders.** PDF (pypdf, one block per page → section `p. N`), DOCX (headings become markdown headings,
  tables become pipe rows), XLSX/CSV (schema + 50-row sample as text; the full table goes to DuckDB),
  HTML (stdlib parser, scripts dropped), MD/TXT, and the evidence pack's cached sources (provenance header
  stripped, URL kept). Unsupported or broken files are reported, not fatal. Per-file metadata comes from an
  optional sidecar `<file>.meta.yaml`.
* **Cleaning** applies the evidence pack's quote normalisation (curly quotes, dashes, NBSP, soft hyphen,
  whitespace) but keeps line and paragraph structure.
* **Structure-aware chunking.** Paragraph units (sentences for overlong paragraphs) are packed to
  ~1,000 characters (~220 tokens, max 1,600 — inside e5-small's 512-token window); a markdown heading
  opens a new chunk and labels its section; up to 300 characters of trailing units overlap into the next
  chunk. Chunks are **verbatim slices** of the cleaned document (`doc.text[start:end] == chunk.text`), so a
  quote copied from a chunk passes gate G1. Evidence quotes are passed as *protected spans* that are never
  split: a test asserts every one of the pack's quotes lies inside a single chunk.
* **Contextual chunk headers.** Anthropic's contextual retrieval prepends chunk-specific context before
  embedding and BM25 indexing and reported 49% fewer failed retrievals (67% with reranking)
  ([Anthropic, 2024](https://www.anthropic.com/news/contextual-retrieval)). We do it **deterministically**
  — title, publisher, year, geography, source type, reliability, topics, citing evidence ids, section —
  which costs nothing and needs no model; an optional LLM-written sentence sits behind a flag and is never
  used on client documents. The header is indexed but never part of the quotable text.
* **Dedupe and incremental re-index.** A document's id is the hash of its cleaned text (per collection):
  the pack's 75 items map to fewer unique sources (e.g. one GMA report cited by DB-19, DB-20, DB-22 is
  embedded once and carries all three ids). An `index_hash` over text + header metadata + chunker version
  + model decides re-embedding; unchanged documents cost one hash. With `prune`, documents whose items
  disappeared are deleted. New entries in `evidence.yaml` (e.g. the GCC-01..25 items merged from
  `feat/gcc`) are picked up with no code change; items whose cached source is missing are indexed from
  claim + quote and reported.

## 3. Retrieval

`retrieval.py`: BM25 and dense search each return 50 candidates; **Reciprocal Rank Fusion**
(score = Σ 1/(60 + rank), [Cormack et al., SIGIR 2009](https://plg.uwaterloo.ca/~gvcormac/cormacksigir09-rrf.pdf))
merges them without normalising incomparable scores (BM25 vs `ts_rank_cd` vs cosine); k = 60 is the paper's
constant and the common default ([DigitalOcean hybrid-search docs](https://docs.digitalocean.com/products/vector-databases/postgresql/how-to/use-hybrid-search/)).
An optional local cross-encoder reranks the fused top 30. Filters (geography substring, min/explicit
reliability, source type, year range, topics, collection, evidence ids) apply inside **both** legs, before
ranking. Every hit carries document metadata, character offsets, per-retriever ranks and the evidence
quotes located inside it (`quote_spans`). `evidence_items()` aggregates chunks to evidence items,
attributing a shared-source chunk first to the item whose quote it contains.

**Embedding model.** `intfloat/multilingual-e5-small` (384-d, ~100 languages incl. Arabic, MIT, ONNX via
[fastembed](https://qdrant.github.io/fastembed/examples/Supported_Models/)): GCC users may query or upload in
Arabic, and the multilingual model maps Arabic queries onto English passages (see §7). English-only
alternatives (`BAAI/bge-small-en-v1.5`, 67 MB) are one env var away; changing model resets the index.
On this 4-core, 7 GB laptop the full pack (75 items → 57 unique sources → 2,495 chunks) indexed in
6 min wall clock at a 1.9 GB peak RSS (~4 chunks/s under load); later runs only embed what changed.

**Backends** (`stores/`), same interface (`KBStore`), same tests:

| | Embedded (dev) | Production |
|---|---|---|
| Store | one SQLite file | Postgres + pgvector |
| Keyword | FTS5 `bm25()` — true Okapi BM25, porter + unicode61 tokenizer (Arabic tokenises) | `tsvector` GIN index, `ts_rank_cd` (not BM25; only ranks are fused) |
| Vectors | float32 BLOBs, exact numpy cosine | `vector(dim)` + **HNSW** (`vector_cosine_ops`), `ef_search=100`, `hnsw.iterative_scan` when pgvector ≥ 0.8 so filtered queries still return k rows |
| Why | zero ops; brute force is exact and fast below ~100k chunks | pgvector's recommended default index for recall/speed without a training step ([index guide](https://medium.com/@philmcc/pgvector-index-selection-ivfflat-vs-hnsw-for-postgresql-vector-search-6eff26aaa90c)); one database for runs, KB and graph |

Considered and not chosen: LanceDB / Chroma / Qdrant as a second service or extra engine (the run store
is already Postgres; one fewer system to operate in-region), `sqlite-vec` (extension loading is
platform-dependent; at our size exact numpy search is simpler and has perfect recall). The Postgres path
is tested against a real Postgres 16 + pgvector via the `pgserver` dev dependency (or `DATABASE_URL`).

## 4. Structured client data

`tabular.py`: CSV/TSV/XLSX → DuckDB tables (one per sheet, sanitised names). Queries are untrusted
(they may come from a model), so five independent layers apply: exactly one statement that parses as
`SELECT` (`duckdb.extract_statements`); a deny-list of file/network/environment table functions
(`read_*`, `glob`, `query`, `getenv` ...); a **read-only** connection with `enable_external_access=false`
and `lock_configuration=true` (so `SET` cannot undo it, and replacement scans of file paths fail);
bound parameters only; a row cap and an interrupt-based timeout. `TextToSQL` renders the schema with sample
rows, takes SQL from a pluggable generator (`llm_sql_generator` adapts the project LLM client), runs it
through the same guards and retries once with the error message. Tests cover DDL/DML, `COPY`, `ATTACH`,
`PRAGMA`, `SET`, `INSTALL`, file-reading functions, multi-statement and comment tricks. This is the
groundwork for the engagement phase, where agents read the client's own data.

## 5. Knowledge graph

**Research.** Microsoft's GraphRAG builds an LLM-extracted entity graph with community summaries and wins
on *global* sense-making questions ([Edge et al., 2024](https://arxiv.org/abs/2404.16130)), but indexing is
expensive; LazyGraphRAG reports indexing at 0.1% of GraphRAG's cost by deferring LLM work
([Microsoft Research](https://www.microsoft.com/en-us/research/blog/lazygraphrag/)); LightRAG uses
dual-level (entity + theme) retrieval over a lighter graph ([Guo et al., 2024](https://arxiv.org/abs/2410.05779));
and a 2025 analysis finds graphs help multi-hop/relational questions but not simple fact lookup
([Xiang et al.](https://arxiv.org/abs/2506.05690)). Our relational questions — "which evidence supports
lever X", "which requirements have no slide", "what breaks if C-01 changes" — are over entities the
system **already has in typed form** (RFP YAML, evidence pack, benchmarks, business-case inputs, run
artefacts). Regional benchmark overlays (`kpi_ranges_gcc.yaml`) become `bench:<KPI>@GCC` nodes. So we build a **deterministic property graph** from those artefacts: no LLM extraction, exact,
free and reproducible; fact lookup stays with hybrid search.

**Model.** 20 node types (`rfp, requirement, kpi, constraint, benchmark, evidence, source, assumption,
bc_lever, cost, business_case, fact, branch, root_cause, workstream, lever, claim, slide, table, column`)
and 17 edge types, all documented in `kg.py`. Convention: **`A → B` means A depends on / is justified by
B** (slide → requirement it answers, claim → evidence, lever → assumption, cost → budget constraint). Then
*impact of changing B* = `nx.ancestors(B)` and *support for A* = paths along justification edges only
(`supported_by, derived_from, uses, cites, shows, feeds, includes, states`), so a lever does not inherit the
evidence behind the KPI it merely moves.

**Storage.** `kg_nodes(graph, id, type, label, props)` / `kg_edges(graph, src, dst, type, props)` in the
same SQLite or Postgres database (JSONB in Postgres) — property-graph tables without Apache AGE or a graph
database; loaded into a NetworkX `MultiDiGraph` for traversal. Exports: JSON for a web view (React Flow /
d3 friendly) and GraphML (properties serialised as JSON strings).

On the submitted run (with the 75-item pack incl. GCC) the graph has 518 nodes and 1,221 edges:
`requirements_without("slide")` is empty; `impact_of("C-01")` reaches 8 costs, the business case, 55 facts
and 12 of 14 slides; `evidence_for("L1")` returns DB-45, DB-18, DB-14 via `A-WASTE`.

## 6. Research agent integration

`agents/research.py` routes its three "whole pack" prompts (issue tree, workstreams, addressing QA
issues) through `knowledge.research_context.evidence_block`. With `HORIZON_RETRIEVAL` **off (default)** it
returns exactly `ev.catalogue(items)` — a test asserts the prompt is byte-identical, so recorded LLM cache
keys and `horizon replay` are unaffected. With it **on**, the prompt gets the catalogue lines of the top-15
items for a query built from the RFP context/pillar (restricted to the pillar's topic items where the
agent already did so, and re-ordered by the RFP's region preference), best first — long-context accuracy
drops for material in the middle of the prompt ([Liu et al., 2023](https://arxiv.org/abs/2307.03172)) —
plus up to six verbatim source excerpts centred on each item's quote. Excerpts are slices of the cached
source, so quotes taken from them still pass G1 (tested). Any retrieval error falls back to the full
catalogue. Li et al. found long context beats RAG when budget allows but RAG is far cheaper
([EMNLP 2024](https://arxiv.org/abs/2407.16833)); at 75 items the whole pack still fits, so the flag stays
off until the pack or the client corpus outgrows the context window.

## 7. Evaluation

`data/knowledge/retrieval_eval.yaml`: 24 analyst questions **paraphrased** (not copied from claims), each
with the evidence item(s) whose source answers it; 22 English, 2 Arabic over the English corpus. Metrics
(`evaluation.py`): recall@k (a top-k chunk comes from a source an expected item cites), MRR, quote-hit@5
(a top-k chunk contains the expected item's verbatim quote), item-recall@5 (what the Research agent gets).

Results on the full 75-item pack (57 unique sources, 2,495 chunks), `multilingual-e5-small`, 6 Dec 2026
(`uv run horizon kb eval [--mode ...] [--rerank]`). English (22 questions):

| Configuration | recall@1 | recall@3 | recall@5 | recall@10 | MRR | quote-hit@5 | item-recall@5 |
|---|---|---|---|---|---|---|---|
| **Hybrid (BM25 + dense, RRF) + contextual headers — default** | **0.864** | **0.955** | **0.955** | 0.955 | **0.902** | **0.727** | 0.909 |
| BM25 only + headers | 0.727 | 0.818 | 0.864 | 0.909 | 0.792 | 0.591 | – |
| Dense only + headers | 0.864 | 0.864 | 1.000 | 1.000 | 0.895 | 0.636 | – |
| Hybrid + cross-encoder rerank (ms-marco-MiniLM-L-6) | 0.818 | 0.909 | 0.955 | 0.955 | 0.867 | 0.682 | – |
| Hybrid, **no** contextual headers (ablation) | 0.818 | 0.864 | 0.955 | 0.955 | 0.861 | 0.591 | 0.909 |
| BM25 only, no headers | 0.682 | 0.818 | 0.909 | 0.909 | 0.763 | 0.591 | – |
| Dense only, no headers | 0.727 | 0.818 | 0.955 | 1.000 | 0.813 | 0.591 | – |
| Offline hash embedder + headers (test floor) | 0.818 | 0.955 | 0.955 | 0.955 | 0.871 | 0.727 | 0.955 |

Arabic questions over the English corpus (2 only — indicative): hybrid recall@5 1.0, MRR 0.625; BM25
alone 0.0 (no shared tokens); without headers recall@5 falls to 0.5.

Reading: hybrid gives the best top-of-list ranking (recall@1/@3, MRR) and the best quote-hit — what
matters when an agent reads only the first few chunks. Deterministic contextual headers help every
leg (hybrid MRR 0.861 → 0.902, quote-hit 0.591 → 0.727, dense recall@1 0.727 → 0.864), in the direction
Anthropic reports. The English MiniLM reranker does **not** help on this corpus, so it stays off.
Remaining miss: Q20 ("how fast are US grocery store sales growing in 2026") — the Census source is a
numeric table that neither leg ranks above narrative GCC market-growth sources; Q03/Q13 land at rank 2–3.
With 22 questions one query is 4.5 points: treat differences under ~10 points as noise.

Guards: `test_offline_retrieval_quality_floor` (hash embedder, always runs: English recall@5 ≥ 0.85,
MRR ≥ 0.7) and `test_model_retrieval_quality` (runs when the e5 index exists in `.cache/kb`). Add a case
whenever retrieval misses something in practice.

## 8. Method & case library

`data/knowledge/methods.yaml` — 11 methods, 84 rules (55 verified, 29 unverified). Each rule is phrased as a pass/fail check with
`check: code | llm | human`, `applies_to` (deck, storyline, slide, chart, issue_tree, hypothesis, strategy,
kpi, business_case, diagnostic, proposal), and `verified`: **true** only when confirmed against a source
fetched during the project research (the persona research notes' *web-verified* items, the evidence pack,
or FPP3 §5.8 fetched for the forecasting rules); **false** for paraphrases of the books not re-checked
here — soften those before quoting them to a client. Grocery fundamentals cite evidence ids (e.g. FC-01
"accuracy without aggregation level is undefined" rests on DB-36; SUP-01 on DB-77; OSA-02 on DB-75).
Critics are named after methods, not people. `cases.yaml` — 12 retailer cases (situation, intervention,
result, metrics, levers, evidence ids, source, reliability, caveats) built **only** from verified evidence
items; a test checks every id exists and each case's grade lies within its items' grades.

## 9. Open issues

* First full index with e5-small takes minutes on CPU; production should index in a worker (the runtime
  branch's queue) and share the Postgres index across replicas.
* Postgres keyword leg uses `ts_rank_cd` with the English configuration; Arabic text gets no stemming.
  A `simple`-config second tsvector (or pg_search/ParadeDB BM25) would help Arabic client corpora.
* The reranker (English MiniLM) is off by default; measure on client data before enabling. A multilingual
  reranker (`jina-reranker-v2-base-multilingual`) is CC-BY-NC — not usable commercially.
* GraphRAG-style community summaries are not built; add them only if "global" questions over a large
  client corpus appear.
