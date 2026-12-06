# Deck renderers

One slide spec drives two outputs, so their content cannot drift apart:

| Output | What it is | Use it for |
|---|---|---|
| `deck.pptx` | 16:9 PowerPoint. Native, editable charts (right-click → Edit Data). Diagrams drawn as shapes. Click-by-click entrance builds. | The editable deliverable. Presenting in PowerPoint. |
| `deck.html` | One self-contained file: no CDN, fonts, images or network calls. Animated builds, animated SVG charts and an animated supply-chain flow. | Presenting from a browser, sending by e-mail, printing to PDF. |
| `deck_qa.json` | Code checks of both outputs. Optional PNGs and browser checks. | QA agent / reviewer. |

```
slides.json + facts + business case + KPI assessments (+ compliance.json, seasonality facts)
        │  render/spec.py  (layout + visual selection + build order, all code, no LLM)
        ▼
     DeckSpec ──► render/pptx_renderer.py  → deck.pptx   (python-pptx charts, pptx_anim.py builds)
              └─► render/html_renderer.py  → deck.html   (inline SVG + ~250 lines of JS)
                         render/qa.py      → deck_qa.json (+ browser.py: Chromium PNGs and layout checks)
```

## Viewing the outputs

The finalize step writes `runs/<id>/deck.pptx`, `deck.html` and `deck_qa.json`.

Ways to open them:
- **Locally:** open `runs/<id>/deck.html` in any browser.
- **Through the API:** `GET /api/runs/<id>/files/deck.html` and `GET /api/runs/<id>/files/deck_qa.json`.

`deck.html` is gated the same way as `deck.pptx`. If the run needs approval, neither file is served until a human approves it.

To re-render any finished run from its folder (offline, no model calls):

```bash
uv run python -m horizon_rfp_agents.render runs/20261206-172114-base               # pptx + html + QA
uv run python -m horizon_rfp_agents.render runs/<id> --screenshots                  # + PNG per slide, browser checks
uv run python -m horizon_rfp_agents.render runs/<id> --out /tmp/deck --no-builds     # static PPTX elsewhere
```

### Controls in `deck.html`

| Key / action | Effect |
|---|---|
| → / Space / click (right part of the slide) | Next build step, then the next slide |
| ← / Backspace / click (left quarter) | Back one step |
| ↑ / ↓ | Previous / next slide |
| B | Reveal all builds on the current slide |
| N | Speaker-notes panel, with the next slide's title |
| F | Full screen |
| Home / End, 1–9 | Jump |
| `?` | Key help |

Other behaviour:
- **Deep links:** `#/5` opens slide 5. `#/5/2` opens slide 5 at build 2. `#/5/all` opens slide 5 fully built.
- **Touch:** swipe left or right.
- **Narrow screens** (under 640 px) and `?static`: switch to a scrolling reader with every build shown.
- **Print** (Ctrl+P) gives one slide per page with everything visible and no motion. That is the PDF route when LibreOffice is not installed.
- **`prefers-reduced-motion`:** builds still go step by step, but nothing moves. The moving stock dots and pulses are switched off.
- **Accessibility:**
  - Each slide is labelled ("Slide n of N: title").
  - A polite live region announces the slide.
  - Hidden slides are `inert`.
  - Charts carry `role="img"` with a label.

## Slide anatomy

Every content slide has:
- a **section tracker** at the top left, showing the story arc: Today → The problem → Our proposal → The money → The plan → Appendix;
- the **action title**, auto-sized from 24 to 18 pt so it fits two lines;
- an optional **sticker** ("MODELLED IN CODE" on business-case exhibits);
- **two columns**;
- the navy **"So what" band**;
- the **source and assumption footer**. If the footer is full, extra assumption flags move to the speaker notes, and a "+n more in notes" pointer is left in their place.

Colour is grey-first with one highlight (Knaflic). Data is grey. Only the element that carries the slide's message is drawn in the accent colour (`#B5462A`). Navy is reserved for structure.

**Builds** follow the argument (at most 5 per slide, one per claim):
1. visual or band;
2. left column;
3. right column;
4. so-what.

The final state of every slide is a complete static slide, so the leave-behind reads without animation.

## Visual selection (layout / chart hints → exhibit)

| `layout` / `chart` hint (slides.json) | Exhibit | Zelazny comparison |
|---|---|---|
| `title` | Navy title slide. The client's KPI ask is listed on the right. | — |
| `kpi_realism_table` (also `kpi_range_chart`) | **Bullet/range chart.** One bar per KPI: the evidence-backed year-3 range, as a share of the move the target needs. The grey remainder runs to 100% (the target). Unrealistic targets are in the accent colour. Labels are placed where they fit. | Item (bar) |
| `benchmark_table` | Table with the gaps the title names highlighted | Item |
| `benefit_waterfall`, `revenue_bridge` | **Native waterfall.** A stacked column with an invisible base, with the total in the accent colour. Negative steps are labelled with a minus sign. | Component |
| `investment_profile` | Stacked columns by **funding gate** per year: G0 committed vs released after the pilot. Year-1 G0 ("the ask") is in the accent colour. Below it, a **cap bar** shows spend against the cap. | Component + time series |
| `scenario_table` (also `scenario_chart`) | Clustered columns for low / base / high, plus a compact table | Item |
| `tornado` | Clustered horizontal bars | Item |
| `roadmap_table` (also `gantt`) | **Gantt** drawn in shapes. It shows phases, first-benefit milestones and stage gates (G1 in the accent colour). Seasonality windows are shaded behind it when present. | Time series |
| `traceability_table` | Wide requirement → slide → evidence table. A requirement that maps to no slide is highlighted. | — |
| `two_column` whose title is about root causes (stockouts / waste / where the loss is) | **Process-flow band:** Suppliers → Distribution centres → Store ordering → Shelf. Pain points are annotated with Horizon's own KPI values: lead time (OTD), stock (inventory, days), forecast error, waste, stockouts (OSA, lost sales). The stages the title names are the hotspots. | Flow |
| other `two_column` | **Fact tiles band:** up to 4 business-case / RFP / realism facts the slide quotes, using the facts-table descriptions as labels. The first number the takeaway relies on is in the accent colour. HTML numbers count up. | — |
| `compliance_summary` (added automatically) | Tiles plus a controls table, from `compliance.json` | — |
| `seasonality_timeline` (added automatically) | Programme phases with peak trading windows shaded across them | Time series |

A band is only drawn if both text columns still fit at 10 pt or larger. Otherwise it is dropped and a warning is recorded. The renderer never shortens or rewrites QA-reviewed text. Charts only use numbers from the business case, the RFP or the realism engine, formatted with the same helpers as the facts table.

## PowerPoint builds

python-pptx has no animation API, so `render/pptx_anim.py` writes `<p:timing>` itself. The structure mirrors what PowerPoint 2016+ saves for *On Click → Fade* (presetID 10). *Appear* (presetID 1) is also supported.

Each build step is one click. Each element is a group shape, so a column, chart or diagram enters as one unit.

`validate_timing()` enforces the rules known to trigger PowerPoint's "repair" prompt:
- unique `cTn` ids;
- exactly one `tmRoot` and one `mainSeq`;
- every `spTgt` points to a shape on the slide;
- `"visible"`, not `"vis"`;
- `p:timing` before `p:extLst`;
- `bldP` only for text-bearing `p:sp`, never for groups or graphic frames.

QA runs these checks on every slide, and the tests parse the saved XML.

Builds are on by default. To turn them off, set `HORIZON_DECK_BUILDS=0` or pass `--no-builds`.

> Not yet opened in desktop PowerPoint from this environment (no Office or LibreOffice here). If a repair prompt ever appears, switch builds off: the slides are identical without them.

## Why a hand-rolled HTML engine (not reveal.js / Slidev)

- **One build order.** The deck already has a fixed 16:9 geometry and a build order computed in Python, shared with the PPTX. reveal.js (MIT) would add about 100 KB of JS/CSS and its own fragment model to keep in sync. Slidev needs a Node build.
- **Self-contained is a hard requirement.** Board rooms are offline and decks go out as e-mail attachments. The engine is about 250 lines of JS: stage scaling with `min(W/1600, H/900)`, step/slide state, keys, touch, hash deep links, notes and font fallback.
- **Same numbers as the PPTX.** Charts are inline SVG generated by Python, so the labels match the PowerPoint charts exactly. A test checks this.

Techniques were re-implemented, not copied, from MIT-licensed projects:
- **frontend-slides:** stage scaling, ease-out-expo reveals, `@page` print sizing.
- **mckinsey-style-visualization-skill:** staggered `--delay` reveals, `transform-box: fill-box` bar growth, the reduced-motion short-circuit.

The gate-check idea (code computes pass/fail, so the agent cannot declare its own work done) comes from likaku/Mck-ppt-design-skill (Apache-2.0). The overflow heuristic was re-derived for this code, not copied.

## Visual QA (`render/qa.py`, written to `deck_qa.json`)

| Check | How | Severity |
|---|---|---|
| bounds | Every leaf shape (groups flattened) inside 13.333 × 7.5 in | error |
| overflow | Greedy word wrap with per-character width classes (Calibri-like, slightly wide). Compared with the box height after margins. Table rows are estimated the same way, because rows grow in PowerPoint. | error if more than 30% over, warning if more than 12% |
| overlap | Text shapes overlapping by more than 0.05 sq in | warning |
| font | Any run below 8 pt, including tables and charts | error |
| contrast | WCAG 2.x ratio of each run against the topmost fill covering at least half of the text box. The threshold is 4.5:1, or 3:1 for large text. | error |
| density | More than 90 shapes, more than 320 words (tables and footers excluded) or more than 5 builds per slide | warning |
| native | Any picture on a slide (charts must be native) | warning |
| timing | `validate_timing` problems | error |
| parity / offline | Every slide id is in `deck.html`, and the HTML makes no external URL / `@import` / `src` references | error |
| html-overflow / bounds / font | With `--screenshots` or `HORIZON_DECK_SCREENSHOTS=1`, headless Chromium measures the real HTML layout (`scrollHeight > clientHeight`) | warning |

`passed` is true when there are no errors. QA never fails the run's finalize step.

**Screenshots** use Playwright (dev dependency). It uses a system Chrome or Chromium when Playwright's own browser is not installed; set `HORIZON_CHROME` to choose one.

**Vision review hook.** `qa.VisionReviewer` is a protocol: `review(slide_id, png_bytes, context) -> list[VisionFinding]`. The context carries the title, takeaway, visual type and a rubric based on Zelazny and Knaflic: one message, grey-first, nothing clipped, direct labels, source line.
- `qa.vision_review(spec, pngs, reviewer)` runs the reviewer over every slide.
- `run_qa(..., reviewer=...)` adds the findings to the report.
- `FakeVisionReviewer` is the deterministic offline stand-in used in tests.

## Optional inputs (schemas accepted)

Both inputs are optional. When they are absent, the deck renders exactly as before.

### Appendix slides and the slide cap

Appendix slides are only added while the deck stays within `rfp.deck.max_slides` (15).
- Compliance takes priority over the seasonality slide.
- A skipped appendix is recorded as a QA warning.
- Seasonality windows are still shaded on the roadmap Gantt even when the seasonality slide is skipped.

### When the deck is rendered

The pipeline renders the deck in `write_outputs`. It renders it again once `compliance.json` exists (`service.execute`) and after a human review decision (`compliance.approval.decide`), so the appendix always shows the recorded review status.

### Compliance: `runs/<id>/compliance.json`

**Preferred: `horizon.compliance/v1`** from the model gateway. Only the stable `slide` block is read:

```json
{"schema": "horizon.compliance/v1",
 "slide": {"title": "How AI was used to prepare this proposal", "residency": "gcc_preferred",
           "processing_regions": ["me-central-1 (UAE)"], "all_processing_in_gcc": true,
           "models": ["deepseek-flash via DeepSeek (cn)"], "highest_data_class": "confidential",
           "personal_data_sent_to_models": false, "redactions_total": 7, "policy_refusals": 0,
           "human_review": "approved", "reviewer": "J. Partner", "audit_head": "9f2c4e1a7b3d5f60",
           "bullets": ["...up to 5 client-facing sentences..."]}}
```

How the block is rendered:
- **Title and right column:** the slide title is `slide.title`. The right column shows `slide.bullets` as-is.
- **Tiles:**
  - number of models;
  - all processing in GCC (accent if "No");
  - items masked;
  - human review status (accent unless approved / not required).
- **Table:** residency, regions, each model, data class / personal data, redaction, policy refusals, human review and audit head.
- **Takeaway:** computed from the fields. It never claims an approval that is not recorded.
- **Footer:** cites the schema and the audit head.

**Also accepted (lenient):** any object with these fields:
- `models`: list of `{role, provider, model, region}`, strings, or a `{role: model}` map;
- `regions`: list or map;
- `data_classes`: list of `{name, classification, handling}` or strings;
- `redactions`: integer, `{count, types}` or `[{type, count}]`;
- `human_review`: list of `{stage, reviewer, status}`;
- `frameworks`, `notes`.

Unknown keys are ignored. Unreadable input means no appendix.

### Seasonality (Ramadan / Eid)

The first source found wins:

1. **`seasonality.json`** in the run folder (or `state["seasonality"]`):
   `{"programme_start": "2027-01-01", "windows": [{"name", "start", "end", "kind": "peak"|"prep", "note"}]}`.
   A bare list of windows is also accepted.
2. **The facts registry from `seasonality.py`.** It is registered when `rfp.region` is set. Keys read:
   - `season.ramadan_<y>.start` (ISO date);
   - `season.ramadan_<y>.prep_start`;
   - `season.eid_fitr_<y>` (ISO start; end parsed from the display "D Mon YYYY to D Mon YYYY");
   - `season.eid_adha_<y>`.

   Ramadan ends the day before Eid al-Fitr. Preparation windows are shaded light grey and left unlabelled. The Umm al-Qura caveat from the fact description goes into the caption.
3. **Generic `season.*` facts** whose value is a window object.

**Programme start:** `programme_start` if given. Otherwise the month after the run, taken from `manifest.created_utc` when re-rendering, or from today in the pipeline.

**Labels on the timeline:**
- Adjacent windows share one label (for example "Ramadan 2027 / Eid al-Fitr").
- Labels are placed in up to two lanes so they never collide.
- A label that cannot be placed is dropped from the chart, but its window remains in the right-column bullets.

## Screenshots (sample run `20261206-172114-base`)

Title slide: the decision and the client's KPI ask.
![Title](img/deck-01-title.png)

Root causes, with the supply-chain flow. Store ordering and the shelf are the hotspots. In HTML, stock dots move along the chain, waste drops out and hotspots pulse.
![Process flow](img/deck-04-process-flow.png)

The same slide before its first click (build step 0):
![Build step 0](img/deck-04-build-step0.png)

Target realism as a range/bullet chart. The bar shows how much of the target's move the evidence supports.
![KPI range](img/deck-05-kpi-range.png)

Benefit waterfall (native chart):
![Waterfall](img/deck-09-waterfall.png)

Investment by funding gate, and against the cap. The ask is highlighted.
![Investment](img/deck-10-investment-vs-cap.png)

Roadmap as a Gantt, with stage gates and first-benefit milestones:
![Roadmap](img/deck-11-roadmap-gantt.png)

Compliance appendix from a `horizon.compliance/v1` slide block (fixture `tests/fixtures/deck/compliance_v1.json`). An open human review and non-GCC processing are highlighted, never hidden.
![Compliance](img/deck-compliance-appendix.png)

Seasonality: Ramadan, Eid al-Fitr and Eid al-Adha from the GCC facts registry, across the programme phases.
![Seasonality](img/deck-seasonality.png)

## Tests

`tests/test_deck.py` covers:
- spec mapping and text fidelity;
- native charts with embedded workbooks;
- build XML parsed from the package;
- reading order;
- builds switched off;
- HTML self-containment and every slide present;
- identical chart numbers in HTML and PPTX;
- compliance v1 and generic inputs;
- the seasonality facts registry;
- the appendix slide cap;
- QA detection of overflow, overlap, small fonts, bounds and contrast;
- the vision hook (fake reviewer);
- the API artefact and gating;
- Chromium screenshots and layout, skipped if no browser is available.
