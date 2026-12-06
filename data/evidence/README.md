# Evidence pack (grounded corpus for the RFP agents)

`evidence.yaml` holds 50 evidence items. Each item has a short verbatim `quote` that contains the number, and a cached source text at `sources/<ID>.txt`. Agents may cite only these items. Gate G1 accepts a quote only if it matches its cached source.

Check the pack from the project root: `uv run python data/evidence/verify_quotes.py`. It exits 0 only if every item passes. Current status: **50/50 pass**.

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
