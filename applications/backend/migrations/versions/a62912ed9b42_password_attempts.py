"""Rate-limit native passwords independently of TOTP enrollment."""
from alembic import op

revision = "a62912ed9b42"
down_revision = "a62911ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        ALTER TABLE public.native_auth_credentials
        ADD COLUMN password_window_until timestamptz NOT NULL DEFAULT '-infinity',
        ADD COLUMN password_attempts smallint NOT NULL DEFAULT 0 CHECK (password_attempts BETWEEN 0 AND 5)
    """)
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime') THEN
            GRANT SELECT (password_window_until, password_attempts),
                  UPDATE (password_window_until, password_attempts)
            ON public.native_auth_credentials TO finops_runtime;
          END IF;
        END $$;
    """)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        ALTER TABLE public.native_auth_credentials
        DROP COLUMN password_window_until, DROP COLUMN password_attempts
    """)
