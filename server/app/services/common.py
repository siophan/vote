from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session


def insert_ignore(db: Session, model):
    """Dialect-aware INSERT ... ON CONFLICT DO NOTHING builder."""
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        return postgresql.insert(model)
    if dialect == "sqlite":
        return sqlite.insert(model)
    raise RuntimeError(f"unsupported dialect: {dialect}")


def claim_initial_seed(db: Session, key: str, *, already_seeded: bool) -> bool:
    """One-shot initial data. True only on the first run for `key`, which records
    the marker, so later deploys (`python -m app.seed` runs on each one) never
    recreate rows an operator renamed or removed. A database seeded before the
    marker existed (`already_seeded`) gets the marker without seeding again."""
    from app.models import AppSetting

    if db.get(AppSetting, key) is not None:
        return False
    db.add(AppSetting(key=key, value=True))
    db.flush()
    return not already_seeded
