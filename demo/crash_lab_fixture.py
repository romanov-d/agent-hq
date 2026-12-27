#!/usr/bin/env python3
"""Build local, synthetic repositories with an actual cross-repo API regression.

All refs and test inputs are real, deterministic fixture data. No model is used.
The fixture does not install dependencies, configure the user's Git or use a remote.
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from agenthq import bundled_git, owned_lifecycle


# Shared implementation; later variants change only the response schema.
_LIBRARY = '''\
def subtotal_cents(items):
    return sum(item["quantity"] * item["unit_cents"] for item in items)


def quote(items):
    subtotal = subtotal_cents(items)
    # Flat delivery fee, waived for orders of at least $50.
    delivery = 399 if subtotal < 5000 else 0
    payable = subtotal + delivery
'''

_BASE_RESPONSE = '    return {"total_cents": payable, "currency": "USD"}\n'
_HEAD_RESPONSE = '''\
    return {"totals": {"payable_cents": payable}, "currency": "USD"}
'''
_COMPATIBLE_RESPONSE = '''\
    return {
        "total_cents": payable,
        "totals": {"payable_cents": payable},
        "currency": "USD",
    }
'''

# Each producer revision independently tests what its own advertised API exposes.
_SMOKE_HEADER = '''\
from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
'''
_SMOKE_BASE = _SMOKE_HEADER + '''\
from parcel_quote import quote, subtotal_cents

items = [{"quantity": 1, "unit_cents": 250}]
assert subtotal_cents(items) == 250
assert quote(items)["total_cents"] == 649
assert quote(items)["currency"] == "USD"
assert quote([{"quantity": 2, "unit_cents": 2500}])["total_cents"] == 5000
'''
_SMOKE_HEAD = _SMOKE_HEADER + '''\
from parcel_quote import quote, subtotal_cents

items = [{"quantity": 1, "unit_cents": 250}]
assert subtotal_cents(items) == 250
assert quote(items)["totals"]["payable_cents"] == 649
assert quote(items)["currency"] == "USD"
assert quote([{"quantity": 2, "unit_cents": 2500}])["totals"]["payable_cents"] == 5000
'''
_SMOKE_COMPATIBLE = _SMOKE_HEAD + '''\
assert quote(items)["total_cents"] == 649
assert quote([{"quantity": 2, "unit_cents": 2500}])["total_cents"] == 5000
'''

# Every consumer adapter reads one operation from stdin and emits one JSON value.
_ADAPTER_HEADER = '''\
import json
from pathlib import Path
import sys

# Import precisely the producer checkout selected for this comparison.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
'''
_CHECKOUT_BASE = _ADAPTER_HEADER + '''\
from parcel_quote import quote

order = json.load(sys.stdin)
response = quote(order["items"])
if "total_cents" not in response:
    # The existing checkout cannot determine what to charge: fail closed.
    actual = {"error": "quote missing total_cents"}
else:
    actual = {"charged_cents": response["total_cents"], "currency": response["currency"]}
print(json.dumps(actual, sort_keys=True))
'''
_CHECKOUT_HEAD = _ADAPTER_HEADER + '''\
from parcel_quote import quote

order = json.load(sys.stdin)
response = quote(order["items"])
if "payable_cents" not in response.get("totals", {}):
    actual = {"error": "quote missing totals.payable_cents"}
else:
    actual = {"charged_cents": response["totals"]["payable_cents"], "currency": response["currency"]}
print(json.dumps(actual, sort_keys=True))
'''
_REPORTING = _ADAPTER_HEADER + '''\
from parcel_quote import subtotal_cents

order = json.load(sys.stdin)
# Merchandise reporting uses the public subtotal API, unchanged by the release.
actual = {"merchandise_cents": subtotal_cents(order["items"])}
print(json.dumps(actual, sort_keys=True))
'''


def _git(repo, *args):
    # Use only the disposable local repository, even when called with Git-specific
    # environment variables or a custom global Git configuration.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    runtime=bundled_git.resolve();env=bundled_git.environment(env,runtime)
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        GIT_AUTHOR_DATE="2024-01-01T00:00:00+00:00",
        GIT_COMMITTER_DATE="2024-01-01T00:00:00+00:00",
    )
    return subprocess.check_output(
        [runtime.binary if runtime else "git", "-c", "core.hooksPath=" + os.devnull,
         "-c", "commit.gpgSign=false", "-c", "user.name=Crash Lab Fixture",
         "-c", "user.email=fixture@localhost", "-C", str(repo), *args],
        env=env, stderr=subprocess.PIPE if runtime else subprocess.STDOUT, text=True, timeout=30,
    ).strip()


def _init_repo(path):
    path.mkdir()
    # Empty template disables copied hooks and other configured template files.
    _git(path, "init", "--quiet", "--template=", "--initial-branch=main", "--object-format=sha1")
    return path


def _commit(repo, message, files):
    for name, content in files.items():
        (repo / name).write_text(textwrap.dedent(content), encoding="utf-8")
    _git(repo, "add", "--", *files.keys())
    _git(repo, "commit", "--quiet", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def create_fixture(root: Path, *, finite_scope=False):
    """Create the disposable three-repository fixture; return its v1 manifest.

    The selected directory may exist, but none of the fixture's output names may
    already exist. Existing files are never overwritten as part of setup.
    """
    root = Path(root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    targets = ["producer", "checkout", "reporting", "manifest.json"]
    if any((root / name).exists() or (root / name).is_symlink() for name in targets):
        raise FileExistsError("Crash Lab requires unused fixture output names in " + str(root))

    producer = _init_repo(root / "producer")
    producer_base = _commit(producer, "Initial flat parcel quote API", {
        "parcel_quote.py": _LIBRARY + _BASE_RESPONSE,
        "smoke.py": _SMOKE_BASE,
    })
    producer_head = _commit(producer, "Move payable amount into nested totals", {
        "parcel_quote.py": _LIBRARY + _HEAD_RESPONSE,
        "smoke.py": _SMOKE_HEAD,
    })
    producer_compatible = _commit(producer, "Preserve flat field during the API transition", {
        "parcel_quote.py": _LIBRARY + _COMPATIBLE_RESPONSE,
        "smoke.py": _SMOKE_COMPATIBLE,
    })

    checkout = _init_repo(root / "checkout")
    checkout_base = _commit(checkout, "Charge amount from the flat quote", {"check.py": _CHECKOUT_BASE})
    checkout_head = _commit(checkout, "Read payable amount from the new API", {"check.py": _CHECKOUT_HEAD})

    reporting = _init_repo(root / "reporting")
    reporting_base = _commit(reporting, "Report the unaffected merchandise subtotal", {"check.py": _REPORTING})

    # The expected values are fixed contract examples, not recomputed from the
    # candidate implementation. These cover a minimal cart and a larger cart
    # whose subtotal passes the free-delivery threshold.
    small = {"items": [{"quantity": 1, "unit_cents": 250}]}
    larger = {"items": [
        {"quantity": 2, "unit_cents": 1250},
        {"quantity": 3, "unit_cents": 850},
        {"quantity": 1, "unit_cents": 1900},
    ]}
    manifest = {
        "schema": 1,
        "source": "synthetic",
        "title": "Parcel quote: a green library release breaks downstream checkout",
        "producer": {
            "repo": producer.name,
            "variants": {"base": producer_base, "head": producer_head, "compatible": producer_compatible},
            "smoke": "smoke.py",
        },
        "consumers": [
            {
                "name": "checkout",
                "repo": checkout.name,
                "variants": {"base": checkout_base, "head": checkout_head},
                "adapter": "check.py",
                "cases": [
                    {"id": "single-item", "input": small, "expected": {"charged_cents": 649, "currency": "USD"}},
                    {"id": "multiple-items-free-delivery", "input": larger, "expected": {"charged_cents": 6950, "currency": "USD"}},
                ],
            },
            {
                "name": "reporting",
                "repo": reporting.name,
                # No migration is required for the negative control.
                "variants": {"base": reporting_base, "head": reporting_base},
                "adapter": "check.py",
                "cases": [
                    {"id": "single-item", "input": small, "expected": {"merchandise_cents": 250}},
                    {"id": "multiple-items", "input": larger, "expected": {"merchandise_cents": 6950}},
                ],
            },
        ],
    }
    path = root / "manifest.json"
    with path.open("x", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)
        handle.write("\n")
    if finite_scope:
        trees={producer_base:{"parcel_quote.py":_LIBRARY+_BASE_RESPONSE,"smoke.py":_SMOKE_BASE},
               producer_head:{"parcel_quote.py":_LIBRARY+_HEAD_RESPONSE,"smoke.py":_SMOKE_HEAD},
               producer_compatible:{"parcel_quote.py":_LIBRARY+_COMPATIBLE_RESPONSE,"smoke.py":_SMOKE_COMPATIBLE},
               checkout_base:{"check.py":_CHECKOUT_BASE},checkout_head:{"check.py":_CHECKOUT_HEAD},
               reporting_base:{"check.py":_REPORTING}}
        trees={sha:{name:textwrap.dedent(body) for name,body in files.items()} for sha,files in trees.items()}
        return path,owned_lifecycle.crash_fixture_authority(root,path,trees)
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Unused fixture output directory")
    args = parser.parse_args()
    print(create_fixture(args.root))
