"""Provider-side fencing and durable identity tests without PostgreSQL/cloud."""
import tempfile
import unittest
from pathlib import Path
from contextlib import closing

from managed_driver import DriverRegistry
from sandbox_pool import LeaseLost
from test_project_runner import payload
from workspace_tools import digest

RID="a"*32; RUN="b"*32


class DriverTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.d=DriverRegistry(self.root,True);self.addCleanup(self.d.close)

    def test_create_retry_destroy_tombstone(self):
        identity=self.d.lifecycle(RID,RUN,1,"create")
        self.assertEqual(self.d.lifecycle(RID,RUN,2,"create"),identity)
        with self.assertRaises(LeaseLost): self.d.lifecycle(RID,RUN,1,"create")
        with self.assertRaises(ValueError): self.d.lifecycle(RID,RUN,3,"destroy","wrong")
        self.assertIsNone(self.d.lifecycle(RID,RUN,3,"destroy",identity))
        self.assertIsNone(self.d.lifecycle(RID,RUN,4,"destroy",identity))
        with self.assertRaises(LeaseLost): self.d.lifecycle(RID,RUN,5,"create")
        with self.assertRaises(LeaseLost): self.d.invoke(RID,RUN,identity,5,"lookup",RUN+":op")
        self.assertIsNone(self.d.driver.inspect(RID))

    def test_run_epoch_fencing_and_idempotent_real_execution(self):
        j=self.d.lifecycle(RID,RUN,1,"create");p=payload();oid=RUN+":1:0"
        receipt=self.d.invoke(RID,RUN,j,2,"submit",oid,digest(p),p)
        with closing(DriverRegistry(self.root)) as second:
            self.assertEqual(second.invoke(RID,RUN,j,3,"submit",oid,digest(p),p),receipt)
            with self.assertRaises(LeaseLost): self.d.invoke(RID,RUN,j,2,"lookup",oid)
            self.assertEqual(second.pump(),1)
            result=second.invoke(RID,RUN,j,4,"lookup",oid)
            self.assertEqual(result["execution_id"],receipt["execution_id"])
            self.assertEqual(result["result"]["status"],"passed")
            self.assertEqual(second.pump(),0)
        with self.assertRaises(ValueError): self.d.invoke(RID,RUN,j,5,"lookup","other:op")

    def test_failed_newer_action_still_fences_old_epoch(self):
        j=self.d.lifecycle(RID,RUN,1,"create");p=payload();oid=RUN+":op"
        with self.assertRaises(ValueError): self.d.invoke(RID,RUN,j,4,"submit",oid,"wrong",p)
        with self.assertRaises(LeaseLost): self.d.invoke(RID,RUN,j,3,"lookup",oid)

    def test_create_effect_without_registry_commit(self):
        identity=self.d.driver.ensure(RID)
        self.assertIsNone(self.d.row(RID))
        self.assertEqual(self.d.lifecycle(RID,RUN,2,"create"),identity)

    def test_destroy_effect_without_registry_commit(self):
        j=self.d.lifecycle(RID,RUN,1,"create");self.d.driver.destroy(RID,j)
        self.assertEqual(self.d.row(RID)["state"],"ready")
        self.assertIsNone(self.d.lifecycle(RID,RUN,2,"destroy",j))
        self.assertEqual(self.d.row(RID)["state"],"destroyed")

    def test_missing_or_replaced_journal_not_recreated(self):
        j=self.d.lifecycle(RID,RUN,1,"create");self.d.driver.destroy(RID,j)
        with self.assertRaises(LeaseLost): self.d.lifecycle(RID,RUN,2,"create")
        other=self.d.driver.ensure(RID);self.assertNotEqual(j,other)
        with self.assertRaises(ValueError): self.d.lifecycle(RID,RUN,2,"destroy",j)
        self.assertEqual(self.d.driver.inspect(RID),other)
