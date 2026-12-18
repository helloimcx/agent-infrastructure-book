"""Global trusted cell allocation: one provider identity and origin per tenant."""
from contextlib import closing
from pg_store import open_db
from tenant_contract import Cell
from cluster_nodes import NodeBinding

DIRECTORY="agent_tenant_directory"

DDL=(
    """CREATE SCHEMA IF NOT EXISTS agent_tenant_directory""",
    """CREATE TABLE IF NOT EXISTS tenant_cells(
       tenant text PRIMARY KEY, cluster_id text UNIQUE NOT NULL, profile_version text NOT NULL,
       max_outstanding integer NOT NULL CHECK(max_outstanding>0),
       max_model_requests integer NOT NULL CHECK(max_model_requests>0), ready boolean NOT NULL DEFAULT false)""",
    """CREATE TABLE IF NOT EXISTS tenant_nodes(
       provider_id text PRIMARY KEY, url text UNIQUE NOT NULL, tenant text NOT NULL REFERENCES tenant_cells(tenant),
       node_id text NOT NULL, capacity integer NOT NULL CHECK(capacity>0), UNIQUE(tenant,node_id))""",
)


def config(cell):return (cell.tenant,cell.cluster_id,cell.profile_version,cell.max_outstanding,cell.max_model_requests)


def reserve_cell(dsn,cell,bindings):
    # Commit immutable allocations before initializing a cell. A failed init
    # leaves reservations in place and cannot route traffic until ready.
    with closing(open_db(dsn,DIRECTORY)) as db,db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(hashtext('agent-book:tenant-directory')::bigint)")
        for statement in DDL:db.execute(statement)
        existing=db.execute("SELECT tenant,cluster_id,profile_version,max_outstanding,max_model_requests FROM tenant_cells WHERE tenant=%s",(cell.tenant,)).fetchone()
        if existing:
            if existing!=config(cell) or read_nodes(db,cell.tenant)!=sorted(bindings,key=lambda b:b.node_id):raise ValueError("immutable cell configuration mismatch")
            return
        ids=[b.provider_id for b in bindings];urls=[b.url for b in bindings]
        if not ids or len(set(ids))!=len(ids) or len(set(urls))!=len(urls):raise ValueError("invalid cell node set")
        if db.execute("SELECT 1 FROM tenant_cells WHERE cluster_id=%s",(cell.cluster_id,)).fetchone() or db.execute("SELECT 1 FROM tenant_nodes WHERE provider_id=ANY(%s) OR url=ANY(%s)",(ids,urls)).fetchone():
            raise ValueError("cluster or provider already assigned to another tenant")
        db.execute("INSERT INTO tenant_cells VALUES(%s,%s,%s,%s,%s,false)",config(cell))
        for b in bindings:db.execute("INSERT INTO tenant_nodes VALUES(%s,%s,%s,%s,%s)",(b.provider_id,b.url,cell.tenant,b.node_id,b.capacity))


def read_nodes(db,tenant):
    return [NodeBinding(*r) for r in db.execute("SELECT node_id,url,capacity,provider_id FROM tenant_nodes WHERE tenant=%s ORDER BY node_id",(tenant,))]


def mark_ready(dsn,cell):
    with closing(open_db(dsn,DIRECTORY)) as db,db.transaction():
        row=db.execute("SELECT tenant,cluster_id,profile_version,max_outstanding,max_model_requests FROM tenant_cells WHERE tenant=%s FOR UPDATE",(cell.tenant,)).fetchone()
        if row!=config(cell):raise ValueError("cell configuration mismatch")
        db.execute("UPDATE tenant_cells SET ready=true WHERE tenant=%s",(cell.tenant,))


def resolve_cell(dsn,tenant):
    with closing(open_db(dsn,DIRECTORY)) as db:
        row=db.execute("SELECT tenant,cluster_id,profile_version,max_outstanding,max_model_requests FROM tenant_cells WHERE tenant=%s AND ready",(tenant,)).fetchone()
        if not row:raise ValueError("tenant cell unavailable")
        return Cell(*row),read_nodes(db,tenant)
