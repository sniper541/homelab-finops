"""Allow the MFA-gated admin API to read minimal audit columns."""
from alembic import op

revision = "a62401ed9b42"
down_revision = "a62301ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='3s'")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='finops_runtime') THEN
            GRANT SELECT (id, actor_id, action, occurred_at, result)
              ON public.audit_events TO finops_runtime;
          END IF;
        END $$;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='finops_runtime') THEN
            REVOKE SELECT (id, actor_id, action, occurred_at, result)
              ON public.audit_events FROM finops_runtime;
          END IF;
        END $$;
    """)
