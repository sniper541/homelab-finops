"""Extend recurring schedules and keep the ledger foreign key intact."""
from alembic import op

revision = "a62903ed9b42"
down_revision = "a62902ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        ALTER TABLE recurring_rules
          ADD COLUMN name varchar(100),
          ADD COLUMN anchor_date date,
          ADD COLUMN interval_count smallint NOT NULL DEFAULT 1 CHECK (interval_count BETWEEN 1 AND 365),
          ADD COLUMN version bigint NOT NULL DEFAULT 1,
          ADD COLUMN archived_at timestamptz,
          ADD COLUMN remind_days smallint CHECK (remind_days BETWEEN 0 AND 30)
    """)
    op.execute("""
        CREATE TABLE public.recurring_reminders (
          rule_id bigint NOT NULL REFERENCES public.recurring_rules(id),
          due_date date NOT NULL,
          lead_days smallint NOT NULL CHECK (lead_days BETWEEN 0 AND 30),
          notify_on date NOT NULL,
          claimed_at timestamptz NOT NULL DEFAULT now(),
          claim_id uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),
          sent_at timestamptz,
          PRIMARY KEY (rule_id,due_date,lead_days)
        )
    """)
    op.execute("""
        CREATE FUNCTION public.claim_recurring_reminders()
        RETURNS TABLE (claim_id uuid, telegram_id bigint)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          WITH candidates AS (
            SELECT r.id, u.telegram_id::bigint, d.due, r.remind_days
            FROM public.recurring_rules r
            JOIN public.users u ON u.id=r.user_id AND u.is_active AND u.telegram_id > 0
            LEFT JOIN public.user_settings s ON s.user_id=r.user_id
            JOIN public.wallets w ON (w.id,w.user_id)=(r.wallet_id,r.user_id) AND w.archived_at IS NULL
            JOIN public.categories c ON (c.id,c.user_id)=(r.category_id,r.user_id) AND c.is_active
            CROSS JOIN LATERAL (
              SELECT (r.next_due AT TIME ZONE r.local_zone)::date AS due,
                     (now() AT TIME ZONE coalesce(s.timezone,'Europe/Moscow'))::date AS today
            ) d
            WHERE r.enabled AND r.archived_at IS NULL AND r.remind_days IS NOT NULL
              AND d.today BETWEEN d.due-r.remind_days AND d.due
              AND NOT EXISTS (
                SELECT FROM public.recurring_reminders n
                WHERE (n.rule_id,n.due_date,n.lead_days)=(r.id,d.due,r.remind_days)
              )
            ORDER BY r.next_due,r.id
            LIMIT 10 FOR UPDATE OF r SKIP LOCKED
          ), claimed AS (
            INSERT INTO public.recurring_reminders AS n (rule_id,due_date,lead_days,notify_on)
            SELECT id,due,remind_days,due-remind_days FROM candidates
            ON CONFLICT (rule_id,due_date,lead_days) DO NOTHING
            RETURNING n.rule_id,n.claim_id
          )
          SELECT n.claim_id,c.telegram_id FROM claimed n JOIN candidates c ON c.id=n.rule_id
        $$
    """)
    op.execute("""
        CREATE FUNCTION public.mark_recurring_reminder_sent(delivery_id uuid)
        RETURNS void LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          UPDATE public.recurring_reminders SET sent_at=coalesce(sent_at,now()) WHERE claim_id=delivery_id
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION public.claim_recurring_reminders(), "
               "public.mark_recurring_reminder_sent(uuid) FROM PUBLIC")

    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='finops_runtime') THEN
            GRANT UPDATE(name,anchor_date,interval_count,version,archived_at,remind_days,
                         wallet_id,category_id,currency,amount,cadence)
              ON public.recurring_rules TO finops_runtime;
            GRANT EXECUTE ON FUNCTION public.claim_recurring_reminders(),
                public.mark_recurring_reminder_sent(uuid) TO finops_runtime;
          END IF;
        END $$;
    """)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        LOCK TABLE public.recurring_rules, public.recurring_reminders IN ACCESS EXCLUSIVE MODE;
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM public.recurring_rules
                     WHERE anchor_date IS NOT NULL OR version <> 1)
             OR EXISTS (SELECT 1 FROM public.recurring_reminders) THEN
            RAISE EXCEPTION 'Subscriptions are in use; downgrade would discard schedule or delivery state';
          END IF;
        END $$;
    """)
    op.execute("DROP FUNCTION public.claim_recurring_reminders(), public.mark_recurring_reminder_sent(uuid)")
    op.execute("DROP TABLE public.recurring_reminders")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='finops_runtime') THEN
            REVOKE UPDATE(wallet_id,category_id,currency,amount,cadence)
              ON public.recurring_rules FROM finops_runtime;
          END IF;
        END $$;
    """)
    op.execute("""
        ALTER TABLE recurring_rules DROP COLUMN name, DROP COLUMN anchor_date,
          DROP COLUMN interval_count, DROP COLUMN version, DROP COLUMN archived_at,
          DROP COLUMN remind_days
    """)
