"""One short-lived draft per owner, independent of posted entries."""
from alembic import op

revision = "a62301ed9b42"
down_revision = "a62202ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='3s'")
    op.execute("""
        CREATE TABLE public.bot_drafts (
            user_id bigint PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
            draft_key bigint NOT NULL CHECK (draft_key >= 0),
            body jsonb NOT NULL CHECK (jsonb_typeof(body)='object' AND octet_length(body::text)<=8192),
            expires_at timestamptz NOT NULL DEFAULT (now()+interval '10 minutes')
        );
        ALTER TABLE public.bot_drafts ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.bot_drafts FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_only ON public.bot_drafts
          USING (user_id=nullif(current_setting('finops.user_id',true),'')::bigint)
          WITH CHECK (user_id=nullif(current_setting('finops.user_id',true),'')::bigint);
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='finops_runtime') THEN
            GRANT SELECT, DELETE, INSERT(user_id,draft_key,body), UPDATE(body)
              ON public.bot_drafts TO finops_runtime;
          END IF;
        END $$;
    """)


def downgrade():
    raise RuntimeError("Disable draft recovery before reviewing removal.")
