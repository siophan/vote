"""Let old data migrations run today's ORM models.

0015, 0017 and 0018 load and insert rows through `app.models`. Columns and tables that
later migrations add do not exist yet when those steps run, so the ORM's SELECTs and
INSERTs would fail on any database upgraded from before them (a fresh install included).
`current_models` adds what is missing for the duration of the step and removes it again,
so the later migrations still create it themselves.
"""
from contextlib import contextmanager

import sqlalchemy as sa
from alembic import op


@contextmanager
def current_models():
    import app.models  # noqa: F401  (registers every table on Base.metadata)
    from app.db import Base

    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables, columns = [], []
    for table in Base.metadata.sorted_tables:
        if not inspector.has_table(table.name):
            tables.append(table)
            continue
        present = {c["name"] for c in inspector.get_columns(table.name)}
        for col in table.columns:
            if col.name not in present:
                default = col.server_default.arg if col.server_default is not None else None
                op.add_column(table.name, sa.Column(col.name, col.type, nullable=True, server_default=default))
                columns.append((table.name, col.name))
    for table in tables:
        table.create(bind)
    try:
        yield
    finally:
        for table in reversed(tables):
            table.drop(bind)
        for table_name, column in reversed(columns):
            op.drop_column(table_name, column)
