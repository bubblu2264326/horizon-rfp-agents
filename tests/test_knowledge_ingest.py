"""Knowledge layer: cleaning, chunking, loaders, ingestion (dedupe, incremental), hybrid search, filters."""

from __future__ import annotations

import itertools
import shutil

import numpy as np
import pytest
import yaml

from horizon_rfp_agents.knowledge.chunking import (
    MAX_CHARS,
    Block,
    chunk_text,
    clean_text,
    contextual_header,
    find_normalized,
    join_blocks,
)
from horizon_rfp_agents.knowledge.embeddings import HashEmbedder
from horizon_rfp_agents.knowledge.ingest import Ingestor
from horizon_rfp_agents.knowledge.loaders import UnsupportedFile, load_file, split_source_header
from horizon_rfp_agents.knowledge.models import DocMeta, Filters
from horizon_rfp_agents.knowledge.retrieval import rrf
from horizon_rfp_agents.knowledge.stores.sqlite import SQLiteStore
from kb_helpers import EVIDENCE_YAML, make_kb


@pytest.fixture(scope="module")
def kb(tmp_path_factory):
    return make_kb(tmp_path_factory.mktemp("kb"))


# ------------------------------------------------------------------------------------- chunking


def test_clean_text_normalises_typography_but_keeps_paragraphs():
    t = clean_text("“Quoted”  text — with nbsp\r\n\n\n\nNext   para­")
    assert t == '"Quoted" text - with nbsp\n\nNext para'


def test_find_normalized_maps_back_to_original_offsets():
    hay = "Intro.\nShoppers   buy the item\nat ‘another’ store 31%."
    s, e = find_normalized(hay, "buy the item at 'another' store")
    assert hay[s:e] == "buy the item\nat ‘another’ store"
    assert find_normalized(hay, "not there") is None
    assert find_normalized(hay, "BUY THE ITEM") is None  # case-sensitive, like gate G1


def _doc(n_paras: int = 30) -> str:
    paras = [f"Paragraph {i}. " + " ".join(f"word{i}_{j}" for j in range(25)) + "." for i in range(n_paras)]
    paras.insert(10, "# Section Two")
    return "\n\n".join(paras)


def test_chunks_are_verbatim_slices_that_cover_the_document():
    text = _doc()
    chunks = chunk_text("d" * 32, text)
    assert len(chunks) > 3
    covered = np.zeros(len(text), bool)
    for c in chunks:
        assert text[c.start : c.end] == c.text
        assert len(c.text) <= MAX_CHARS + 200
        covered[c.start : c.end] = True
    assert all(covered[i] or text[i].isspace() for i in range(len(text)))
    # consecutive chunks overlap (a boundary statement is retrievable from both sides)
    assert any(b.start < a.end for a, b in itertools.pairwise(chunks))


def test_heading_starts_a_chunk_and_labels_its_section():
    chunks = chunk_text("d" * 32, _doc())
    starts = [c for c in chunks if c.text.startswith("# Section Two")]
    assert starts, "a heading should open a new chunk"
    assert all(c.section == "Section Two" for c in chunks if c.start >= starts[0].start)


def test_overlong_paragraph_is_split_by_sentence():
    para = " ".join(f"Sentence number {i} says something about availability." for i in range(80))
    chunks = chunk_text("x" * 32, para)
    assert len(chunks) > 2 and all(len(c.text) <= MAX_CHARS for c in chunks)
    assert all(c.text.endswith(".") for c in chunks[:-1])


def test_protected_span_is_never_split():
    para = " ".join(f"Sentence {i} is here." for i in range(200))
    quote = "Sentence 47 is here. Sentence 48 is here. Sentence 49 is here."
    s = para.index(quote)
    chunks = chunk_text("x" * 32, para, protect=[(s, s + len(quote))])
    assert any(quote in c.text for c in chunks)


def test_block_labels_become_sections():
    text, marks = join_blocks([Block("First page text. " * 80, "p. 1"), Block("Second page text. " * 80, "p. 2")])
    chunks = chunk_text("p" * 32, text, marks)
    assert chunks[0].section == "p. 1" and chunks[-1].section.startswith("p. 2")


def test_contextual_header_carries_provenance():
    h = contextual_header(
        DocMeta(
            title="T",
            publisher="P",
            year=2024,
            geography="UK",
            source_type="academic",
            reliability="A",
            topics=["osa"],
            evidence_ids=["DB-1"],
        ),
        "Results",
    )
    for part in (
        "Document: T",
        "Publisher: P",
        "Year: 2024",
        "Geography: UK",
        "reliability A",
        "DB-1",
        "Section: Results",
    ):
        assert part in h


# ------------------------------------------------------------------------------------- loaders


def test_source_header_is_split_off():
    head, body = split_source_header("SOURCE-URL: https://x\nRETRIEVED: today\n" + "=" * 40 + "\nBody text")
    assert head["SOURCE-URL"] == "https://x" and body.strip() == "Body text"


def test_loaders_docx_csv_xlsx_md_html_pdf(tmp_path):
    import docx
    from openpyxl import Workbook

    d = docx.Document()
    d.add_heading("Waste programme", level=1)
    d.add_paragraph("Fresh waste fell in pilot stores.")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text, t.cell(1, 0).text, t.cell(1, 1).text = "store", "waste", "S1", "12"
    d.save(tmp_path / "a.docx")
    text = load_file(tmp_path / "a.docx")[0].text
    assert "# Waste programme" in text and "Fresh waste fell" in text and "S1 | 12" in text

    (tmp_path / "b.csv").write_text("store,waste\nS1,12\nS2,9\n")
    csv_text = load_file(tmp_path / "b.csv")[0].text
    assert "2 rows" in csv_text and "store: S1; waste: 12" in csv_text

    wb = Workbook()
    wb.active.title = "Sales"
    wb.active.append(["sku", "units"])
    wb.active.append(["A", 3])
    wb.save(tmp_path / "c.xlsx")
    blk = load_file(tmp_path / "c.xlsx")[0]
    assert blk.label == "sheet Sales" and "sku: A; units: 3" in blk.text

    (tmp_path / "d.html").write_text("<html><head><script>x()</script></head><body><h1>Title</h1><p>Body</p></body>")
    html = load_file(tmp_path / "d.html")[0].text
    assert "# Title" in html and "Body" in html and "x()" not in html

    (tmp_path / "e.pdf").write_bytes(_tiny_pdf("Shelf gaps fell by a third"))
    pdf = load_file(tmp_path / "e.pdf")
    assert pdf[0].label == "p. 1" and "Shelf gaps fell" in pdf[0].text

    (tmp_path / "f.exe").write_bytes(b"MZ")
    with pytest.raises(UnsupportedFile):
        load_file(tmp_path / "f.exe")


def _tiny_pdf(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % off for off in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return out


# ------------------------------------------------------------------------------------- ingestion


def test_evidence_pack_is_deduplicated_by_content_hash(kb):
    raw = yaml.safe_load(EVIDENCE_YAML.read_text())
    docs = kb.store.documents("evidence")
    assert len(docs) < len(raw)  # shared sources stored once
    keys = sorted(k for d in docs.values() for k in d["source_keys"])
    assert keys == sorted(f"evidence:{e['id']}" for e in raw)
    gma = next(kb.store.get_document(d) for d in docs if "evidence:DB-20" in docs[d]["source_keys"])
    assert {"DB-19", "DB-20", "DB-22"} <= set(gma.meta.evidence_ids)


def test_every_evidence_quote_is_inside_one_chunk(kb):
    """Chunk boundaries never split an evidence quote, so excerpts handed to agents stay G1-quotable."""
    raw = yaml.safe_load(EVIDENCE_YAML.read_text())
    for e in raw:
        hits = kb.search(e["quote"], k=50, mode="bm25", evidence_ids=[e["id"]])
        assert any(find_normalized(h.text, e["quote"]) for h in hits), e["id"]


def test_reingest_is_incremental_and_prunes(tmp_path):
    ev_dir = tmp_path / "evidence"
    shutil.copytree(EVIDENCE_YAML.parent, ev_dir)
    yml = ev_dir / "evidence.yaml"
    kb = make_kb(tmp_path / "kb", evidence_yaml=yml)
    n_docs = len(kb.store.documents("evidence"))

    again = kb.ingest(evidence=True)[0]
    assert again.chunks_embedded == 0 and not again.added and not again.updated
    assert len(again.unchanged) == n_docs

    # a new evidence item with a new source (as the GCC-evidence branch will add) is picked up generically
    raw = yaml.safe_load(yml.read_text())
    (ev_dir / "sources" / "NEW-01.txt").write_text(
        "SOURCE-URL: https://example.org\n" + "=" * 30 + "\nKSA grocery waste fell 7% in Riyadh pilot stores."
    )
    raw.append(
        {
            "id": "NEW-01",
            "claim": "KSA waste fell",
            "quote": "KSA grocery waste fell 7% in Riyadh pilot stores.",
            "source_file": "sources/NEW-01.txt",
            "reliability": "B",
            "geography": "Saudi Arabia",
            "year": 2026,
            "topics": ["waste"],
            "some_new_field": "ignored",
        }
    )
    # metadata change on an existing item forces a re-embed of that document only
    raw[0]["reliability"] = "A"
    yml.write_text(yaml.safe_dump(raw, sort_keys=False, allow_unicode=True))
    rep = kb.ingest(evidence=True)[0]
    assert len(rep.added) == 1 and len(rep.updated) == 1
    assert len(rep.unchanged) == n_docs - 1
    hit = kb.search("Riyadh waste pilot", k=1, geography="saudi")[0]
    assert hit.evidence_ids == ["NEW-01"] and hit.meta.url == "https://example.org"

    # removing the item prunes its document
    yml.write_text(yaml.safe_dump(raw[:-1], sort_keys=False, allow_unicode=True))
    rep = kb.ingest(evidence=True)[0]
    assert len(rep.removed) == 1
    assert all("NEW-01" not in h.evidence_ids for h in kb.search("Riyadh waste pilot", k=20))


def test_missing_source_file_is_indexed_from_claim_and_reported(tmp_path):
    yml = tmp_path / "evidence.yaml"
    yml.write_text(
        yaml.safe_dump(
            [
                {
                    "id": "X-1",
                    "claim": "Dates in Dubai sell fast",
                    "quote": "Dates sell fast",
                    "source_file": "sources/none.txt",
                    "reliability": "C",
                }
            ]
        )
    )
    kb = make_kb(tmp_path / "kb", evidence_yaml=yml)
    rep = kb.ingest(evidence=True)[0]
    assert kb.search("Dubai dates", k=1)[0].evidence_ids == ["X-1"]
    assert rep.unchanged  # second pass is a no-op even for inline docs


def test_client_files_with_sidecar_metadata(tmp_path):
    kb = make_kb(tmp_path / "kb", ingest=False)
    up = tmp_path / "uploads"
    up.mkdir()
    (up / "brief.md").write_text("# Client brief\n\nHorizon wants fewer stockouts in Jeddah dark stores.")
    (up / "brief.md.meta.yaml").write_text("title: Horizon brief\ngeography: KSA\nyear: 2026\nreliability: A\n")
    (up / "waste.csv").write_text("store,waste_usd\nJED-1,1200\nRUH-2,800\n")
    (up / "junk.bin").write_bytes(b"\x00")
    rep = kb.ingest(evidence=False, paths=[up])[0]
    assert len(rep.added) == 2 and rep.collection == "client"
    hit = kb.search("Jeddah stockouts", k=1, collection=["client"])[0]
    assert hit.meta.title == "Horizon brief" and hit.meta.reliability == "A" and hit.meta.source_type == "client"
    assert kb.sql("SELECT SUM(waste_usd) AS w FROM waste").rows == [[2000]]  # tabular files also land in SQL


def test_model_change_resets_index(tmp_path):
    st = SQLiteStore(tmp_path / "kb.sqlite")
    Ingestor(st, HashEmbedder(64)).ingest("c", [_spec("a", "alpha text")])
    assert st.stats()["chunks"] == 1
    assert st.ensure_model("hash-32", 32) is True
    assert st.stats()["chunks"] == 0


def _spec(key, text):
    from horizon_rfp_agents.knowledge.ingest import SourceSpec

    return SourceSpec(key, [Block(text)], DocMeta(title=key))


# ------------------------------------------------------------------------------------- retrieval


def test_rrf_fuses_without_score_normalisation():
    fused = rrf({"bm25": ["a", "b", "c"], "dense": ["b", "d"]})
    assert [c for c, _, _ in fused][:2] == ["b", "a"]
    assert fused[0][2] == {"bm25": 2, "dense": 1}
    assert {c: r for c, _, r in fused}["d"] == {"bm25": None, "dense": 2}


@pytest.mark.parametrize("mode", ["hybrid", "bm25", "dense"])
def test_search_modes_return_provenance(kb, mode):
    hits = kb.search("share of out-of-stocks caused by store ordering and forecasting", k=5, mode=mode)
    assert hits and all(h.meta.evidence_ids and h.text and h.end > h.start for h in hits)
    if mode != "dense":
        assert any("DB-20" in h.evidence_ids for h in hits)


def test_quote_spans_point_into_the_document(kb):
    hits = kb.search("OOS causes worldwide averages: store ordering and forecasting, upstream", k=10)
    spans = [(h, s) for h in hits for s in h.quote_spans if s.evidence_id == "DB-20"]
    assert spans
    h, s = spans[0]
    doc = kb.store.get_document(h.doc_id)
    from horizon_rfp_agents.evidence import norm

    quote = next(e["quote"] for e in yaml.safe_load(EVIDENCE_YAML.read_text()) if e["id"] == "DB-20")
    assert norm(doc.text[s.start : s.end]) == norm(quote)


@pytest.mark.parametrize(
    ("kwargs", "check"),
    [
        ({"geography": "UK"}, lambda h: "uk" in h.meta.geography.lower()),
        ({"min_reliability": "A"}, lambda h: h.meta.reliability == "A"),
        ({"reliability": ["C", "D"]}, lambda h: h.meta.reliability in {"C", "D"}),
        ({"source_type": ["vendor"]}, lambda h: h.meta.source_type == "vendor"),
        ({"year_min": 2025}, lambda h: h.meta.year >= 2025),
        ({"year_max": 2010}, lambda h: h.meta.year <= 2010),
        ({"topics": ["supplier"]}, lambda h: "supplier" in h.meta.topics),
        ({"evidence_ids": ["DB-45"]}, lambda h: "DB-45" in h.evidence_ids),
    ],
)
def test_metadata_filters_apply_to_both_legs(kb, kwargs, check):
    f = Filters(**kwargs)
    for mode in ("bm25", "dense"):
        hits = kb.search("waste forecasting availability supplier inventory", k=10, filters=f, mode=mode)
        assert hits, (kwargs, mode)
        assert all(check(h) for h in hits), (kwargs, mode)
        assert all(f.match(kb.store.get_document(h.doc_id)) for h in hits)


def test_evidence_items_prefer_the_item_whose_quote_is_in_the_chunk(kb):
    # DB-55 shares its source with six other items (DB-21 is listed first); the chunk holding DB-55's
    # quote must be attributed to DB-55, not to the first id of the shared document.
    quote = next(e["quote"] for e in yaml.safe_load(EVIDENCE_YAML.read_text()) if e["id"] == "DB-55")
    items = kb.evidence_for(quote, k=5, evidence_ids=["DB-21", "DB-55"])
    assert items[0].evidence_id == "DB-55" and items[0].quote_in_chunk
    assert items[0].hit.meta.evidence_ids[0] != "DB-55"
    assert len({i.evidence_id for i in items}) == len(items)


def test_empty_and_stopword_queries(kb):
    assert kb.search("   ") == []
    assert kb.search("the of and", mode="bm25") == []
