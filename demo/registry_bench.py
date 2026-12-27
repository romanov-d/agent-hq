"""Measure local registry inspection on a disposable two-project fixture; not a production SLA."""
import json
import math
import os
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agenthq import core, registry


def metrics(values, budget_ms):
    ordered = sorted(values)
    p95 = ordered[math.ceil(0.95 * len(values)) - 1]
    return {"samples":len(values), "median_ms":round(statistics.median(values),3),
            "p95_ms":round(p95,3), "budget_ms":budget_ms, "within_budget":p95 <= budget_ms}


def main():
    budget = 750
    with tempfile.TemporaryDirectory() as root:
        conn = core.connect(os.path.join(root, "fixture.db"))
        try:
            for i in (1, 2):
                conn.execute("INSERT INTO projects(id,name,slug) VALUES(?,?,?)",(i,"Fixture "+str(i),str(i)))
            conn.commit()
            registry.inspect(conn, 1)
            samples = []
            for _ in range(30):
                start = time.perf_counter()
                registry.inspect(conn, 1)
                samples.append((time.perf_counter()-start)*1000)
        finally:
            conn.close()
    out = {"scope":"synthetic warm local inspect; two projects, no network or model", "os":platform.system(),
           "machine":platform.machine(),"python":platform.python_version(),"result":metrics(samples,budget),
           "negative_control_rejected":not metrics([budget+1]*30,budget)["within_budget"]}
    print(json.dumps(out, indent=2))
    return int(not(out["result"]["within_budget"] and out["negative_control_rejected"]))


if __name__ == "__main__":
    sys.exit(main())
