"""Trusted local owner-only initial organization/project admission, not HTTP."""
from contextlib import closing
import getpass
import json
import sqlite3
import sys

from . import private_access as private, team_access as access
from .team_cli import Usage, _secret


def main(argv=None):
    p = Usage(prog='python3 -m agenthq.team_provision', allow_abbrev=False)
    p.add_argument('--db', required=True, help='Existing private absolute workspace SQLite file')
    p.add_argument('--org', required=True, help='Exact organization identifier')
    ops = p.add_subparsers(dest='op', required=True)
    b = ops.add_parser('bootstrap', allow_abbrev=False)
    b.add_argument('--owner-authorized', required=True, action='store_true')
    b.add_argument('--out', required=True, help='New owner-only absolute credential file')
    b.add_argument('--ttl', type=int, default=86400)
    a = ops.add_parser('admit', allow_abbrev=False)
    a.add_argument('--owner-authorized', required=True, action='store_true')
    a.add_argument('--project', required=True, type=int)
    arg = p.parse_args(argv)
    try:
        access._org(arg.org)
        with closing(private._private_db(arg.db, 'rw')[0]) as conn:
            private._workspace(conn)
            if arg.op == 'bootstrap':
                with private._fresh_private(arg.out) as (_, fd):
                    with access._write(conn):
                        result = access.bootstrap_in_transaction(conn, arg.org, owner_authorized=arg.owner_authorized,
                                                                 ttl_seconds=arg.ttl)
                        private._write_credential(fd, result.pop('credential'))
                        result['secret_file_written'] = True
            else:
                credential = _secret('Organization administrator credential: ')
                token = _secret('Exact project registration token: ')
                result = access.register_project(conn, credential, arg.org, arg.project, token,
                                                 owner_authorized=arg.owner_authorized)
        print(json.dumps(result, ensure_ascii=True, separators=(',', ':'), allow_nan=False))
        return 0
    except (ValueError, private.AccessError, sqlite3.Error, OSError, EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        print('Team provisioning denied. Check explicit local owner approval and private workspace.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
