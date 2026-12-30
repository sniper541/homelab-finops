"""Persist Mini App sessions and consume signed launches across API replicas."""
from alembic import op

revision = "a62910ed9b42"
down_revision = "a62909ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        CREATE TABLE public.miniapp_sessions (
            launch_digest bytea PRIMARY KEY CHECK (octet_length(launch_digest) = 32),
            token_digest bytea NOT NULL UNIQUE CHECK (octet_length(token_digest) = 32),
            user_id bigint REFERENCES public.users(id) ON DELETE SET NULL,
            telegram_id bigint NOT NULL CHECK (telegram_id > 0),
            issued_at timestamptz NOT NULL DEFAULT statement_timestamp(),
            expires_at timestamptz NOT NULL CHECK (expires_at > issued_at),
            revoked_at timestamptz
        );
        CREATE INDEX miniapp_sessions_expires_idx ON public.miniapp_sessions (expires_at);
        CREATE INDEX miniapp_sessions_user_idx ON public.miniapp_sessions (user_id);
    """)
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime') THEN
            GRANT SELECT, INSERT, DELETE ON public.miniapp_sessions TO finops_runtime;
            GRANT UPDATE (revoked_at) ON public.miniapp_sessions TO finops_runtime;
          END IF;
        END $$;
    """)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("DROP TABLE public.miniapp_sessions")
