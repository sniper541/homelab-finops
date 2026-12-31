"""Allow FinOps to replace a recovered native password."""
from alembic import op

revision = "a62913ed9b42"
down_revision = "a62912ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime') THEN
            GRANT UPDATE (password_hash) ON public.native_auth_credentials TO finops_runtime;
          END IF;
        END $$;
    """)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime') THEN
            REVOKE UPDATE (password_hash) ON public.native_auth_credentials FROM finops_runtime;
          END IF;
        END $$;
    """)
