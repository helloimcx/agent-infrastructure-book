"""Fixed RPC entrypoint installed in a trusted, operator-provisioned remote Sandbox."""
import argparse
import base64
import json
import re
from contextlib import closing
from project_journal import ProjectJournal


def handle(journal, request):
    if not isinstance(request,dict) or request.get("journal_id")!=journal.identity:
        raise ValueError("journal identity mismatch")
    action=request.get("action")
    keys={"journal_id","action"}
    if action=="check" and set(request)==keys:
        result=None
    elif action=="lookup" and set(request)==keys|{"operation_id"}:
        oid=request["operation_id"]
        if not isinstance(oid,str) or not re.fullmatch(r"[A-Za-z0-9:_-]{1,160}",oid):
            raise ValueError("invalid operation")
        result=journal.lookup(oid)
    elif action in ("submit","cancel") and set(request)==keys|{"operation_id","digest","payload"}:
        result=getattr(journal,action)(request["operation_id"],request["digest"],request["payload"])
    else:
        raise ValueError("invalid request")
    return {"journal_id":journal.identity,"observation":result}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--directory",required=True)
    p.add_argument("--request",required=True)
    args=p.parse_args()
    if len(args.request)>262144:
        raise ValueError("request too large")
    request=json.loads(base64.b64decode(args.request,validate=True))
    with closing(ProjectJournal(args.directory)) as journal:
        print(json.dumps(handle(journal,request),ensure_ascii=False,separators=(",",":")))


if __name__=="__main__":
    main()
