"""Prepare the Kafka consumer database lease without changing the existing API lease."""
from pathlib import Path

CONNECTION = "database/config/finops-postgres"
LEASE_ROLE = "finops-kafka-consumer"
POLICY = Path(__file__).parent / "policies" / "finops-kafka-consumer.hcl"
LEGACY_ACCESS = '''
path "database/creds/finops-api" {
  capabilities = ["read"]
}
'''


def prepare(vault, sql_admin):
    """Run before the consumer Deployment switches to the dedicated lease."""
    current = vault("GET", CONNECTION)["data"]
    allowed = current["allowed_roles"]
    if current["plugin_name"] != "postgresql-database-plugin" or "finops-api" not in allowed:
        raise RuntimeError("Unexpected FinOps database connection configuration")
    sql_admin("""
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'finops_consumer_runtime') THEN
        CREATE ROLE finops_consumer_runtime NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    ELSIF EXISTS (
        SELECT FROM pg_roles WHERE rolname = 'finops_consumer_runtime'
        AND (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)
    ) THEN
        RAISE EXCEPTION 'Unexpected privileges on finops_consumer_runtime';
    END IF;
END $$;
GRANT CONNECT ON DATABASE finops TO finops_consumer_runtime;
GRANT USAGE ON SCHEMA public TO finops_consumer_runtime;
GRANT INSERT (event_id), SELECT (event_id)
    ON TABLE public.processed_kafka_events TO finops_consumer_runtime;
GRANT finops_consumer_runtime TO vault_db_manager WITH ADMIN OPTION;
""")
    vault("POST", "database/roles/" + LEASE_ROLE, {
        "db_name": "finops-postgres", "default_ttl": "30m", "max_ttl": "2h",
        "creation_statements": [
            'CREATE ROLE "{{name}}" WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE '
            "NOREPLICATION NOBYPASSRLS PASSWORD '{{password}}' VALID UNTIL '{{expiration}}'; "
            'GRANT finops_consumer_runtime TO "{{name}}"; '
            'GRANT "{{name}}" TO vault_db_manager WITH INHERIT TRUE, SET TRUE;'
        ],
        "renew_statements": ["""ALTER ROLE "{{name}}" VALID UNTIL '{{expiration}}';"""],
        "revocation_statements": [
            'ALTER ROLE "{{name}}" NOLOGIN; '
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = '{{name}}'; "
            'DROP ROLE IF EXISTS "{{name}}";'
        ],
    })
    if LEASE_ROLE not in allowed:
        vault("POST", CONNECTION, {"allowed_roles": [*allowed, LEASE_ROLE]})
    vault("PUT", "sys/policies/acl/" + LEASE_ROLE, {"policy": POLICY.read_text() + LEGACY_ACCESS})


def finalize(vault):
    """Remove the legacy lease path after verifying the rollout."""
    vault("PUT", "sys/policies/acl/" + LEASE_ROLE, {"policy": POLICY.read_text()})
