"""Synthetic review provider/docs browser server. No user DB or external API calls."""
import json
import os
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/"tests")]
from test_collab import Review
from agenthq import server

fixture=Review("test_exact_gate_requires_separate_roles_and_green_proof")
fixture.setUp()
try:
    fixture.init()
    os.environ["AGENTHQ_DB"]=str(fixture.root/"db")
    (fixture.repo/"api.py").write_text("def calculate(total):\n    return total\n")
    (fixture.repo/"guide.md").write_text("agenthq:symbol api.py::calculate\n")
    fixture.git(fixture.repo,"add",".")
    fixture.git(fixture.repo,"commit","-qm","documented API")
    base=fixture.git(fixture.repo,"rev-parse","HEAD")
    (fixture.repo/"api.py").write_text("def calculate(total, fee):\n    return total-fee\n")
    fixture.git(fixture.repo,"add",".")
    fixture.git(fixture.repo,"commit","-qm","API changed")
    head=fixture.git(fixture.repo,"rev-parse","HEAD")
    http=server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler)
    print(json.dumps({"port":http.server_port,"token":fixture.token,"base":base,"head":head}),flush=True)
    http.serve_forever()
finally:
    fixture.doCleanups()
