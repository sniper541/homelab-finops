"""Restrict user profile writes to columns used by the API."""
from alembic import op

revision = "a62801ed9b42"
down_revision = "a62701ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime') THEN
                REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON TABLE public.users FROM finops_runtime;
                GRANT INSERT (telegram_id, telegram_username, first_name) ON TABLE public.users TO finops_runtime;
                GRANT UPDATE (telegram_id, telegram_username, first_name, keycloak_sub, is_active, updated_at, last_activity_at)
                    ON TABLE public.users TO finops_runtime;
            END IF;
        END $$;
    """)


def downgrade():
    raise RuntimeError("Review user grants before restoring broader permissions.")
