"""Restrict ledger tables to the current transaction's verified owner."""
from alembic import op

revision = "a62003ed9b42"
down_revision = "a62002ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    for table in ("wallets", "transfers", "request_receipts", "tags", "transaction_tags",
                  "monthly_budgets", "savings_goals", "recurring_rules", "data_jobs"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"""
            CREATE POLICY tenant_only ON {table}
            USING (user_id = nullif(current_setting('finops.user_id', true),'')::bigint)
            WITH CHECK (user_id = nullif(current_setting('finops.user_id', true),'')::bigint)
        """)
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='finops_runtime') THEN
                GRANT SELECT, INSERT ON wallets, transfers, request_receipts TO finops_runtime;
                GRANT UPDATE (name,icon,color,version,archived_at) ON wallets TO finops_runtime;
                GRANT USAGE ON SEQUENCE wallets_id_seq, transfers_id_seq TO finops_runtime;
            END IF;
        END $$
    """)


def downgrade():
    raise RuntimeError("Review and preserve tenant isolation before rollback.")
