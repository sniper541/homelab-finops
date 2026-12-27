"""One pending two-channel proof per existing profile."""
from alembic import op

revision = "a62101ed9b42"
down_revision = "a62003ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("SET LOCAL statement_timeout = '20s'")
    op.execute("""
        CREATE TABLE identity_link_proofs (
            owner_id bigint PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            origin text NOT NULL CHECK (origin IN ('web','bot')),
            binding bytea NOT NULL CHECK (octet_length(binding)=32),
            digest bytea NOT NULL UNIQUE CHECK (octet_length(digest)=32),
            candidate text,
            cancelled boolean NOT NULL DEFAULT false,
            issued_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            expires_at timestamptz NOT NULL DEFAULT clock_timestamp()+interval '3 minutes',
            CHECK (expires_at > issued_at AND expires_at <= issued_at+interval '4 minutes')
        )
    """)
    op.execute("CREATE INDEX link_expiry ON identity_link_proofs(expires_at)")
    op.execute("REVOKE ALL ON identity_link_proofs FROM PUBLIC")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='finops_runtime') THEN
            GRANT SELECT, INSERT, UPDATE, DELETE ON identity_link_proofs TO finops_runtime;
            GRANT INSERT (actor_id, action, request_id, result) ON audit_events TO finops_runtime;
          END IF;
        END $$
    """)


def downgrade():
    raise RuntimeError("Disable linking and preserve the audit trail before rollback.")
