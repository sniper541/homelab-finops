"""Support Telegram-only profiles and optional contact email."""
from alembic import op

revision = "a62909ed9b42"
down_revision = "a62908ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("ALTER TABLE public.user_settings ADD COLUMN contact_email varchar(254)")
    op.execute("""
        ALTER TABLE public.native_auth_sessions
            ALTER COLUMN user_id DROP NOT NULL,
            ADD COLUMN telegram_user_id bigint REFERENCES public.users(id) ON DELETE CASCADE,
            ADD CONSTRAINT native_auth_sessions_one_user
                CHECK ((user_id IS NULL) <> (telegram_user_id IS NULL))
    """)
    op.execute("""
        CREATE INDEX native_auth_sessions_telegram_user
        ON public.native_auth_sessions (telegram_user_id)
        WHERE telegram_user_id IS NOT NULL
    """)
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime') THEN
            GRANT SELECT (telegram_user_id), INSERT (telegram_user_id)
                ON public.native_auth_sessions TO finops_runtime;
          END IF;
        END $$
    """)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("LOCK TABLE public.user_settings IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM public.user_settings WHERE contact_email IS NOT NULL) THEN
            RAISE EXCEPTION 'Cannot downgrade while contact email addresses are stored';
          END IF;
        END $$
    """)
    op.execute("ALTER TABLE public.user_settings DROP COLUMN contact_email")
    # Telegram-only sessions cannot be used by the previous version.
    op.execute("LOCK TABLE public.native_auth_sessions IN ACCESS EXCLUSIVE MODE")
    op.execute("DELETE FROM public.native_auth_sessions WHERE telegram_user_id IS NOT NULL")
    op.execute("""
        ALTER TABLE public.native_auth_sessions
            DROP CONSTRAINT native_auth_sessions_one_user,
            DROP COLUMN telegram_user_id,
            ALTER COLUMN user_id SET NOT NULL
    """)
