"""Expose aggregate reminder health to the API's metrics collector."""
from alembic import op

revision = "a62911ed9b42"
down_revision = "a62910ed9b42"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        CREATE FUNCTION public.finops_recurring_reminder_health()
        RETURNS TABLE (protected bigint, unconfirmed_age double precision, scheduling_delay double precision)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
          -- Match the active window and eligibility in claim_recurring_reminders().
          SELECT count(n.claim_id),
                 coalesce(max(extract(epoch FROM statement_timestamp() - n.claimed_at))
                          FILTER (WHERE n.sent_at IS NULL), 0)::double precision,
                 coalesce(max(extract(epoch FROM statement_timestamp() -
                              ((d.due-r.remind_days)::timestamp AT TIME ZONE d.user_zone)))
                          FILTER (WHERE n.claim_id IS NULL), 0)::double precision
          FROM public.recurring_rules r
          JOIN public.users u ON u.id=r.user_id AND u.is_active AND u.telegram_id > 0
          LEFT JOIN public.user_settings s ON s.user_id=r.user_id
          JOIN public.wallets w ON (w.id,w.user_id)=(r.wallet_id,r.user_id) AND w.archived_at IS NULL
          JOIN public.categories c ON (c.id,c.user_id)=(r.category_id,r.user_id) AND c.is_active
          CROSS JOIN LATERAL (
            SELECT (r.next_due AT TIME ZONE r.local_zone)::date AS due,
                   coalesce(s.timezone,'Europe/Moscow') AS user_zone
          ) d
          LEFT JOIN public.recurring_reminders n
            ON (n.rule_id,n.due_date,n.lead_days)=(r.id,d.due,r.remind_days)
          WHERE r.enabled AND r.archived_at IS NULL AND r.remind_days IS NOT NULL
            AND (statement_timestamp() AT TIME ZONE d.user_zone)::date BETWEEN d.due-r.remind_days AND d.due
        $$
    """)
    op.execute("REVOKE ALL ON FUNCTION public.finops_recurring_reminder_health() FROM PUBLIC")
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT FROM pg_roles WHERE rolname='finops_runtime') THEN
            GRANT EXECUTE ON FUNCTION public.finops_recurring_reminder_health() TO finops_runtime;
          END IF;
        END $$;
    """)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("DROP FUNCTION public.finops_recurring_reminder_health()")
