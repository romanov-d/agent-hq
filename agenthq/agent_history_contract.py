"""Import-free schema constants shared by discovery and actual history readers.

The isolated MCP metadata handshake copies only a reviewed fixed closure.
This module must not import runtime, database, provider or tool handlers.
"""

STREAMS = ("tasks", "journal", "sessions", "missions", "mission_tasks",
           "runs", "proofs", "usage_imports", "usage_native")
MAX_ROWS = 50
MAX_HISTORY_PAGE = 10
HISTORY_FILTERS = ("start", "end", "status", "kind", "provider", "query")

# Import-free Immune recall discovery; the handler is loaded only on an explicit
# tool invocation, never during the packaged metadata probe.
IMMUNE_RECALL_FILTERS = ("scenario", "case", "step", "fingerprint")
IMMUNE_RECALL_STATES = ("reviewed", "candidate", "retired")
IMMUNE_RECALL_LIMIT = 5
