"""Operator CLI: rotate generation, disable, or enable a tenant's grants."""
import argparse
import json
import os
from identity_db import change_generation

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("action",choices=("rotate","disable","enable"));a=p.parse_args()
    generation,enabled=change_generation(os.environ["AGENT_PG_DSN"],os.environ["AGENT_TENANT"],
        {"rotate":None,"disable":False,"enable":True}[a.action])
    print(json.dumps({"generation":generation,"enabled":enabled}))
