"""Store the credited leg and exchange-rate snapshot of a currency transfer."""
from alembic import op

revision = "a62901ed9b42"
down_revision = "a62801ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    op.execute("""
        ALTER TABLE transfers
          ADD COLUMN to_currency varchar(3),
          ADD COLUMN to_amount numeric(20,4),
          ADD COLUMN exchange_rate numeric(28,12),
          ADD COLUMN rate_observed_at timestamptz,
          ADD COLUMN rate_source text,
          ADD COLUMN rate_manual boolean,
          ADD COLUMN credit_currency varchar(3)
              GENERATED ALWAYS AS (coalesce(to_currency, currency)) STORED,
          ADD CONSTRAINT transfers_rate_snapshot CHECK (
            (to_currency IS NULL AND to_amount IS NULL AND exchange_rate IS NULL
              AND rate_observed_at IS NULL AND rate_source IS NULL AND rate_manual IS NULL)
            OR
            (to_currency IS NOT NULL AND to_currency <> currency
              AND to_amount IS NOT NULL AND to_amount > 0 AND to_amount <> 'NaN'
              AND exchange_rate IS NOT NULL AND exchange_rate > 0 AND exchange_rate <> 'NaN'
              AND rate_observed_at IS NOT NULL AND rate_source IS NOT NULL
              AND btrim(rate_source) <> '' AND rate_manual IS NOT NULL)
          ),
          ADD CONSTRAINT transfers_credit_wallet_fk
            FOREIGN KEY (to_wallet,user_id,credit_currency) REFERENCES wallets(id,user_id,currency),
          DROP CONSTRAINT transfers_to_wallet_user_id_currency_fkey
    """)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    # Validation rejects a downgrade after any cross-currency transfer.
    op.execute("""
        ALTER TABLE transfers
          ADD CONSTRAINT transfers_to_wallet_user_id_currency_fkey
            FOREIGN KEY (to_wallet,user_id,currency) REFERENCES wallets(id,user_id,currency),
          DROP CONSTRAINT transfers_credit_wallet_fk,
          DROP CONSTRAINT transfers_rate_snapshot,
          DROP COLUMN credit_currency,
          DROP COLUMN to_currency,
          DROP COLUMN to_amount,
          DROP COLUMN exchange_rate,
          DROP COLUMN rate_observed_at,
          DROP COLUMN rate_source,
          DROP COLUMN rate_manual
    """)
