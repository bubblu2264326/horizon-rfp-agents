"""SQL schema (SQLAlchemy Core) and engine factory, shared by the run store and the job queue.

Postgres is the production target; SQLite works with the same code for single-host dev and tests. The
schema itself is owned by Alembic (`migrations/`); `metadata` here mirrors it for queries.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    Engine,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    event,
    false,
    inspect,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB

MIGRATIONS = Path(__file__).parent / "migrations"

Json = JSON().with_variant(JSONB(), "postgresql")
# Run inputs must round-trip byte-for-byte: JSONB re-orders object keys, which would change the prompts built
# from the RFP and therefore the LLM cache keys. Plain `json` on Postgres preserves the document as written.
ExactJson = JSON()
# SQLite only auto-increments INTEGER PRIMARY KEY, so job ids are BIGINT on Postgres and INTEGER there.
JobId = BigInteger().with_variant(Integer(), "sqlite")

metadata = MetaData()

runs = Table(
    "runs",
    metadata,
    Column("id", String(128), primary_key=True),
    Column("tenant_id", String(64), nullable=False),
    Column("kind", String(16), nullable=False),
    Column("mode", String(16), nullable=False),
    Column("status", String(16), nullable=False),
    Column("baseline", String(128)),
    Column("created", Float, nullable=False),
    Column("started", Float),
    Column("finished", Float),
    Column("updated", Float, nullable=False),
    Column("attempt", Integer, nullable=False, server_default="0"),
    Column("error", Text),
    Column("summary", Json, nullable=False),
    Column("inputs", ExactJson, nullable=False),
    Index("ix_runs_tenant_created", "tenant_id", "created"),
    Index("ix_runs_status", "status"),
)

run_events = Table(
    "run_events",
    metadata,
    Column("run_id", String(128), ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True),
    Column("seq", Integer, primary_key=True),
    Column("ts", Float, nullable=False),
    Column("type", String(64), nullable=False),
    Column("node", String(64)),
    Column("msg", Text),
    Column("data", Json, nullable=False),
)

artifacts = Table(
    "artifacts",
    metadata,
    Column("run_id", String(128), ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True),
    Column("name", String(255), primary_key=True),
    Column("key", String(1024), nullable=False),
    Column("size", BigInteger, nullable=False),
    Column("sha256", String(64), nullable=False),
    Column("content_type", String(255), nullable=False),
    Column("created", Float, nullable=False),
)

jobs = Table(
    "jobs",
    metadata,
    Column("id", JobId, primary_key=True, autoincrement=True),
    Column("run_id", String(128), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False, unique=True),
    Column("tenant_id", String(64), nullable=False),
    Column("status", String(16), nullable=False),  # queued | running | succeeded | failed | cancelled | dead
    Column("attempts", Integer, nullable=False, server_default="0"),
    Column("max_attempts", Integer, nullable=False),
    Column("run_after", Float, nullable=False),
    Column("lease_until", Float),
    Column("worker_id", String(128)),
    Column("cancel_requested", Boolean, nullable=False, server_default=false()),
    Column("last_error", Text),
    Column("created", Float, nullable=False),
    Column("updated", Float, nullable=False),
    Index("ix_jobs_claim", "status", "run_after"),
)


def sqlalchemy_url(url: str) -> str:
    """Accept plain `postgresql://` URLs (what most platforms hand out) and pin the psycopg 3 driver."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


def libpq_url(url: str) -> str:
    """The same database as a libpq connection string (for psycopg / the LangGraph checkpointer)."""
    for prefix in ("postgresql+psycopg://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix) :]
    return url


def sqlite_path(url: str) -> Path | None:
    if not url.startswith("sqlite"):
        return None
    _, _, path = url.partition(":///")
    return Path(path) if path and path != ":memory:" else None


def make_engine(url: str) -> Engine:
    url = sqlalchemy_url(url)
    if url.startswith("sqlite"):
        p = sqlite_path(url)
        if p:
            p.parent.mkdir(parents=True, exist_ok=True)
        eng = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})

        # SQLite has one writer at a time; take the write lock at BEGIN so a read-then-write transaction
        # (claiming a job) can't fail half-way with "database is locked". Recipe from the SQLAlchemy docs
        # ("Serializable isolation / Savepoints / Transactional DDL" for pysqlite).
        @event.listens_for(eng, "connect")
        def _connect(dbapi_conn, _rec):  # pragma: no cover - exercised by every sqlite test
            dbapi_conn.isolation_level = None
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=30000")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        @event.listens_for(eng, "begin")
        def _begin(conn):  # pragma: no cover
            conn.exec_driver_sql("BEGIN IMMEDIATE")

        return eng
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=10)


def _alembic_config(engine: Engine):
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    return cfg


def migrate(engine: Engine, revision: str = "head") -> None:
    """Apply Alembic migrations up to `revision` on this engine."""
    from alembic import command

    cfg = _alembic_config(engine)
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, revision)


def schema_status(engine: Engine) -> tuple[str | None, str]:
    """(current revision in the database, head revision of the code)."""
    from alembic.script import ScriptDirectory

    head = ScriptDirectory.from_config(_alembic_config(engine)).get_current_head() or ""
    with engine.connect() as conn:
        if not inspect(conn).has_table("alembic_version"):
            return None, head
        cur = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    return cur, head
