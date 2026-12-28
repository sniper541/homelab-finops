"""Track a throttled last-seen timestamp for aggregate activity metrics."""
from alembic import op

revision = "a62501ed9b42"
down_revision = "a62401ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='3s'")
    op.execute("ALTER TABLE public.users ADD COLUMN last_activity_at timestamptz")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='finops_runtime') THEN
            GRANT SELECT (last_activity_at), UPDATE (last_activity_at)
              ON public.users TO finops_runtime;
          END IF;
        END $$;
    """)


def downgrade():
    raise RuntimeError("Retain aggregate activity timestamps; review data retention before removal.")
