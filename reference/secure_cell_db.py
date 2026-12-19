"""Dedicated reference DB bootstrap; non-owner cell roles and RLS catalog."""
from contextlib import closing
from psycopg import sql
from psycopg.conninfo import make_conninfo
from pg_store import open_db
from tenant_contract import Cell,identifier,schema_for
from tenant_command_store import initialize_tenant,verify_profile
from llm_command_service import read_profile
from cluster_control import read_bindings

CATALOG="agent_artifacts"


def role_for(tenant,kind):
    if kind not in ("runtime","artifact","gc","model","identity","observer","reconciler","recovery"):raise ValueError("invalid role kind")
    return "agent_"+kind+"_"+identifier(tenant)


def scoped_dsn(base,tenant,kind,password):
    if not isinstance(password,str) or not password or "\x00" in password:raise ValueError("missing cell password")
    return make_conninfo(base,user=role_for(tenant,kind),password=password)


def assert_login(db,tenant,kind):
    role=role_for(tenant,kind)
    row=db.execute("""SELECT current_user,session_user,rolsuper,rolcreaterole,rolcreatedb,rolreplication,rolbypassrls
                      FROM pg_roles WHERE rolname=current_user""").fetchone()
    if row!=(role,role,False,False,False,False,False):raise ValueError("unexpected database principal")


def ensure_role(db,role,password):
    if not isinstance(password,str) or len(password)<16 or "\x00" in password:raise ValueError("require distinct strong lab password")
    found=db.execute("SELECT rolsuper,rolcreaterole,rolcreatedb,rolreplication,rolbypassrls,rolinherit,rolcanlogin FROM pg_roles WHERE rolname=%s",(role,)).fetchone()
    if found is None:
        db.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS NOINHERIT PASSWORD {}").format(sql.Identifier(role),sql.Literal(password)))
    else:
        if found!=(False,False,False,False,False,False,True) or db.execute("""SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON m.member=r.oid WHERE r.rolname=%s""",(role,)).fetchone():raise ValueError("unsafe existing role")
        db.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role),sql.Literal(password)))


def grant_tables(db,schema,role,priv,tables):
    for table in tables:
        db.execute(sql.SQL("GRANT "+priv+" ON TABLE {}.{} TO {}").format(sql.Identifier(schema),sql.Identifier(table),sql.Identifier(role)))


def initialize_secure(dsn,cell,profile,bindings,runtime_password,artifact_password):
    if runtime_password==artifact_password:raise ValueError("distinct database credentials required")
    # All admin initialization is offline/operator-only on a dedicated database.
    initialize_tenant(dsn,cell,profile,bindings)
    with closing(open_db(dsn,cell.schema)) as db,db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(hashtext('agent-book:security-bootstrap')::bigint)")
        db.execute("SET LOCAL password_encryption='scram-sha-256'")
        database=db.execute("SELECT current_database()").fetchone()[0]
        runtime=role_for(cell.tenant,"runtime");artifact=role_for(cell.tenant,"artifact")
        ensure_role(db,runtime,runtime_password);ensure_role(db,artifact,artifact_password)
        db.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(database)))
        db.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
        db.execute("REVOKE ALL ON SCHEMA agent_tenant_directory FROM PUBLIC")
        db.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM PUBLIC").format(sql.Identifier(cell.schema)))
        db.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {},{}").format(sql.Identifier(database),sql.Identifier(runtime),sql.Identifier(artifact)))
        db.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {},{}").format(sql.Identifier(cell.schema),sql.Identifier(runtime),sql.Identifier(artifact)))
        db.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {},{}").format(sql.Identifier(cell.schema),sql.Identifier(runtime),sql.Identifier(artifact)))
        db.execute(sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(sql.Identifier(cell.schema),sql.Identifier(runtime)))
        grant_tables(db,cell.schema,runtime,"INSERT",("runs","run_events","checkpoints","usage_ledger","harness_operations","workspace_intents","workspace_revisions","workspace_reconciliations","execution_inputs","sandbox_resources","provider_transport_deferrals","command_receipts","project_imports","verified_deliveries","tenant_run_owners"))
        grant_tables(db,cell.schema,runtime,"UPDATE",("runs","checkpoints","usage_ledger","harness_operations","sandbox_resources","sandbox_nodes","provider_transport_deferrals","command_receipts"))
        # SELECT FOR UPDATE requires UPDATE on at least one column. The singleton
        # id is constrained to 1; no policy/config field can be updated.
        grant_tables(db,cell.schema,runtime,"UPDATE (id)",("tenant_cell_policy","sandbox_config"))
        grant_tables(db,cell.schema,artifact,"SELECT",("runs","tenant_run_owners","verified_deliveries"))
        db.execute("CREATE SCHEMA IF NOT EXISTS agent_artifacts")
        db.execute("REVOKE ALL ON SCHEMA agent_artifacts FROM PUBLIC")
        db.execute("""CREATE TABLE IF NOT EXISTS agent_artifacts.catalog (
            tenant text NOT NULL, run_id text NOT NULL, bundle_digest text NOT NULL, size_bytes integer NOT NULL CHECK(size_bytes>0 AND size_bytes<=262144),
            PRIMARY KEY(tenant,run_id), CHECK(tenant ~ '^[a-z][a-z0-9_]{0,23}$'),
            CHECK(run_id ~ '^[a-f0-9]{32}$'), CHECK(bundle_digest ~ '^[a-f0-9]{64}$'))""")
        db.execute("ALTER TABLE agent_artifacts.catalog ENABLE ROW LEVEL SECURITY")
        db.execute("ALTER TABLE agent_artifacts.catalog FORCE ROW LEVEL SECURITY")
        db.execute("DROP POLICY IF EXISTS artifact_cell ON agent_artifacts.catalog")
        db.execute("""CREATE POLICY artifact_cell ON agent_artifacts.catalog
                     USING (current_user::text = 'agent_artifact_' || tenant)
                     WITH CHECK (current_user::text = 'agent_artifact_' || tenant)""")
        db.execute("REVOKE ALL ON TABLE agent_artifacts.catalog FROM PUBLIC")
        db.execute(sql.SQL("GRANT USAGE ON SCHEMA agent_artifacts TO {}").format(sql.Identifier(artifact)))
        db.execute(sql.SQL("GRANT SELECT,INSERT ON TABLE agent_artifacts.catalog TO {}").format(sql.Identifier(artifact)))
        db.execute(sql.SQL("REVOKE ALL ON TABLE agent_artifacts.catalog FROM {}").format(sql.Identifier(runtime)))


def load_secure_cell(dsn,tenant):
    # Restricted login has no directory access; it must use its own pinned
    # local cell metadata, written only by the operator during initialization.
    with closing(open_db(dsn,schema_for(tenant))) as db:
        assert_login(db,tenant,"runtime")
        row=db.execute("SELECT tenant,cluster_id,profile_version,max_outstanding,max_model_requests FROM tenant_cell_policy WHERE id=1").fetchone()
        cell=Cell(*row)
        if cell.tenant!=tenant:raise ValueError("cell identity mismatch")
        bindings=read_bindings(db)
    profile=read_profile(dsn,cell.schema);verify_profile(cell,profile)
    return cell,bindings,profile
