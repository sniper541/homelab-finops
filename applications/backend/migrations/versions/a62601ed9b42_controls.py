"""FinOps profile controls. Owner remains exclusively in Vault and Keycloak."""
from alembic import op

revision = "a62601ed9b42"
down_revision = "a62501ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='3s'")
    op.execute("""
        CREATE TABLE public.profile_controls (
            singleton boolean PRIMARY KEY CHECK(singleton),
            registration boolean NOT NULL DEFAULT true,
            announcement varchar(500) NOT NULL DEFAULT '',
            version bigint NOT NULL DEFAULT 1
        )
    """)
    op.execute("INSERT INTO public.profile_controls(singleton) VALUES(true)")
    op.execute("""
        CREATE TABLE public.staff_roles (
            profile bigint PRIMARY KEY REFERENCES public.users(id),
            designation text NOT NULL CHECK(designation IN ('admin','support'))
        )
    """)
    op.execute("""
        CREATE TABLE public.control_proofs (
            actor bigint PRIMARY KEY REFERENCES public.users(id),
            digest bytea NOT NULL, expires timestamptz NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE public.backup_checks (
            checked_at timestamptz PRIMARY KEY CHECK(checked_at <= now()),
            restored boolean NOT NULL
        )
    """)
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='finops_runtime') THEN
            GRANT SELECT, UPDATE(registration,announcement,version)
                ON public.profile_controls TO finops_runtime;
            GRANT SELECT, INSERT, UPDATE, DELETE ON public.staff_roles,
                public.control_proofs TO finops_runtime;
            GRANT SELECT ON public.backup_checks TO finops_runtime;
            GRANT UPDATE(is_active) ON public.users TO finops_runtime;
          END IF;
        END $$;
    """)


def downgrade():
    raise RuntimeError("Preserve access controls and verification history")
