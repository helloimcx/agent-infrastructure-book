"""Offline protocol contract: workers send only reservation IDs, no prompts/keys."""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from types import SimpleNamespace
from model_proxy_client import BrokerModel,validate_broker,validate_bootstrap,reservation_claim
from persistent_runtime import Lease


class ProxyContract(unittest.TestCase):
    def test_transport(self):
        requests=[];token="a"*43;bootstrap="fixture-workload-bootstrap-only-123456"
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_POST(self):
                data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path,self.headers["Authorization"],data))
                value={"capability":token,"expires_at":123} if self.path=="/identity/grant" else {
                    "reason":"stop","message":{"role":"assistant","content":"ok"},"response_id":"r",
                    "usage":{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2}}
                raw=json.dumps(value).encode();self.send_response(200);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
        with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
            thread=threading.Thread(target=server.serve_forever);thread.start()
            try:
                profile=SimpleNamespace(base_url="https://model.example/v1",model="fixed",max_completion_tokens=64,max_context_bytes=4096)
                m=BrokerModel(profile,[],f"http://127.0.0.1:{server.server_port}",bootstrap)
                lease=Lease("1"*32,"2"*32,3);req="4"*32;usage=[]
                result=m.complete_reserved(lease,req,"first_model",[{"content":"private-history"}],lambda *a:usage.append(a))
                self.assertEqual(result[0],"stop");self.assertEqual(usage[0][0],"r")
                self.assertEqual(requests,[("/identity/grant","Bearer "+bootstrap,reservation_claim(lease,req)),
                    ("/model/complete","Bearer "+bootstrap,{"capability":token})])
                self.assertFalse(hasattr(m,"_key"))
                with self.assertRaises(RuntimeError):m.complete("first_model",[],lambda *_:None)
            finally:server.shutdown();thread.join()

    def test_validation(self):
        for bad in ("http://example.com","http://localhost:1","https://u:p@example.com","https://x/a","https://x?y=1"):
            with self.assertRaises(ValueError):validate_broker(bad)
        for bad in ("short","x"*32+"\n","x"*32+" "):
            with self.assertRaises(ValueError):validate_bootstrap(bad)
        with self.assertRaises(ValueError):reservation_claim(Lease("1"*32,"2"*32,True),"3"*32)


if __name__=="__main__":unittest.main()
