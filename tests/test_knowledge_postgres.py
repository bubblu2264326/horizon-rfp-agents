"""Production backend (Postgres + pgvector) behaves like the embedded one.

Runs against ``DATABASE_URL`` if set, otherwise an embedded Postgres from the ``pgserver`` dev dependency;
skipped when neither is available.
"""

from __future__ import annotations

import os

import pytest
import yaml

from horizon_rfp_agents.knowledge.embeddings import HashEmbedder
from horizon_rfp_agents.knowledge.ingest import Ingestor
from horizon_rfp_agents.knowledge.models import Filters
from horizon_rfp_agents.knowledge.retrieval import HybridRetriever
from kb_helpers import EVIDENCE_YAML


@pytest.fixture(scope="module")
def pg_url(tmp_path_factory):
    if os.getenv("DATABASE_URL"):
        yield os.environ["DATABASE_URL"]
        return
    pgserver = pytest.importorskip("pgserver")
    try:
        srv = pgserver.get_server(str(tmp_path_factory.mktemp("pg")), cleanup_mode="stop")
    except Exception as e:  # pragma: no cover - environment-dependent
        pytest.skip(f"embedded postgres unavailable: {e}")
    yield srv.get_uri()
    srv.cleanup()


@pytest.fixture(scope="module")
def pg_store(pg_url, tmp_path_factory):
    from horizon_rfp_agents.knowledge.stores.postgres import PostgresStore

    st = PostgresStore(pg_url)
    st.ensure_model("hash-test", 1)  # force a reset to a clean slate for this module
    yield st
    st.close()


def test_postgres_ingest_search_filters_graph(pg_store, tmp_path):
    raw = yaml.safe_load(EVIDENCE_YAML.read_text())
    subset = [e for e in raw if e["id"] in {"DB-18", "DB-45", "DB-61", "DB-77", "DB-36", "DB-55"}]
    yml = tmp_path / "evidence.yaml"
    yml.write_text(yaml.safe_dump(subset))
    (tmp_path / "sources").symlink_to(EVIDENCE_YAML.parent / "sources")

    emb = HashEmbedder(256)
    ing = Ingestor(pg_store, emb)
    rep = ing.ingest_evidence_pack(yml)
    assert len(rep.added) == 6 and rep.chunks_embedded > 0
    assert ing.ingest_evidence_pack(yml).chunks_embedded == 0  # incremental

    quotes = {e["id"]: e["quote"] for e in subset}
    r = HybridRetriever(pg_store, emb, quotes=quotes)
    hits = r.search("Walmart on-time in-full thresholds for suppliers", k=5)
    assert any("DB-61" in h.evidence_ids for h in hits)
    assert all(h.ranks for h in hits)

    for mode in ("bm25", "dense"):
        uk = r.search("food waste reduction", k=5, filters=Filters(geography="UK"), mode=mode)
        assert uk and all("uk" in h.meta.geography.lower() for h in uk)
        a_only = r.search(
            "food waste stockouts", k=5, filters=Filters(min_reliability="A", topics=["waste"]), mode=mode
        )
        assert a_only and all(h.meta.reliability == "A" for h in a_only)

    items = r.evidence_items(quotes["DB-55"], k_items=3)
    assert items[0].evidence_id == "DB-55" and items[0].quote_in_chunk

    pg_store.save_graph("t", [{"id": "a", "type": "kpi", "label": "A", "props": {"x": 1}}],
                        [{"source": "a", "target": "a", "type": "self", "props": {}}])  # fmt: skip
    nodes, edges = pg_store.load_graph("t")
    assert nodes[0]["props"] == {"x": 1} and edges[0]["type"] == "self"
    assert pg_store.stats()["backend"] == "postgres"

    # pruning removes documents whose evidence items are gone
    yml.write_text(yaml.safe_dump(subset[:-1]))
    assert len(ing.ingest_evidence_pack(yml).removed) == 1
