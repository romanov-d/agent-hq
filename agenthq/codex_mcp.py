#!/usr/bin/env python3
"""Codex stdio entrypoint (same tools and database, explicit source)."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
os.environ["AGENTHQ_ACTOR"] = "codex"
from agenthq.mcp_server import main
if __name__ == "__main__":
    main()
