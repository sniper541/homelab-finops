"""Allow the tenant-scoped wallet endpoint to remove unused wallets."""
from alembic import op

revision = "a62914ed9b42"
down_revision = "a62913ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime') THEN
            GRANT DELETE ON public.wallets TO finops_runtime;
          END IF;
        END $$;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime') THEN
            REVOKE DELETE ON public.wallets FROM finops_runtime;
          END IF;
        END $$;
    """)
