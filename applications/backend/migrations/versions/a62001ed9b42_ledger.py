"""Expand the ledger without assigning a currency or account to historical data."""
from alembic import op

revision = "a62001ed9b42"
down_revision = "0f1f327441cb"
branch_labels = None
depends_on = None


def upgrade():
    # Bound waits. A busy deployment must retry in a reviewed maintenance window.
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    op.execute("""
        CREATE TABLE wallets (
          id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          user_id bigint NOT NULL REFERENCES users(id),
          name varchar(100) NOT NULL CHECK (btrim(name) <> ''),
          kind text NOT NULL CHECK (kind IN ('cash','card','savings','deposit','electronic','custom')),
          currency varchar(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
          opening_balance numeric(20,4) NOT NULL DEFAULT 0 CHECK (opening_balance <> 'NaN'),
          icon varchar(48), color varchar(7) CHECK (color ~ '^#[0-9A-Fa-f]{6}$'),
          archived_at timestamptz, version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (id,user_id), UNIQUE (id,user_id,currency)
        )
    """)
    op.execute("CREATE UNIQUE INDEX wallets_active_name ON wallets (user_id, lower(btrim(name))) WHERE archived_at IS NULL")
    op.execute("""
        ALTER TABLE categories
          ADD COLUMN parent_id bigint,
          ADD COLUMN color varchar(7) CHECK (color ~ '^#[0-9A-Fa-f]{6}$'),
          ADD COLUMN sort_order integer NOT NULL DEFAULT 0,
          ADD UNIQUE (id,user_id,type),
          ADD CHECK (parent_id IS DISTINCT FROM id),
          ADD FOREIGN KEY (parent_id,user_id,type) REFERENCES categories(id,user_id,type)
    """)
    op.execute("""
        ALTER TABLE transactions
          ADD COLUMN wallet_id bigint,
          ADD COLUMN currency varchar(3),
          ADD COLUMN source text NOT NULL DEFAULT 'legacy' CHECK (source IN ('legacy','web','telegram','import','recurring')),
          ADD COLUMN version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
          ADD COLUMN deleted_at timestamptz,
          ADD UNIQUE (id,user_id),
          ADD CHECK ((wallet_id IS NULL AND currency IS NULL AND source='legacy')
                     OR (wallet_id IS NOT NULL AND currency IS NOT NULL)),
          ADD FOREIGN KEY (wallet_id,user_id,currency) REFERENCES wallets(id,user_id,currency)
    """)
    op.execute("CREATE INDEX transactions_wallet_time ON transactions(user_id,wallet_id,occurred_at DESC,id DESC) WHERE deleted_at IS NULL")
    op.execute("""
        CREATE TABLE transfers (
          id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          user_id bigint NOT NULL REFERENCES users(id),
          from_wallet bigint NOT NULL, to_wallet bigint NOT NULL, currency varchar(3) NOT NULL,
          amount numeric(20,4) NOT NULL CHECK (amount > 0 AND amount <> 'NaN'),
          occurred_at timestamptz NOT NULL DEFAULT now(), created_at timestamptz NOT NULL DEFAULT now(),
          request_id uuid NOT NULL, UNIQUE (user_id,request_id),
          CHECK (from_wallet <> to_wallet),
          FOREIGN KEY (from_wallet,user_id,currency) REFERENCES wallets(id,user_id,currency),
          FOREIGN KEY (to_wallet,user_id,currency) REFERENCES wallets(id,user_id,currency)
        )
    """)
    for side in ("from_wallet", "to_wallet"):
        op.execute(f"CREATE INDEX transfers_{side}_time ON transfers(user_id,{side},occurred_at DESC)")
    op.execute("""
        CREATE TABLE request_receipts (
          user_id bigint NOT NULL REFERENCES users(id), action varchar(48) NOT NULL,
          request_id uuid NOT NULL, payload_digest bytea NOT NULL CHECK (octet_length(payload_digest)=32),
          resource_id bigint NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (user_id,action,request_id)
        )
    """)
    op.execute("""
        CREATE TABLE tags (
          id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          user_id bigint NOT NULL REFERENCES users(id),
          name varchar(64) NOT NULL CHECK (btrim(name) <> ''),
          UNIQUE (id,user_id), UNIQUE (user_id,name)
        )
    """)
    op.execute("""
        CREATE TABLE transaction_tags (
          user_id bigint NOT NULL, transaction_id bigint NOT NULL, tag_id bigint NOT NULL,
          PRIMARY KEY(user_id,transaction_id,tag_id),
          FOREIGN KEY (transaction_id,user_id) REFERENCES transactions(id,user_id) ON DELETE CASCADE,
          FOREIGN KEY (tag_id,user_id) REFERENCES tags(id,user_id)
        )
    """)


def downgrade():
    raise RuntimeError("Ledger data may exist. Keep the compatible expanded schema and roll back application code.")
