"""PostgreSQL Run store for the reference service; single-user pure-compute demo."""
import uuid
from contextlib import closing

import psycopg
from psycopg import sql

from agent_server import Conflict, TERMINAL
from persistent_runtime import Lease, LostLease

DDL = (
    """CREATE TABLE IF NOT EXISTS runs (
      id text PRIMARY KEY, request_key text NOT NULL UNIQUE, goal text NOT NULL,
      state text NOT NULL CHECK (state IN ('queued','waiting_approval','running',
        'cancel_requested','succeeded','failed','canceled')),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      worker text, epoch bigint NOT NULL DEFAULT 0, expiry timestamptz,
      seq bigint NOT NULL DEFAULT 0, result text,
      approval_id text UNIQUE, decision text,
      CHECK ((worker IS NULL) = (expiry IS NULL))
    )""",
    """CREATE TABLE IF NOT EXISTS run_events (
      run_id text NOT NULL REFERENCES runs(id), seq bigint NOT NULL,
      kind text NOT NULL, epoch bigint NOT NULL,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY(run_id,seq)
    )""",
    """CREATE INDEX IF NOT EXISTS runs_queue_idx ON runs(created_at,id)
       WHERE state='queued'""",
    """CREATE INDEX IF NOT EXISTS runs_expiry_idx ON runs(expiry,id)
       WHERE state IN ('running','cancel_requested')""",
)

def open_db(dsn,schema):
    db=psycopg.connect(dsn,autocommit=True,connect_timeout=5)
    try:
        db.execute(sql.SQL("SET search_path TO {}, pg_catalog").format(sql.Identifier(schema)))
        db.execute("SET statement_timeout TO '10s'")
        db.execute("SET lock_timeout TO '5s'")
    except BaseException:
        db.close()
        raise
    return db

def initialize(dsn,schema="agent_demo"):
    # A dedicated demo database/user is required. Do not share with production schemas.
    with closing(open_db(dsn,schema)) as db, db.transaction():
        db.execute("SELECT pg_advisory_xact_lock(hashtext(%s)::bigint)",("agent-book:"+schema,))
        db.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema)))
        for statement in DDL:
            db.execute(statement)

class PgStore:
    def __init__(self,dsn,schema="agent_demo"):
        self.db=open_db(dsn,schema)
        try:
            self.db.execute("SELECT 1 FROM runs LIMIT 1")
        except BaseException:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    def _event(self,run_id,kind,epoch):
        # Caller owns the run row lock in the same transaction.
        seq=self.db.execute("UPDATE runs SET seq=seq+1 WHERE id=%s RETURNING seq",
                            (run_id,)).fetchone()[0]
        self.db.execute("INSERT INTO run_events(run_id,seq,kind,epoch) VALUES (%s,%s,%s,%s)",
                        (run_id,seq,kind,epoch))

    def submit_task(self,key,goal,require_approval=False):
        rid=uuid.uuid4().hex
        approval=uuid.uuid4().hex if require_approval else None
        state="waiting_approval" if require_approval else "queued"
        with self.db.transaction():
            row=self.db.execute("""INSERT INTO runs(id,request_key,goal,state,approval_id,decision)
                VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(request_key) DO NOTHING RETURNING id""",
                (rid,key,goal,state,approval,"pending" if approval else None)).fetchone()
            if row:
                self._event(rid,state,0)
                return rid,True
            # READ COMMITTED: a new statement observes the winning committed insertion.
            old=self.db.execute("SELECT id,goal,approval_id FROM runs WHERE request_key=%s",(key,)).fetchone()
            if old[1]!=goal or bool(old[2])!=require_approval:
                raise Conflict("idempotency key conflict")
            return old[0],False

    def task(self,run_id):
        row=self.db.execute("""SELECT id,state,epoch,seq,result,approval_id,decision
            FROM runs WHERE id=%s""",(run_id,)).fetchone()
        if row is None: return None
        task=dict(zip(("run_id","state","epoch","seq","result"),row[:5]))
        if row[5]:
            task.update(approval_id=row[5],decision=row[6])
        return task

    def goal(self,run_id):
        return self.db.execute("SELECT goal FROM runs WHERE id=%s",(run_id,)).fetchone()[0]

    def events(self,run_id,after=0):
        return self.db.execute("""SELECT seq,kind,epoch FROM run_events
            WHERE run_id=%s AND seq>%s ORDER BY seq""",(run_id,after)).fetchall()

    def claim(self,worker,ttl):
        if not 0<ttl<=3600: raise ValueError("invalid lease TTL")
        with self.db.transaction():
            row=self.db.execute("""SELECT id FROM runs WHERE state='queued'
                OR (state='running' AND expiry<=clock_timestamp())
                ORDER BY created_at,id FOR UPDATE SKIP LOCKED LIMIT 1""").fetchone()
            if row is None: return None
            rid=row[0]
            epoch=self.db.execute("""UPDATE runs SET state='running',worker=%s,epoch=epoch+1,
                expiry=clock_timestamp()+%s*interval '1 second' WHERE id=%s RETURNING epoch""",
                (worker,ttl,rid)).fetchone()[0]
            self._event(rid,"claimed",epoch)
            return Lease(rid,worker,epoch)

    def _owned(self,lease,state="running"):
        # Acquire the row lock BEFORE evaluating wall-clock expiry. A waiter can
        # cross the expiry boundary while blocked on another transaction.
        row=self.db.execute("SELECT state,worker,epoch FROM runs WHERE id=%s FOR UPDATE",
                            (lease.run_id,)).fetchone()
        if row!=(state,lease.worker,lease.epoch):
            raise LostLease(lease)
        valid=self.db.execute("SELECT expiry>clock_timestamp() FROM runs WHERE id=%s",
                              (lease.run_id,)).fetchone()[0]
        if not valid: raise LostLease(lease)

    def renew(self,lease,ttl):
        if not 0<ttl<=3600: raise ValueError("invalid lease TTL")
        with self.db.transaction():
            self._owned(lease)
            self.db.execute("UPDATE runs SET expiry=clock_timestamp()+%s*interval '1 second' WHERE id=%s",
                            (ttl,lease.run_id))

    def append(self,lease,kind):
        with self.db.transaction():
            self._owned(lease)
            self._event(lease.run_id,kind,lease.epoch)

    def finish_task(self,lease,result):
        with self.db.transaction():
            self._owned(lease)
            self._finish(lease.run_id,lease.epoch,"succeeded",result)

    def _finish(self,rid,epoch,state,result=None):
        self.db.execute("UPDATE runs SET state=%s,worker=NULL,expiry=NULL,result=%s WHERE id=%s",
                        (state,result,rid))
        self._event(rid,state,epoch)

    def fail_task(self,lease):
        with self.db.transaction():
            self._owned(lease)
            self._finish(lease.run_id,lease.epoch,"failed")

    def decide(self,rid,approval_id,approve):
        decision="approved" if approve else "denied"
        with self.db.transaction():
            row=self.db.execute("SELECT state,epoch,approval_id,decision FROM runs WHERE id=%s FOR UPDATE",
                                (rid,)).fetchone()
            if row is None or not row[2] or row[2]!=approval_id:
                raise Conflict("approval mismatch")
            if row[3]==decision: return
            if row[0]!="waiting_approval" or row[3]!="pending":
                raise Conflict("approval no longer pending")
            self.db.execute("UPDATE runs SET state=%s,decision=%s WHERE id=%s",
                            ("queued" if approve else "canceled",decision,rid))
            self._event(rid,decision,row[1])

    def cancel(self,rid):
        with self.db.transaction():
            state,epoch=self.db.execute("SELECT state,epoch FROM runs WHERE id=%s FOR UPDATE",
                                        (rid,)).fetchone()
            if state in TERMINAL or state=="cancel_requested": return
            if state=="running":
                self.db.execute("UPDATE runs SET state='cancel_requested' WHERE id=%s",(rid,))
                self._event(rid,"cancel_requested",epoch)
            else:
                self._finish(rid,epoch,"canceled")

    def acknowledge_cancel(self,lease):
        with self.db.transaction():
            try: self._owned(lease,"cancel_requested")
            except LostLease: return
            self._finish(lease.run_id,lease.epoch,"canceled")

    def reap_canceled(self):
        # Only for pure computation: this is NOT remote process cancellation.
        with self.db.transaction():
            rows=self.db.execute("""SELECT id,epoch FROM runs WHERE state='cancel_requested'
                AND expiry<=clock_timestamp() ORDER BY expiry,id
                FOR UPDATE SKIP LOCKED LIMIT 32""").fetchall()
            for rid,epoch in rows:
                self._finish(rid,epoch,"canceled")
