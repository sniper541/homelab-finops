"""Allow the runtime role to verify session freshness."""
from alembic import op

revision = "a62908ed9b42"
down_revision = "a62907ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime') THEN
            GRANT SELECT (issued_at) ON public.native_auth_sessions TO finops_runtime;
          END IF;
        END $$
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime') THEN
            REVOKE SELECT (issued_at) ON public.native_auth_sessions FROM finops_runtime;
          END IF;
        END $$
    """)
