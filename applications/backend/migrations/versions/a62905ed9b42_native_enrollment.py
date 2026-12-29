"""Allow enrollment inserts without credential reads or replacements."""
from alembic import op

revision = "a62905ed9b42"
down_revision = "a62904ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime') THEN
            GRANT INSERT (user_id, email_normalized, email_verified_at, password_hash)
                ON public.native_auth_credentials TO finops_runtime;
          END IF;
        END $$
    """)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime') THEN
            REVOKE INSERT (user_id, email_normalized, email_verified_at, password_hash)
                ON public.native_auth_credentials FROM finops_runtime;
          END IF;
        END $$
    """)
