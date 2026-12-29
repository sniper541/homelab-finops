"""Store native MFA enrollment with a shared attempt limit."""
from alembic import op

revision = "a62906ed9b42"
down_revision = "a62905ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        CREATE TABLE public.native_auth_totp (
            user_id bigint PRIMARY KEY REFERENCES public.native_auth_credentials(user_id) ON DELETE CASCADE,
            encrypted_secret bytea NOT NULL,
            pending_until timestamptz NOT NULL,
            pending_attempts smallint NOT NULL DEFAULT 0 CHECK (pending_attempts BETWEEN 0 AND 5),
            last_counter bigint CHECK (last_counter >= 0)
        )
    """)
    op.execute("REVOKE ALL ON public.native_auth_totp FROM PUBLIC")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime') THEN
            GRANT SELECT (user_id, encrypted_secret, pending_until, pending_attempts, last_counter),
                  INSERT (user_id, encrypted_secret, pending_until),
                  UPDATE (encrypted_secret, pending_until, pending_attempts, last_counter)
                ON public.native_auth_totp TO finops_runtime;
          END IF;
        END $$
    """)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        LOCK TABLE public.native_auth_totp IN ACCESS EXCLUSIVE MODE;
        DO $$ BEGIN
          IF EXISTS (SELECT FROM public.native_auth_totp) THEN
            RAISE EXCEPTION 'Native MFA is in use; downgrade would discard factors';
          END IF;
        END $$
    """)
    op.execute("DROP TABLE public.native_auth_totp")
