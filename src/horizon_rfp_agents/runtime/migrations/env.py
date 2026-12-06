"""Alembic environment. Migrations run programmatically (`horizon migrate`), which passes a connection in
`config.attributes["connection"]`; running `alembic` by hand falls back to DATABASE_URL."""

from __future__ import annotations

import os

from alembic import context
from sqlalchemy import create_engine

from horizon_rfp_agents.runtime.db import metadata, sqlalchemy_url

config = context.config
target_metadata = metadata


def run_online() -> None:
    conn = config.attributes.get("connection")
    if conn is not None:
        context.configure(connection=conn, target_metadata=target_metadata, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()
        return
    engine = create_engine(sqlalchemy_url(os.environ["DATABASE_URL"]))
    with engine.begin() as c:
        context.configure(connection=c, target_metadata=target_metadata, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    context.configure(url=sqlalchemy_url(os.environ["DATABASE_URL"]), target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()
else:
    run_online()
