# deployment — the one reader of a tool's deployment configuration

A tool keeps the values every station of one company shares — the identifier of a base, a table, a workspace, a chat; a setting that is the same for everybody here — in a committed `deployment.yaml` in its own directory. This module reads that file. Which value belongs there and which does not is the standard in [`../README.md`](../README.md) → *Where a value lives*; it is not repeated here.

## The file

```yaml
# Identifiers of this deployment's record system. Not secrets — without the key they open nothing.
crm_base: base_123           # CRM_BASE_ID overrides it on one station
register_table: table_9
entry_address: "https://app.example.test/#/entries/{entry_id}"
```

Flat `key: value` lines from the first column. `#` at the start of a line or after whitespace starts a comment; a value may be quoted, and then `#` and spaces inside it are content. A key with an empty value is an absent key. No nesting and no lists: a line that is not `key: value`, or a key written twice, stops the read with the file and the line — a nested file read in silence as nothing would later produce "no such key" about a key the reader can see. No secrets: the file is committed.

## In a tool

```python
import deployment

base = deployment.resolve(TOOL_DIR, "crm_base", "CRM_BASE_ID")
address = deployment.resolve(TOOL_DIR, "entry_address", "ENTRY_ADDRESS", default="")
```

`resolve` returns the first non-blank variable of the ones named, else the value in the file. A value in neither home raises `DeploymentError` naming the key, the file and the variables — never an empty string, which would surface later as a 404 from an address with a hole in it. `default` is for a setting the tool can work without. `read(path)` returns the whole mapping.

The reader never opens a `.env`: the tool loads its own station file into the environment first, as before, and the variables named in `resolve` are how one station replaces a shared value — a test base, a sandbox.

A tool outside the foundation finds this directory from the repository root: `tools/deployment/`.

A tool that uses a system owned by another tool reads the owner's file — `deployment.resolve(<owner's directory>, …)` — and keeps no copy of the identifier.

**The main branch is one value of the whole repository**, not of a tool: `deployment.main_branch()` returns `main_branch` from the `deployment.yaml` beside this reader, overridden by `DEPLOYMENT_MAIN_BRANCH`, and `main` when neither gives one. Every tool that reserves a number on, merges with, fetches or counts from the main branch asks this function and keeps no branch key of its own; a tool's own variable (`TASK_RESERVE_BRANCH`, `CLOUD_SESSION_BRANCH`) may still override it for that tool alone, which is what its tests do. The file is on the `keep` list of the update, so a deployment's branch survives updates. Changing the main branch is that one line together with renaming the branch on the remote and on every station. From a shell: `tools/py tools/deployment/deployment.py get tools/deployment main_branch`.

## As a command

```bash
tools/py tools/deployment/deployment.py get <tool-dir> <key>
tools/py tools/deployment/deployment.py get <tool-dir> <key> --override VARIABLE
tools/py tools/deployment/deployment.py list <tool-dir>
```

`get` prints the value alone and exits 0; an absent key is a message on stderr and exit 1. This is how an agent gets an identifier for a call through a connector — from the committed file, never by opening the station file that holds the key. `--override` names a variable of the process's environment; without it the command answers with the shared value.

## Tests

```bash
tools/py -m unittest tools/deployment/test_deployment.py
```

Temporary files and an environment passed in as a mapping — no `.env` is read and nothing is called.

## What this tool will not do

Read secrets or station files, know any tool's keys, write the file, or validate a value against the system it names — a tool that has a witness for its identifiers (a schema generated from the live system, say) checks that itself and wires the check into the linter.
