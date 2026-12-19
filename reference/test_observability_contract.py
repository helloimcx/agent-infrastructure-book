import json
import unittest
from pathlib import Path
from ops_metrics import DIMENSIONS,render,KINDS,STATUSES

class MetricsContract(unittest.TestCase):
    def test_fixed_labels_zero_fill_and_numeric_scalars(self):
        groups={name:{values[0]:3,"secret-run-id":500} for name,_,_,values in DIMENSIONS}
        body=render(groups,{("model_uncertain","open"):1,("secret","open"):42},
            dict(agent_reported_model_tokens=30,agent_usage_unapplied=1,agent_oldest_parked_age_seconds=2))
        self.assertNotIn("secret",body)
        for name,_,label,values in DIMENSIONS:
            for i,state in enumerate(values):
                self.assertIn(f'{name}{{{label}="{state}"}} {3 if i==0 else 0}\n',body)
        for k in KINDS:
            for s in STATUSES:self.assertIn(f'agent_reconciliation_cases{{kind="{k}",status="{s}"}}',body)
        self.assertTrue(body.endswith("\n"))
    def test_dashboard_queries_exist(self):
        dashboard=json.loads((Path(__file__).parent/"monitoring/dashboards/cells.json").read_text())
        names={d[0] for d in DIMENSIONS}|{"agent_reconciliation_cases","agent_oldest_parked_age_seconds"}
        self.assertTrue(all(t["expr"] in names for p in dashboard["panels"] for t in p["targets"]))

if __name__=="__main__":unittest.main()
