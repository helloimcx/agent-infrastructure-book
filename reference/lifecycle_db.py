"""Opt-in lifecycle schema; deletion authority is distinct from publication."""
from contextlib import closing
from psycopg import sql
from pg_store import open_db
from secure_cell_db import initialize_secure,ensure_role,grant_tables,role_for
from tenant_contract import identifier

LEDGER="agent_artifacts.lifecycle"

def initialize_lifecycle(dsn,cell,profile,bindings,runtime_password,artifact_password,gc_password):
    if len({runtime_password,artifact_password,gc_password})!=3:
        raise ValueError("distinct role credentials required")
    initialize_secure(dsn,cell,profile,bindings,runtime_password,artifact_password)
    with closing(open_db(dsn,cell.schema)) as db, db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(hashtext('agent-book:security-bootstrap')::bigint)")
        db.execute("""CREATE TABLE IF NOT EXISTS run_restore_lineage(
            run_id text PRIMARY KEY REFERENCES runs(id), source_run_id text NOT NULL REFERENCES runs(id),
            source_digest text NOT NULL CHECK(source_digest ~ '^[a-f0-9]{64}$'),
            CHECK(run_id<>source_run_id))""")
        runtime=role_for(cell.tenant,"runtime");artifact=role_for(cell.tenant,"artifact");gc=role_for(cell.tenant,"gc")
        grant_tables(db,cell.schema,runtime,"SELECT,INSERT",("run_restore_lineage",))
        ensure_role(db,gc,gc_password)
        database=db.execute("SELECT current_database()").fetchone()[0]
        db.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(database),sql.Identifier(gc)))
        db.execute(sql.SQL("GRANT USAGE ON SCHEMA agent_artifacts TO {}").format(sql.Identifier(gc)))
        db.execute("""CREATE TABLE IF NOT EXISTS agent_artifacts.lifecycle (
            tenant text NOT NULL CHECK(tenant ~ '^[a-z][a-z0-9_]{0,23}$'),
            run_id text NOT NULL CHECK(run_id ~ '^[a-f0-9]{32}$'),
            bundle_digest text NOT NULL CHECK(bundle_digest ~ '^[a-f0-9]{64}$'),
            size_bytes integer NOT NULL CHECK(size_bytes BETWEEN 1 AND 262144),
            state text NOT NULL DEFAULT 'publishing' CHECK(state IN ('publishing','ready','retiring','deleted')),
            retain_until timestamptz, protected_until timestamptz,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            deleted_at timestamptz, PRIMARY KEY(tenant,run_id),
            CHECK((state='publishing')=(retain_until IS NULL)),
            CHECK((state='deleted')=(deleted_at IS NOT NULL)))""")
        db.execute("ALTER TABLE agent_artifacts.lifecycle ENABLE ROW LEVEL SECURITY")
        db.execute("ALTER TABLE agent_artifacts.lifecycle FORCE ROW LEVEL SECURITY")
        db.execute("DROP POLICY IF EXISTS lifecycle_cell ON agent_artifacts.lifecycle")
        db.execute("""CREATE POLICY lifecycle_cell ON agent_artifacts.lifecycle
            USING(current_user::text IN ('agent_artifact_'||tenant,'agent_gc_'||tenant))
            WITH CHECK(current_user::text IN ('agent_artifact_'||tenant,'agent_gc_'||tenant))""")
        db.execute("REVOKE ALL ON agent_artifacts.lifecycle FROM PUBLIC")
        db.execute(sql.SQL("GRANT SELECT,INSERT (tenant,run_id,bundle_digest,size_bytes),UPDATE (state,retain_until,protected_until) ON {} TO {}").format(sql.SQL(LEDGER),sql.Identifier(artifact)))
        db.execute(sql.SQL("GRANT SELECT,UPDATE (state,deleted_at) ON {} TO {}").format(sql.SQL(LEDGER),sql.Identifier(gc)))
