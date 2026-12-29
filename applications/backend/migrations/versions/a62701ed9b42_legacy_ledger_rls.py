"""Apply the tenant policy to legacy categories and transactions."""
from alembic import op

revision = "a62701ed9b42"
down_revision = "a62601ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        CREATE FUNCTION public.finops_active_entry_count() RETURNS bigint
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog
        AS 'SELECT count(*) FROM public.transactions WHERE deleted_at IS NULL'
    """)
    op.execute("REVOKE ALL ON FUNCTION public.finops_active_entry_count() FROM PUBLIC")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_runtime') THEN
                GRANT EXECUTE ON FUNCTION public.finops_active_entry_count() TO finops_runtime;
            END IF;
        END $$
    """)
    for table in ("categories", "transactions"):
        op.execute(f"""
            CREATE POLICY tenant_only ON public.{table}
            USING (user_id = nullif(current_setting('finops.user_id', true), '')::bigint)
            WITH CHECK (user_id = nullif(current_setting('finops.user_id', true), '')::bigint)
        """)
        op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")


def downgrade():
    raise RuntimeError("Review and preserve tenant isolation before rollback.")
