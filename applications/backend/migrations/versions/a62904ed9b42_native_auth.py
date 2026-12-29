"""Store native credentials and sessions against existing FinOps profiles."""
from alembic import op

revision = "a62904ed9b42"
down_revision = "a62903ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        CREATE TABLE public.native_auth_credentials (
            user_id bigint PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
            email_normalized text NOT NULL UNIQUE,
            email_verified_at timestamptz,
            password_hash text NOT NULL CHECK (password_hash LIKE '$argon2id$%'),
            CHECK (octet_length(email_normalized) BETWEEN 3 AND 254
                   AND email_normalized = lower(btrim(email_normalized)))
        )
    """)
    op.execute("""
        CREATE TABLE public.native_auth_sessions (
            token_digest bytea PRIMARY KEY CHECK (octet_length(token_digest) = 32),
            user_id bigint NOT NULL REFERENCES public.native_auth_credentials(user_id) ON DELETE CASCADE,
            issued_at timestamptz NOT NULL DEFAULT statement_timestamp(),
            expires_at timestamptz NOT NULL CHECK (expires_at > issued_at),
            revoked_at timestamptz CHECK (revoked_at >= issued_at)
        )
    """)
    op.execute("CREATE INDEX native_auth_sessions_user ON public.native_auth_sessions(user_id)")
    op.execute("CREATE INDEX native_auth_sessions_expiry ON public.native_auth_sessions(expires_at)")
    op.execute("REVOKE ALL ON public.native_auth_credentials, public.native_auth_sessions FROM PUBLIC")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime') THEN
            GRANT SELECT (user_id, email_verified_at)
                ON public.native_auth_credentials TO finops_runtime;
            GRANT SELECT (token_digest, user_id, expires_at, revoked_at),
                  INSERT (token_digest, user_id, expires_at), UPDATE (revoked_at)
                ON public.native_auth_sessions TO finops_runtime;
          END IF;
        END $$
    """)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        LOCK TABLE public.native_auth_credentials, public.native_auth_sessions IN ACCESS EXCLUSIVE MODE;
        DO $$ BEGIN
          IF EXISTS (SELECT FROM public.native_auth_credentials)
             OR EXISTS (SELECT FROM public.native_auth_sessions) THEN
            RAISE EXCEPTION 'Native auth is in use; downgrade would discard credentials or sessions';
          END IF;
        END $$
    """)
    op.execute("DROP TABLE public.native_auth_sessions, public.native_auth_credentials")
