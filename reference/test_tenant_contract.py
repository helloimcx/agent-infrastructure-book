import unittest
from tenant_contract import Cell,Grants,Principal,schema_for,token_digest


class TenantContractTests(unittest.TestCase):
    def test_scopes(self):
        a=Principal("alpha","alice","repo")
        self.assertNotEqual(a.key("same"),Principal("beta","alice","repo").key("same"))
        self.assertNotEqual(a.key("same"),Principal("alpha","bob","repo").key("same"))
        self.assertNotEqual(a.key("same"),Principal("alpha","alice","other").key("same"))
        self.assertEqual(a.key("same"),Principal("alpha","alice","repo").key("same"))
        for value in ("../x","x-y","public;drop","ROOT","", "x"*25):
            with self.assertRaises(ValueError):schema_for(value)
        for key in ("", "a"*129, "foo\n", "中文"):
            with self.assertRaises(ValueError):a.key(key)

    def test_grants(self):
        token="synthetic-tenant-secret-a"*2
        a={"tenant":"alpha","user":"alice","project":"repo","token_sha256":token_digest(token)}
        b=dict(a,tenant="beta",token_sha256=token_digest("synthetic-tenant-secret-b"*2))
        grants=Grants([a,b])
        self.assertEqual(grants.authenticate("Bearer "+token),Principal("alpha","alice","repo"))
        for value in (token,"Bearer wrong","Bearer "+a["token_sha256"],"Bearer "+token+" "):
            self.assertIsNone(grants.authenticate(value))
        for raw in ([a,b,dict(a,tenant="other")],[dict(a,tenant="../x")],[dict(a,token_sha256="nope")]):
            with self.assertRaises(ValueError):Grants(raw)

    def test_cell(self):
        cell=Cell("alpha","a"*32,"b"*64,1,6)
        self.assertEqual(cell.schema,"agent_tenant_alpha")
        for quota in (0,-1,True,1000001):
            with self.assertRaises(ValueError):Cell("alpha","a"*32,"b"*64,1,quota)


if __name__=="__main__":unittest.main()
