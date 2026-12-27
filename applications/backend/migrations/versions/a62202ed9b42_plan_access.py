"""Limit planning writes to user-scoped rows and mutable settings."""
from alembic import op

revision = "a62202ed9b42"
down_revision = "a62201ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='3s'")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='finops_runtime') THEN
            IF (SELECT count(*) FROM pg_class WHERE oid IN ('public.monthly_budgets'::regclass,
                'public.savings_goals'::regclass,'public.recurring_rules'::regclass)
                AND relrowsecurity) <> 3 THEN
              RAISE EXCEPTION 'Missing planning isolation';
            END IF;
            GRANT SELECT, INSERT ON public.monthly_budgets, public.savings_goals,
                                    public.recurring_rules TO finops_runtime;
            GRANT UPDATE(amount,version) ON public.monthly_budgets TO finops_runtime;
            GRANT UPDATE(archived_at,version) ON public.savings_goals TO finops_runtime;
            GRANT UPDATE(next_due,enabled) ON public.recurring_rules TO finops_runtime;
          END IF;
        END $$;
    """)


def downgrade():
    raise RuntimeError("Roll back clients first and review grants separately.")
