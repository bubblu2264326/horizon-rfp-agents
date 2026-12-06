"""Backend selection: embedded SQLite for development, Postgres + pgvector for production."""

from __future__ import annotations

from ..settings import KBSettings
from .base import KBStore, query_terms
from .sqlite import SQLiteStore

__all__ = ["KBStore", "SQLiteStore", "open_store", "query_terms"]


def open_store(settings: KBSettings) -> KBStore:
    if settings.backend in {"postgres", "pg", "pgvector"}:
        if not settings.database_url:
            raise RuntimeError("HORIZON_KB_BACKEND=postgres needs DATABASE_URL=postgresql://...")
        from .postgres import PostgresStore

        return PostgresStore(settings.database_url)
    if settings.backend != "sqlite":
        raise RuntimeError(f"unknown HORIZON_KB_BACKEND {settings.backend!r} (sqlite | postgres)")
    return SQLiteStore(settings.sqlite_path)
