"""Tool contract tests: standard library only, no database needed."""
import json
import unittest

from workspace_tools import (MAX_CONTENT_BYTES, binding, dispatch, normalize_call,
                             tool_definitions, content_digest)


def call(name, arguments):
    return {"id":"call-1","type":"function","function":{"name":name,"arguments":arguments}}


class MockContext:
    def __init__(self, content="def f():\n    pass\n"):
        self.content=content
    def read(self,path,version=None):
        return {"version":1,"sha256":content_digest(self.content),"content":self.content}
    def write(self,path,expected,content):
        return {"ok":True,"path":path,"version":expected+1}


class RegistryTests(unittest.TestCase):
    def test_registry_and_order_independent_digest(self):
        self.assertEqual({x["function"]["name"] for x in tool_definitions()},
                         {"workspace_read","workspace_write","workspace_check_python"})
        a=binding(call("workspace_write",'{"path":"a.py","expected_version":0,"content":"x=1"}'))
        b=binding(call("workspace_write",'{"content":"x=1", "expected_version":0,"path":"a.py"}'))
        self.assertEqual(a,b)
        self.assertNotEqual(a[2],binding(call("workspace_write",'{"path":"a.py","expected_version":1,"content":"x=1"}'))[2])

    def test_paths_and_unknown_tools_rejected(self):
        for path in ("../a.py","/a.py","a/../b.py","a//b.py","a\\b.py","C:/a.py","./x","%2e%2e/a",""):
            with self.subTest(path=path), self.assertRaises(ValueError):
                normalize_call(call("workspace_read",json.dumps({"path":path})))
        with self.assertRaises(ValueError):
            normalize_call(call("shell","{}"))

    def test_strict_arguments(self):
        for args in ('{"path":"x","path":"y"}','{"path":"x","version":true}','{"path":"x","version":1.5}',
                     '{"path":"x","extra":1}','[]','{"path":null}'):
            with self.subTest(args=args), self.assertRaises(ValueError):
                normalize_call(call("workspace_read",args))
        for text in ("\x00", "é"*(MAX_CONTENT_BYTES//2+1)):
            with self.assertRaises(ValueError):
                normalize_call(call("workspace_write",json.dumps({"path":"x","expected_version":0,"content":text})))

    def test_syntax_check_no_execution(self):
        # A valid program that would raise if executed still passes syntax only.
        result=dispatch("workspace_check_python",{"path":"x.py","expected_version":1},MockContext("raise RuntimeError('do not execute')\n"))
        self.assertEqual(result["check"],"python_syntax_only")
        self.assertTrue(result["ok"])
        result=dispatch("workspace_check_python",{"path":"x.py","expected_version":1},MockContext("def ???"))
        self.assertEqual(result["error"],"syntax_invalid")
        result=dispatch("workspace_check_python",{"path":"x.py","expected_version":2},MockContext())
        self.assertEqual(result["error"],"version_conflict")
