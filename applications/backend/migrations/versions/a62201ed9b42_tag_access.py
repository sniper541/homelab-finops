"""Grant only the tag operations required by the ledger."""
from alembic import op

revision = "a62201ed9b42"
down_revision = "a62101ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='3s'")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='finops_runtime') THEN
            IF (SELECT count(*) FROM pg_class WHERE oid IN ('public.tags'::regclass,
                'public.transaction_tags'::regclass) AND relrowsecurity) <> 2 THEN
              RAISE EXCEPTION 'Missing tenant isolation';
            END IF;
            GRANT SELECT, INSERT ON public.tags TO finops_runtime;
            GRANT SELECT, INSERT, DELETE ON public.transaction_tags TO finops_runtime;
          END IF;
        END $$;
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='finops_runtime') THEN
            REVOKE SELECT, INSERT ON public.tags FROM finops_runtime;
            REVOKE SELECT, INSERT, DELETE ON public.transaction_tags FROM finops_runtime;
          END IF;
        END $$;
    """)
