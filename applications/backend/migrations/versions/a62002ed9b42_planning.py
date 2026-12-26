"""Planning and identity structures, no fabricated balances or identities."""
from alembic import op

revision = "a62002ed9b42"
down_revision = "a62001ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    # Telegram and the sole trusted realm already have unique columns.
    op.execute("""
        ALTER TABLE users ALTER COLUMN telegram_id DROP NOT NULL,
          ADD CHECK (telegram_id IS NOT NULL OR nullif(btrim(keycloak_sub),'') IS NOT NULL)
    """)
    op.execute("""
        ALTER TABLE user_settings
          ADD COLUMN notifications_enabled boolean NOT NULL DEFAULT false,
          ADD COLUMN budget_alert_percent smallint NOT NULL DEFAULT 90
              CHECK (budget_alert_percent BETWEEN 1 AND 100),
          ADD COLUMN display_name varchar(80)
    """)
    op.execute("""
        CREATE TABLE monthly_budgets (
          id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          user_id bigint NOT NULL REFERENCES users(id),
          category_id bigint, category_type text GENERATED ALWAYS AS ('expense') STORED,
          currency varchar(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
          period date NOT NULL CHECK (extract(day from period)=1),
          amount numeric(20,4) NOT NULL CHECK (amount > 0 AND amount <> 'NaN'),
          version bigint NOT NULL DEFAULT 1 CHECK (version>0),
          UNIQUE NULLS NOT DISTINCT (user_id,period,currency,category_id),
          FOREIGN KEY (category_id,user_id,category_type) REFERENCES categories(id,user_id,type)
        )
    """)
    op.execute("""
        CREATE TABLE savings_goals (
          id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          user_id bigint NOT NULL REFERENCES users(id), name varchar(100) NOT NULL CHECK (btrim(name)<>''),
          wallet_id bigint NOT NULL, currency varchar(3) NOT NULL,
          target numeric(20,4) NOT NULL CHECK (target>0 AND target<>'NaN'),
          due_date date, archived_at timestamptz, version bigint NOT NULL DEFAULT 1 CHECK (version>0),
          FOREIGN KEY (wallet_id,user_id,currency) REFERENCES wallets(id,user_id,currency)
        )
    """)
    op.execute("CREATE INDEX goals_owner ON savings_goals(user_id,archived_at)")
    op.execute("""
        CREATE TABLE recurring_rules (
          id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          user_id bigint NOT NULL REFERENCES users(id), wallet_id bigint NOT NULL,
          currency varchar(3) NOT NULL, category_id bigint NOT NULL,
          amount numeric(14,2) NOT NULL CHECK (amount>0 AND amount<>'NaN'),
          cadence text NOT NULL CHECK (cadence IN ('day','week','month','year')),
          local_zone varchar(64) NOT NULL, next_due timestamptz NOT NULL,
          enabled boolean NOT NULL DEFAULT false, UNIQUE(id,user_id),
          FOREIGN KEY (wallet_id,user_id,currency) REFERENCES wallets(id,user_id,currency),
          FOREIGN KEY (category_id,user_id) REFERENCES categories(id,user_id)
        )
    """)
    op.execute("CREATE INDEX recurring_due ON recurring_rules(next_due,id) WHERE enabled")
    op.execute("""
        ALTER TABLE transactions
          ADD COLUMN recurring_rule_id bigint,
          ADD COLUMN scheduled_for timestamptz,
          ADD FOREIGN KEY (recurring_rule_id,user_id) REFERENCES recurring_rules(id,user_id),
          ADD CHECK ((recurring_rule_id IS NULL) = (scheduled_for IS NULL)),
          ADD UNIQUE(recurring_rule_id,scheduled_for)
    """)
    op.execute("""
        CREATE TABLE data_jobs (
          id uuid PRIMARY KEY, user_id bigint NOT NULL REFERENCES users(id),
          direction text NOT NULL CHECK (direction IN ('import','export')),
          format text NOT NULL CHECK (format IN ('csv','xlsx','pdf','json')),
          state text NOT NULL CHECK (state IN ('pending','preview','running','done','failed','cancelled')),
          created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL,
          row_count integer CHECK (row_count >= 0), CHECK (expires_at > created_at)
        )
    """)
    op.execute("CREATE INDEX jobs_owner_time ON data_jobs(user_id,created_at DESC)")
    op.execute("""
        CREATE TABLE audit_events (
          id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
          actor_id bigint REFERENCES users(id) ON DELETE SET NULL,
          action varchar(64) NOT NULL CHECK (action ~ '^[a-z_.]+$'),
          request_id uuid NOT NULL, occurred_at timestamptz NOT NULL DEFAULT now(),
          result text NOT NULL CHECK (result IN ('allowed','denied','failed'))
        )
    """)
    op.execute("CREATE INDEX audit_time ON audit_events(occurred_at DESC)")
    op.execute("REVOKE ALL ON audit_events FROM PUBLIC")


def downgrade():
    raise RuntimeError("Retain the expanded schema to preserve new user identities and planning data.")
