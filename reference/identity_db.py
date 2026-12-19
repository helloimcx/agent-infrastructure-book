"""Dedicated per-cell model admission and operator-only identity policy."""
from contextlib import closing
from psycopg import sql
from pg_store import open_db
from secure_cell_db import ensure_role,grant_tables,role_for,assert_login
from tenant_contract import schema_for


def initialize_identity(dsn,cell,model_password,operator_password):
    if model_password==operator_password:raise ValueError("distinct identities")
    with closing(open_db(dsn,cell.schema)) as db,db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(hashtext('agent-book:security-bootstrap')::bigint)")
        db.execute("SET LOCAL password_encryption='scram-sha-256'")
        db.execute("""CREATE TABLE IF NOT EXISTS model_identity_policy(
            id integer PRIMARY KEY CHECK(id=1), generation bigint NOT NULL CHECK(generation>0),
            enabled boolean NOT NULL, changed_at timestamptz NOT NULL DEFAULT clock_timestamp())""")
        db.execute("INSERT INTO model_identity_policy(id,generation,enabled) VALUES(1,1,true) ON CONFLICT DO NOTHING")
        db.execute("""CREATE TABLE IF NOT EXISTS model_capabilities(
            request_id text PRIMARY KEY REFERENCES usage_ledger(request_id),
            run_id text NOT NULL REFERENCES runs(id), worker text NOT NULL, epoch bigint NOT NULL,
            profile_version text NOT NULL, generation bigint NOT NULL,
            phase text NOT NULL CHECK(phase IN ('first_model','final_model')),
            history_digest text NOT NULL CHECK(history_digest ~ '^[a-f0-9]{64}$'),
            token_digest text NOT NULL UNIQUE CHECK(token_digest ~ '^[a-f0-9]{64}$'),
            issued_at timestamptz NOT NULL DEFAULT clock_timestamp(), expires_at timestamptz NOT NULL,
            state text NOT NULL DEFAULT 'issued' CHECK(state IN ('issued','consumed','returned','unusable')),
            consumed_at timestamptz, completed_at timestamptz,
            CHECK((state='issued')=(consumed_at IS NULL)),
            CHECK((state IN ('returned','unusable'))=(completed_at IS NOT NULL)))""")
        db.execute("""CREATE TABLE IF NOT EXISTS model_identity_audit(
            generation bigint PRIMARY KEY, enabled boolean NOT NULL,
            changed_at timestamptz NOT NULL DEFAULT clock_timestamp())""")
        db.execute("INSERT INTO model_identity_audit(generation,enabled) VALUES(1,true) ON CONFLICT DO NOTHING")
        model=role_for(cell.tenant,"model");operator=role_for(cell.tenant,"identity")
        runtime=role_for(cell.tenant,"runtime")
        ensure_role(db,model,model_password);ensure_role(db,operator,operator_password)
        database=db.execute("SELECT current_database()").fetchone()[0]
        for role in (model,operator):
            db.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(database),sql.Identifier(role)))
            db.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(sql.Identifier(cell.schema),sql.Identifier(role)))
        # Bootstrap may have granted runtime SELECT on all preexisting tables.
        for table in ("model_identity_policy","model_capabilities","model_identity_audit"):
            db.execute(sql.SQL("REVOKE ALL ON {}.{} FROM PUBLIC,{}").format(sql.Identifier(cell.schema),sql.Identifier(table),sql.Identifier(runtime)))
        for table,columns in (
            ("runs","id,state,worker,epoch,expiry"),
            ("usage_ledger","request_id,run_id,epoch,profile_version,state,applied"),
            ("checkpoints","run_id,phase,history,profile_version"),
            ("unified_profile","id,version,config")):
            grant_tables(db,cell.schema,model,"SELECT ("+columns+")",(table,))
        grant_tables(db,cell.schema,model,"SELECT,UPDATE (id)",("model_identity_policy",))
        grant_tables(db,cell.schema,model,"SELECT,INSERT (request_id,run_id,worker,epoch,profile_version,generation,phase,history_digest,token_digest,expires_at),UPDATE (state,consumed_at,completed_at)",("model_capabilities",))
        grant_tables(db,cell.schema,operator,"SELECT,UPDATE (generation,enabled,changed_at)",("model_identity_policy",))
        grant_tables(db,cell.schema,operator,"SELECT",("model_capabilities",))
        grant_tables(db,cell.schema,operator,"SELECT,INSERT",("model_identity_audit",))


def change_generation(dsn,tenant,enabled=None):
    """No provider credentials, capabilities, or model-history access here."""
    if enabled is not None and type(enabled) is not bool:raise ValueError("invalid policy")
    with closing(open_db(dsn,schema_for(tenant))) as db,db.transaction():
        assert_login(db,tenant,"identity")
        row=db.execute("""UPDATE model_identity_policy SET generation=generation+1,
            enabled=coalesce(%s,enabled),changed_at=clock_timestamp() WHERE id=1
            RETURNING generation,enabled""",(enabled,)).fetchone()
        db.execute("INSERT INTO model_identity_audit(generation,enabled) VALUES(%s,%s)",row)
        return row
