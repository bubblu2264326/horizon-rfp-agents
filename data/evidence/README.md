# Evidence pack (grounded corpus for the RFP agents)

`evidence.yaml` holds 75 evidence items: 50 global/US (`DB-xx`) and 25 GCC (`GCC-xx`, added 6 Dec 2026, see the GCC section below). Each item has a short verbatim `quote` that contains the number, and a cached source text at `sources/<ID>.txt`. Agents may cite only these items. Gate G1 accepts a quote only if it matches its cached source.

Check the pack from the project root: `uv run python data/evidence/verify_quotes.py`. It exits 0 only if every item passes. Current status: **75/75 pass**. `verify_quotes.py` also allows the topics `seasonality`, `cold_chain` and `labour` for the GCC items.

## How it was built (6 Dec 2026)
1. **Selecting items.** Items were chosen from the register in `research/03-domain-benchmarks.md`, with the audit in `research/12-evidence-verification.md` taking precedence:
   - Rows that 12 marks WRONG or UNVERIFIABLE are excluded.
   - Where 12 says VERIFIED-WITH-CORRECTION, its corrected values and wording are used.
   - DB-71 to DB-80 from 12 are used where they are useful.
   - Three new sub-items were added: DB-78b, DB-81 (03's QW3 case-pack finding) and DB-67b.
2. **Fetching.** Each source was downloaded with `curl -L` and User-Agent `Mozilla/5.0 (research bot)` into a scratch download directory.
   - **Fallbacks:** grocerydive.com returned 403 and mckinsey.com timed out. For those pages (DB-01, DB-40, DB-60, DB-77) the text comes from **web.archive.org** snapshots.
   - **ECR 2026 (DB-23, 23b, 24, 25, 75):** curl got HTTP 403 and there is no archive copy, so the text was read from the live page in the in-app browser.
     - Only an **excerpt** is cached: whole paragraphs that contain every cited figure.
     - Each quote was re-checked against the live page.
   - **Mirrors:** the WRAP Key Facts and UNEP PDFs come from mirror hosts. `notes` records this.
3. **Extraction.**
   - PDFs: `pdftotext -layout`. Where two-column layout broke a sentence apart, plain `pdftotext` (reading order) was used instead. Each item's `notes` names the method.
   - HTML: a stdlib `HTMLParser` script that drops script and style elements.
   - Text is UTF-8 and form feeds are removed.
   - Files are capped at 400k characters. Only UNEP was truncated, and its quote falls inside the kept text.
   - Each source file starts with a short header (URL, retrieval method, extraction). The downloaded content is treated as data and was never executed.
4. **Shared sources.** Items that cite the same document each get their own copy of the text (`sources/<ID>.txt`).

## Quote-matching normalisation (applied to both quote and source)
1. Curly single quotes and primes become `'`.
2. Curly double quotes become `"`.
3. Hyphen and dash variants (U+2010–2015) and the minus sign (U+2212) become `-`.
4. NBSP becomes a space. Soft hyphen, zero-width space and BOM are removed.
5. Every run of whitespace is collapsed to one space.

Matching is **case-sensitive**. Nothing else is normalised: no Unicode folding and no punctuation stripping. Quotes must be 10–40 words long.

## Counts by reliability (A/B/C/D as defined in 03)
- **A:** 16
- **B:** 23
- **C:** 9 (named-vendor results; treat as a ceiling)
- **D:** 2 (VendorBenchmark pricing; RFQ assumption only)

Where 03 gave a split grade (such as A/B), the lower grade is used.

## Items dropped and why
- **Marked WRONG or UNVERIFIABLE in 12:**
  - DB-26 NielsenIQ 92.6% OSA (wrong)
  - the "mid-size $0.7–1.5M" range in DB-67 (wrong)
  - DB-49 Franprix −67%
  - DB-61 "Kroger 93%"
  - DB-13 "Unsold Food Rate −1.1%"
- **Source unreachable or figure not in the reachable source:**
  - DB-56 Tesco markdown −5%: the factsheet doesn't contain it and the OR Society page returned 403.
  - DB-78 FY2025 net profit 2.2%: not in the cached article, so only the gross margin is kept.
  - DB-16 Eurostat: the page is JavaScript-rendered and empty.
  - DB-46 is kept, but its source changed: Tech Brew returned 403, so the item cites Afresh's own Cub page and is labelled vendor-reported.
- **Left out for the 50-item cap or low slide value** (a source exists for most):
  - DB-06, 13 (total-surplus −2.2%), 23 (8% for two decades), 41 (co-authored with Blue Yonder; superseded by DB-40), 48, 50, 62, 72, 73, 80.
  - The 2019 phase of DB-42, OXXO in DB-43, and DB-29.
  - Not re-checked in 12 and grade C/D: DB-04/05/07/17/28/35/37/38/39/47/51/53/54/57/58/59/64/68/69.
  - Some of these figures are kept in other items' `notes`, for example DB-80's 26.4% in DB-31 and the KSI service levels in DB-27.

## Points that differ from 03/12/00-SYNTHESIS
- **ECR Table 1:** shows **N = 53** for the OSA row, although the survey covers 55 retailers.
- **Kroger and Albertsons inventory days:** recomputed from Stock Analysis turnover. Kroger ≈ 22.7–22.9 days; Albertsons ≈ 30.6–31.2 days.
- **VendorBenchmark regional tier** (DB-67b): it also lists a **regional grocery tier (50–150 stores) at $0.6–1.2M ACV** for forecasting plus replenishment. 12 did not cite this tier. It is the closest match to a 150-store chain.
- **FMS/NGA FY2025** (DB-78b): out-of-stocks 6.6%, shrink 3.9%, inventory turns down from 17.8 to 16.1.

## GCC evidence (GCC-01 to GCC-25, added 6 Dec 2026)
The pack had zero GCC sources; the assessor wants a GCC focus. Same method as above (curl with the same User-Agent, `pdftotext` or the stdlib HTML-to-text script, verbatim quote of 10-40 words checked by `verify_quotes.py`), with these differences:
- **Excerpts.** For large documents (Ardent report, ne'ma report, USDA GAIN, Savola page) `sources/GCC-xx.txt` is a window of about +/-2,500 characters around the cited passage, not the whole file. The header of each file says so. Small pages are cached whole (including site navigation text).
- **Mirrors and substitutions** (also stated in each item's `notes`): the USDA GAIN report is read from a mirror (chilealimentos.com) because fas.usda.gov returned 403; the Saudi FLW paper abstract comes from ideas.repec.org because mdpi.com returned 403; the Spinneys results come from the Zawya copy of the press release because the PDF extraction drops "fi" ligatures ("pro it").
- **Derived figures** are labelled "computed" in the claim or notes (BinDawood gross margin 34.1% and net margin 4.3%; Lulu gross margin about 23%). The quote is the published input, not the ratio.
- **Reliability.** A = company filing/results release, government statistics or peer-reviewed paper. B = reputable trade press reporting an official announcement, or a single advisory report. C = press quoting unnamed or single-source commentary. D = vendor marketing with no method.

Counts (25 items). By reliability: A 9, B 10, C 4, D 2. By type: media 7, analyst 5, company_report 5, government 4, vendor 3, academic 1. By geography: GCC-wide 8, Saudi Arabia 10, UAE 4, UAE and Saudi Arabia 1, Kuwait 1, Global (applies to GCC) 1. No source covers Qatar, Oman or Bahrain on their own.

Coverage: market size and structure (01, 02, 14), peer scale, margins and costs (07-13), AI adoption by GCC grocers (04-06), import dependence (03, 15), waste (16-19, 24), Ramadan and Eid seasonality (20-23), summer and expatriate travel dip (25), heat and cold chain (19, 24).

Two conflicts are kept on purpose, with a label: import dependence is 62% (GCC average, Ardent, GCC-03) against 80% (Saudi, USDA, GCC-15); Saudi food retail is about $64.7bn in 2024 (Ardent, GCC-02) against about $57bn in 2025 (USDA, GCC-14), which use different definitions.

### GCC leads dropped and why
- **Lulu Integrated Annual Report 2025 and IPO prospectus:** luluretail.com returned 403 to curl; the ADX results announcement (GCC-09, GCC-10) is used instead. The private-label figure and store count are in that announcement but not cited as separate items.
- **Spinneys, Lulu, MAF, Othaim annual reports/IPO prospectuses (full text):** the 54 MB Spinneys integrated report and other large PDFs were not mined; the results press releases carry the headline margins.
- **Ardent Table 6 (peer revenue and store counts):** the table is scrambled by PDF extraction, so no quote of the whole row is possible. Peer revenue is covered by GCC-07 (BinDawood), GCC-09 (Lulu), GCC-11 (Spinneys), GCC-12 (Panda H1) and GCC-13 (Othaim 22% share). Sultan Center, MAF/Carrefour and MAIR had no retrievable 2025 figures.
- **UNEP Food Waste Index 2024 country data (Saudi, UAE household kg per capita):** the full-report PDF URL returned an HTML shell and the annex table was not retrieved; only the press-release statements (heat and cold chain) are used.
- **UAE Ne'ma "AED 6bn" via The National/COP28 pages:** not needed, the primary ne'ma report is cached (GCC-18).
- **Saudi FLW 27.9% from a Water 2026 paper:** doi.org/mdpi 403; replaced by the Argaam report of the GFSA announcement (GCC-17). Per-capita 155 kg (Saudi Gazette, fetched OK) is in the GCC-17 notes only.
- **USDA FAS UAE Retail Foods Annual (TC2025/2026):** fas.usda.gov 403 and no working mirror; no UAE government retail source.
- **GASTAT and MEWA primary statistics:** not located in fetchable form.
- **Panda gross profit full year, Savola Annual Report 2025:** the annual report URL returned 404; only the H1 2026 release (GCC-12) is cited. GDN's Savola FY2025 report (retail revenue SAR 11.3bn, +6.6%) was fetched but not added to stay within the 25-item cap.
- **Ipsos Ramadan Handbook 2025 (MENA):** fetched, but the text extraction scrambles the charts and no clean sentence gives a grocery uplift. The "62% spend more" lead was not found in the text.
- **Euromonitor/Grand View "about 15% food and non-food uplift" and "76% of Saudis delay purchases":** not fetched; secondary, unclear year.
- **Actowiz Ramadan playbook (vendor):** fetched; it states Ramadan 2027 runs about 18 Feb to 19 Mar, which conflicts with the computed date (8 Feb 2027, see `seasonality.py`) and with Khaleej Times (GCC-22). Not used.
- **salmangul.com (OSA/censored demand, 8% out-of-shelf):** fetched; the 8% and 3.9% figures are not in the text, so they cannot be quoted.
- **Air Cargo Week (MENA Ramadan e-commerce +23%) and DCD (HUMAIN data centres):** fetched and quotable, left out for the 25-item cap and low relevance to the KPIs.
- **Hajj and Saudi National Day uplift, back-to-school magnitude, UAE/Qatar summer expatriate dip, GCC OSA, shrink, forecast-accuracy and supplier OTD benchmarks:** no sourceable figures found. Kuwait's summer dip (GCC-25) is qualitative only. These stay gaps and the GCC benchmark overlay falls back to global ranges for them.
- **Regional situation (2026):** the USDA report (GCC-14, GCC-15) flags a regional military situation raising shipping and insurance costs, and Savola cites higher freight and insurance costs. No quantified source was found; treat as a risk, not a benchmark.

## GCC benchmarks, region support and seasonality (code)
- `data/benchmarks/kpi_ranges_gcc.yaml` overlays `kpi_ranges.yaml` for `region: GCC`. Only K-REV gets GCC numbers (market growth is faster); the others keep the global range, labelled `Global`, with GCC context evidence ids appended. `realism.load_ranges(region=...)` and `assess(rfp)` (which reads `rfp.region`) do the merge; each `KPIAssessment` has `range_geography`.
- `data/rfp/horizon_gcc.yaml` is the GCC variant (same client and KPIs, `region: GCC`). `data/rfp/horizon.yaml` is unchanged and has no region, so existing behaviour holds.
- `EvidencePack.by_topics(..., region=)`, `.search(..., region=)` and `.prefer_region()` rank in-region evidence first, then global, then other regions (reliability breaks ties). Region unset keeps the old order. The research agent's workstream call passes `rfp.region`.
- `src/horizon_rfp_agents/seasonality.py` computes Ramadan, Eid al-Fitr and Eid al-Adha windows (Umm al-Qura via `hijridate`) and adds `season.*` facts when `rfp.region` is set.
