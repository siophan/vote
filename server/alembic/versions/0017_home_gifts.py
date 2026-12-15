"""Initialize the original homepage gift selection for the first winter season."""
from alembic import op
from sqlalchemy.orm import Session
from app.migration_compat import current_models
from app.programme_rewards import initial_home_gifts

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

def upgrade():
    with current_models(), Session(bind=op.get_bind()) as db:
        initial_home_gifts(db)
        db.commit()

def downgrade():
    # Preserve operator edits and SKU reference prices on schema rollback.
    pass
