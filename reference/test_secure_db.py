"""Run as the restricted cell runtime DB login, not as the administrator."""
import os
import unittest
from contextlib import closing
from psycopg import errors,sql
from pg_store import open_db
from secure_cell_db import assert_login,role_for
from tenant_contract import schema_for


class RestrictedRuntimeTests(unittest.TestCase):
    def test_cross_schema_and_immutable_data(self):
        tenant=os.environ["AGENT_TENANT"];other="beta" if tenant=="alpha" else "alpha"
        with closing(open_db(os.environ["AGENT_PG_DSN"],schema_for(tenant))) as db:
            assert_login(db,tenant,"runtime")
            self.assertGreater(db.execute("SELECT count(*) FROM runs").fetchone()[0],0)
            forbidden=[
                sql.SQL("SELECT count(*) FROM {}.runs").format(sql.Identifier(schema_for(other))),
                sql.SQL("UPDATE {}.runs SET result='bad'").format(sql.Identifier(schema_for(other))),
                sql.SQL("SET ROLE {}").format(sql.Identifier(role_for(other,"runtime"))),
                "SELECT * FROM agent_tenant_directory.tenant_cells","SELECT * FROM agent_artifacts.catalog",
                "UPDATE tenant_cell_policy SET max_outstanding=99","UPDATE tenant_run_owners SET user_id='intruder'",
                "UPDATE unified_profile SET config='{}'","DELETE FROM verified_deliveries",
                "CREATE TABLE forbidden_table(x int)",
            ]
            for statement in forbidden:
                with self.subTest(statement=str(statement)),self.assertRaises(errors.InsufficientPrivilege):db.execute(statement)


if __name__=="__main__":unittest.main()
