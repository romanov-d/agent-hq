# Team tasks and handoffs on your machine

Use this with **an existing local workspace** where an administrator has already issued a team credential and registered the project. This is not remote team login, an invitation service or an agent launcher. Run from the Agent HQ checkout:

```sh
python3 -m agenthq.team_cli --db /absolute/path/to/workspace.db --org studio --project 7 tasks
```

Two hidden prompts ask for the **team access credential** and the **project registration token**. Do not put either in shell arguments, environment variables, shared messages or shell history. A terminal with echo disabled is required. Reads open the database read-only; the CLI does not create/migrate a workspace or grant roles. Anyone with direct filesystem ownership of the DB is a trusted local operator; this CLI is not isolation from other local OS owners.

Append these commands after the same three options:

| Goal | Command |
| --- | --- |
| Read the current assignment | `task 21` |
| Assign with no backup | `assign-task 21 MEMBER_ID --no-backup --revision 0 --apply` |
| Prepare an exact checkpoint | `prepare-review ATTEMPT_ID` |
| Open review as the current owner | `open-review ATTEMPT_ID --checkpoint SHA --state-digest DIGEST --revision OWNER_REV --apply` |
| Assign an independent reviewer | `assign-reviewer SUBJECT_ID MEMBER_ID --no-backup --revision REV --apply` |
| Decide as the assigned reviewer | `decide SUBJECT_ID accepted --revision REV --apply` |
| See incoming handoffs | `inbox --mine --kind handoff` |
| Share a project note | `share handoff --source-id 21 --recipient MEMBER_ID --request-id REQUEST_ID --apply` |
| Acknowledge as its recipient | `change ITEM_ID acknowledge --revision REV --request-id REQUEST_ID --apply` |
| Inspect all revisions | `history ITEM_ID` |

Read the current revision, then pass it unchanged. On conflict, read again; do not blindly retry with a larger number. A coordination request ID is 32 lowercase hex digits (one fresh ID per distinct action). Save it before the request and reuse it only to retry the identical input. Shared titles and notes are entered at the terminal and become visible to other authorized members of that project, not just the recipient. No private task body, worker message or artifact is implicitly published.

Assignments require an explicit backup choice; omission of `--due-at` preserves the current deadline. `availability` changes only your own availability. `--record-intent` records notification intent, never sends mail, chat or push. An accepted review records a decision for the exact checkpoint; it neither runs a worker nor merges a branch. `python3 -m agenthq.team_cli --help` lists the remaining commands.
