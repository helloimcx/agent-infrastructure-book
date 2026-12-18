"""Actual PG assertions, run only inside the tenant integration lab."""
import os
import unittest
from contextlib import closing
from dataclasses import replace
from tenant_command_service import load_cell
from tenant_contract import Cell
from tenant_directory import reserve_cell,resolve_cell
from pg_store import open_db


@unittest.skipUnless(os.getenv("AGENT_PG_DSN"),"requires tenant integration lab")
class TenantPGTests(unittest.TestCase):
    def test_provider_alias_and_quota_immutability(self):
        dsn=os.environ["AGENT_PG_DSN"]
        a,bindings,profile=load_cell(dsn,"alpha")
        b,other=resolve_cell(dsn,"beta")
        with self.assertRaises(ValueError):reserve_cell(dsn,replace(a,max_outstanding=2),bindings)
        with self.assertRaises(ValueError):reserve_cell(dsn,Cell("gamma","c"*32,"d"*64,1,10),bindings)
        with self.assertRaises(ValueError):reserve_cell(dsn,Cell("gamma","c"*32,"d"*64,1,10),[replace(bindings[0],url="http://127.0.0.1:9999")])
        with self.assertRaises(ValueError):reserve_cell(dsn,Cell("gamma","c"*32,"d"*64,1,10),[replace(bindings[0],provider_id="f"*32)])
        self.assertNotEqual(a.profile_version,b.profile_version)
        self.assertNotEqual(bindings[0].provider_id,other[0].provider_id)
        for cell,expected in ((a,6),(b,7)):
            with closing(open_db(dsn,cell.schema)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM usage_ledger").fetchone()[0],expected)
                self.assertEqual(db.execute("SELECT count(*) FROM runs r LEFT JOIN tenant_run_owners o ON r.id=o.run_id WHERE o.run_id IS NULL").fetchone()[0],0)
                self.assertEqual(db.execute("SELECT count(*) FROM sandbox_resources WHERE state!='destroyed'").fetchone()[0],0)


if __name__=="__main__":unittest.main()
