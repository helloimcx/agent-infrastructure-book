"""Nonsecret demonstration tokens. Never use these grants outside the local lab."""
import json
from tenant_contract import token_digest
SCOPES={
    "alice":("alpha","alice","repo","fixture-alpha-alice-repo-token-0001"),
    "bob":("alpha","bob","repo","fixture-alpha-bob-repo-token-00002"),
    "other":("alpha","alice","other","fixture-alpha-alice-other-token-003"),
    "beta":("beta","alice","repo","fixture-beta-alice-repo-token-00004"),
}
def grants():
    return [{"tenant":t,"user":u,"project":p,"token_sha256":token_digest(k)} for t,u,p,k in SCOPES.values()]
if __name__=="__main__":print(json.dumps(grants(),separators=(",",":")))
