"""Bound native password and OTP attempts across API replicas."""
from alembic import op

revision = "a62907ed9b42"
down_revision = "a62906ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        ALTER TABLE public.native_auth_totp
        ADD COLUMN login_window_until timestamptz NOT NULL DEFAULT '-infinity',
        ADD COLUMN login_attempts smallint NOT NULL DEFAULT 0 CHECK (login_attempts BETWEEN 0 AND 5)
    """)
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime') THEN
            GRANT SELECT (email_normalized, password_hash) ON public.native_auth_credentials TO finops_runtime;
            GRANT SELECT (login_window_until, login_attempts), UPDATE (login_window_until, login_attempts)
                ON public.native_auth_totp TO finops_runtime;
          END IF;
        END $$
    """)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime') THEN
            REVOKE SELECT (email_normalized, password_hash) ON public.native_auth_credentials FROM finops_runtime;
          END IF;
        END $$
    """)
    op.execute("ALTER TABLE public.native_auth_totp DROP COLUMN login_window_until, DROP COLUMN login_attempts")
