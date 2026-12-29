"""Allow a profile to select a currency for reference valuations."""
from alembic import op

revision = "a62902ed9b42"
down_revision = "a62901ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        ALTER TABLE user_settings ADD COLUMN base_currency varchar(3) NOT NULL DEFAULT 'RUB'
            CHECK (base_currency ~ '^[A-Z]{3}$')
    """)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("ALTER TABLE user_settings DROP COLUMN base_currency")
