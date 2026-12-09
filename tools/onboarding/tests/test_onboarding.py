"""Tests of the onboarding tool on a throwaway repository: a task contract with a company, a station
file naming `ala`, a people registry, two departments with their check files, a company check file,
stand-in skills and stand-in commands (small Python scripts that exit with the code they are given).
No network and no tool of the station is called; git runs with no global or system configuration.

Run: tools/py -m unittest discover -s tools/onboarding/tests -v
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent
REPO = TOOL.parents[1]
sys.path.insert(0, str(TOOL))

import onboarding as O  # noqa: E402
import probes as P  # noqa: E402
import registry as R  # noqa: E402

# The entity layout module of the template: a pure reader of the task contract, used by every tool to
# find departments. The stand-in repository points at it by absolute path instead of copying it.
LAYOUT = REPO / "tools" / "tasks" / "layout.py"

CLEAN_ENV = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
# Whether a file mode can make a hook inert: git on Windows runs any existing hook file, and `os.access` agrees.
EXEC_BIT = os.name != "nt"
DROPPED_ENV = ("STATION_PERSON", "STATION_NAME", "GIT_AUTHOR_EMAIL", "GIT_DIR", "GIT_WORK_TREE",
               "CLAUDE_CODE_REMOTE", "CLAUDE_CODE_SESSION_ID")

FAKE_EXIT = """\
import sys
code = int(sys.argv[1])
text = " ".join(sys.argv[2:])
if text:
    print(text)
sys.exit(code)
"""
FAKE_ERR = """\
import sys
print(" ".join(sys.argv[2:]), file=sys.stderr)
sys.exit(int(sys.argv[1]))
"""
FAKE_SLEEP = """\
import sys, time
time.sleep(float(sys.argv[1]))
"""
FAKE_JSON = """\
import sys
print(sys.argv[1])
sys.exit(int(sys.argv[2]) if len(sys.argv) > 2 else 0)
"""
FAKE_PLAN = """\
import json, sys
code = int(sys.argv[1])
if code == 2:
    print("mcp_servers: the station names nobody", file=sys.stderr)
    sys.exit(2)
if sys.argv[2] == "garbage":
    print("something else entirely")
    sys.exit(0)
enabled, disabled = json.loads(sys.argv[2]), json.loads(sys.argv[3])
print("person: ala (CLAUDE.local.md) · departments: SALES")
print(f"plan only — with --write: .claude/settings.local.json gets enabledMcpjsonServers {enabled!r} "
      f"and disabledMcpjsonServers {disabled!r}")
"""
# A stand-in for the events ledger's writer: keeps the YAML it is given, says an id or refuses.
FAKE_LEDGER = """\
import sys
code = int(sys.argv[1])
with open("ledger-in.yaml", "a", encoding="utf-8") as fh:
    fh.write(sys.stdin.read() + "---\\n")
if code:
    print("ledger refused the entry", file=sys.stderr)
else:
    print("EV-test-1")
sys.exit(code)
"""

CONTRACT = """\
id_prefix: ACME
owners: [ala, bob, wspolne]
shared_owner: wspolne
departments:
  roots: [departments]
  marker: box.yaml
"""

PEOPLE = """\
people:
  - id: ala
    role: Founder
    departments: [SALES]
    git_identities: [ala@example.com]
    channels:
      - channel: chat
  - id: bob
    role: unsettled
    departments: unsettled
    git_identities: unsettled
    channels: []
"""

FOUNDATION = """\
schema: onboarding-checks/1
checks:
  - id: st-present
    scope: station
    step: setup
    what: "A file is there."
    effect: "Nothing works."
    fix: "Create present.txt."
    blocks: [alpha]
    probe: {kind: file, path: present.txt}
  - id: st-missing
    scope: station
    step: setup
    what: "Another file is there."
    effect: "Alpha has no data."
    fix: "Create absent.txt."
    blocks: [alpha]
    probe: {kind: file, path: absent.txt}
  - id: st-slow
    scope: station
    step: setup
    slow: true
    what: "A slow command passes."
    effect: "Nothing beside."
    fix: "Run it."
    probe: {kind: command, run: ok-cmd}
  - id: pe-entry
    scope: person
    step: onboarding:people
    what: "The person has a role."
    effect: "Beta does not know the person."
    fix: "Write the role."
    blocks: [beta]
    probe: {kind: person_field, field: role, present: true}
  - id: org-prefix
    scope: organization
    step: setup
    what: "The prefix is our own."
    effect: "Ids collide."
    fix: "Set id_prefix."
    probe: {kind: yaml_value, path: "{task_contract}", key: id_prefix, not_equals: REPO}
  - id: org-bg
    scope: organization
    step: onboarding:people
    what: "A background file is there."
    effect: "A background thing is missing."
    fix: "Create nope.txt."
    probe: {kind: file, path: nope.txt}
"""

COMPANY_CHECKS = """\
schema: onboarding-checks/1
checks:
  - id: co-data
    scope: organization
    step: setup
    what: "Company data exists."
    effect: "Org-x has no data."
    fix: "Write the company data."
    blocks: [org-x]
    probe: {kind: file, path: "{company}/data.md"}
"""

SALES_CHECKS = """\
schema: onboarding-checks/1
checks:
  - id: sales-crm
    scope: person
    step: box:SALES
    what: "The CRM note exists."
    effect: "The sales day has no CRM."
    fix: "Write crm.md."
    blocks: [sales-day]
    probe: {kind: file, path: "{department}/crm.md"}
"""

OPS_CHECKS = """\
schema: onboarding-checks/1
checks:
  - id: ops-runbook
    scope: organization
    step: box:OPS
    what: "The runbook exists."
    effect: "Ops has no runbook."
    fix: "Write runbook.md."
    probe: {kind: file, path: "{department}/runbook.md"}
"""


LEDGER = """\
  ledger:
    command: [fake/ledger.py, "0"]
    entry:
      typ: decyzja
      encja: "."
      co: "skip of setup in {session} (gaps: {gaps}); reason: {reason}"
      przez: "{person}"
"""


def session_section(ledger: str = LEDGER, extra: str = "") -> str:
    """The `session` section; `extra` is written as if at the top level and lands inside the section."""
    return textwrap.dedent("""\
        session:
          setup_skill: sa-onboarding-setup
          setup_aliases: [setup]
          onboarding_skill: sa-onboarding
          skip_file: station/skips.json
          cache_file: station/cache.json
          cache_minutes: 10
          max_lines: 8
        """) + ledger + textwrap.indent(extra, "  ")


def config_text(timeout: float = 20, hook_timeout: float = 3, session: str | None = None) -> str:
    return textwrap.dedent(f"""\
        schema: onboarding-config/1
        task_contract: tools/tasks/schema.yaml
        layout: [{json.dumps(str(LAYOUT))}, --schema, tools/tasks/schema.yaml]
        people_registry: company/people.yaml
        unset_marker: unsettled
        state_dir: state/sa-onboarding
        skill_sources: [skills, company/skills, "departments/*/skills"]
        foundation_checks: foundation.yaml
        timeout_seconds: {timeout}
        hook_timeout_seconds: {hook_timeout}
        commands:
          ok-cmd: [fake/exit.py, "0"]
          miss-cmd: [fake/exit.py, "1", "something is missing"]
          person-cmd: [fake/exit.py, "3", "log in first"]
          odd-cmd: [fake/exit.py, "7", "odd"]
          plan-same: [fake/plan.py, "0", '["a"]', '["b"]']
          plan-diff: [fake/plan.py, "0", '["a", "c"]', '[]']
          plan-none: [fake/plan.py, "2"]
          plan-garbage: [fake/plan.py, "0", garbage]
        """) + (session_section() if session is None else session)


def write(path: Path, text: str, mode: int | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mode is not None:
        path.chmod(mode)
    return path


def git(root: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                         check=True, env={**os.environ, **CLEAN_ENV})
    return out.stdout.strip()


def make_repo(root: Path, company: bool = True) -> None:
    git(root, "init", "-q")
    git(root, "config", "user.email", "ala@example.com")
    write(root / "CLAUDE.local.md", "notes\nperson: ala\nstation: mac-ala\n")
    write(root / "tools/tasks/schema.yaml", CONTRACT + ("company: company\n" if company else ""))
    write(root / "company/people.yaml", PEOPLE)
    write(root / "company/data.md", "# data\n")
    write(root / "company/onboarding/10-base.yaml", COMPANY_CHECKS)
    write(root / "company/onboarding/notes.md", "not a check file\n")
    write(root / "departments/SALES/box.yaml", "name: SALES\nprefix: sales\n")
    write(root / "departments/SALES/onboarding/people.yaml", SALES_CHECKS)
    write(root / "departments/OPS/box.yaml", "name: OPS\n")
    write(root / "departments/OPS/onboarding/base.yaml", OPS_CHECKS)
    write(root / "departments/OPS/onboarding.yaml", "schema: onboarding-checks/1\nchecks: []\n")  # not searched
    for folder, name in (("skills/alpha", "alpha"), ("skills/beta", "beta"), ("skills/gamma", "gamma"),
                         ("company/skills/org-x", "org-x"), ("departments/SALES/skills/sales-day", "sales-day")):
        write(root / folder / "SKILL.md", f"---\nname: {name}\ndescription: test\n---\nbody\n")
    write(root / "fake/exit.py", FAKE_EXIT)
    write(root / "fake/err.py", FAKE_ERR)
    write(root / "fake/sleep.py", FAKE_SLEEP)
    write(root / "fake/json_out.py", FAKE_JSON)
    write(root / "fake/plan.py", FAKE_PLAN)
    write(root / "fake/ledger.py", FAKE_LEDGER)
    write(root / "present.txt", "here\n")
    write(root / "foundation.yaml", FOUNDATION)
    write(root / "onboarding.yaml", config_text())


class Base(unittest.TestCase):
    company = True

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        env = mock.patch.dict(os.environ, CLEAN_ENV)
        env.start()
        self.addCleanup(env.stop)
        for name in DROPPED_ENV:
            os.environ.pop(name, None)
        # The hooks' memory of the probes' answers lies in the station's state folder: here, the throwaway one.
        os.environ["AGENT_STATE_DIR"] = str(self.root / "agent-state")
        make_repo(self.root, company=self.company)
        self.config = self.root / "onboarding.yaml"

    def tearDown(self):
        self.tmp.cleanup()

    # --- helpers ---

    def run_cli(self, *argv: str, stdin: str | None = None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        full = [argv[0], "--root", str(self.root), "--config", str(self.config), *argv[1:]]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(sys, "stdin", io.StringIO(stdin or "")):
            try:
                code = O.main(full)
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def run_json(self, *argv: str) -> tuple[int, dict]:
        code, out, err = self.run_cli(*argv, "--json")
        try:
            return code, json.loads(out)
        except ValueError:
            self.fail(f"not JSON (exit {code}): {out!r} {err!r}")

    def session(self, person: str | None = None):
        argv = ["status", "--root", str(self.root), "--config", str(self.config)]
        if person:
            argv += ["--person", person]
        return O.open_session(O.parser().parse_args(argv), strict=False)

    def probe(self, probe: dict, person: str | None = "ala", department: str | None = None,
              person_action: bool = False, timeout: float | None = None) -> P.Result:
        session = self.session(person)
        if person is None:
            session.person = None
            session.entry = None
        check = R.Check(id="t", scope="station", step="setup", what="w", effect="e", fix="f", blocks=[],
                        slow=False, person_action=person_action, probe=probe, layer="extra",
                        source=self.root / "x.yaml", department="SALES" if department else None,
                        department_dir=department)
        ctx = P.Context(session.config, session.layout, session.person, session.entry, session.entry_error,
                        session.skills, timeout or session.config.timeout)
        return P.evaluate(check, ctx)

    def by_id(self, data: dict) -> dict:
        return {c["id"]: c for c in data["checks"]}

    def write_run(self, name: str, updated: str, marks: dict, current: str | None = None):
        body = {"marks": marks}
        if current:
            body["current"] = current
        write(self.root / "state/sa-onboarding/ala" / name,
              json.dumps({"skill": "sa-onboarding", "schema_version": 1, "updated": updated, "state": body}))


# --- 1, 2: every probe kind ----------------------------------------------------------------------------------


class ProbeKinds(Base):
    def test_command_states(self):
        self.assertEqual(self.probe({"kind": "command", "run": "ok-cmd"}).state, P.PRESENT)
        res = self.probe({"kind": "command", "run": "miss-cmd"})
        self.assertEqual((res.state, res.reason), (P.MISSING, "something is missing"))
        res = self.probe({"kind": "command", "run": "odd-cmd"})
        self.assertEqual(res.state, P.UNKNOWN)
        self.assertIn("exit code 7", res.reason)
        res = self.probe({"kind": "command", "argv": ["fake/ghost.py"]})
        self.assertEqual((res.state, res.reason), (P.UNKNOWN, "script not found: fake/ghost.py"))
        res = self.probe({"kind": "command", "argv": ["fake/err.py", "1", "broken here"]})
        self.assertEqual((res.state, res.reason), (P.MISSING, "broken here"))

    def test_command_person_code(self):
        res = self.probe({"kind": "command", "run": "person-cmd", "ok": [0], "person": [3]})
        self.assertEqual((res.state, res.reason), (P.PERSON, "log in first"))
        # without `person` the same code is nobody's: unknown
        self.assertEqual(self.probe({"kind": "command", "run": "person-cmd"}).state, P.UNKNOWN)

    def test_command_timeout(self):
        res = self.probe({"kind": "command", "argv": ["fake/sleep.py", "5"]}, timeout=0.5)
        self.assertEqual(res.state, P.UNKNOWN)
        self.assertIn("timed out", res.reason)

    def test_command_json_and_stdout(self):
        out = json.dumps({"ok": True, "gaps": []})
        self.assertEqual(self.probe({"kind": "command", "argv": ["fake/json_out.py", out],
                                     "json": "ok", "equals": True}).state, P.PRESENT)
        self.assertEqual(self.probe({"kind": "command", "argv": ["fake/json_out.py", out],
                                     "json": "gaps", "empty": True}).state, P.PRESENT)
        self.assertEqual(self.probe({"kind": "command", "argv": ["fake/json_out.py", out],
                                     "json": "gaps", "nonempty": True}).state, P.MISSING)
        self.assertEqual(self.probe({"kind": "command", "argv": ["fake/json_out.py", "not json"],
                                     "json": "ok", "equals": True}).state, P.UNKNOWN)
        self.assertEqual(self.probe({"kind": "command", "argv": ["fake/exit.py", "0"],
                                     "stdout_empty": True}).state, P.PRESENT)
        self.assertEqual(self.probe({"kind": "command", "argv": ["fake/exit.py", "0", "noise"],
                                     "stdout_empty": True}).state, P.MISSING)
        gaps = json.dumps({"gaps": ["no identity file", "no git e-mail"]})
        res = self.probe({"kind": "command", "argv": ["fake/json_out.py", gaps, "1"]})
        self.assertEqual((res.state, res.reason), (P.MISSING, "no identity file (+1 more)"))
        gaps = json.dumps({"gaps": [{"code": "unknown-person", "fix": "add the person"}]})
        res = self.probe({"kind": "command", "argv": ["fake/json_out.py", gaps, "1"]})
        self.assertEqual((res.state, res.reason), (P.MISSING, "add the person"))

    def test_command_runs_once(self):
        session = self.session()
        checks = [R.Check(id=f"c{i}", scope="station", step="setup", what="w", effect="e", fix="f", blocks=[],
                          slow=False, person_action=False, probe={"kind": "command", "run": "ok-cmd"},
                          layer="extra", source=self.root / "x.yaml") for i in range(3)]
        with mock.patch.object(P, "run_batch", wraps=P.run_batch) as batch, \
                mock.patch.object(P, "run_command", wraps=P.run_command) as run:
            rows, _ = O.evaluate(session, checks)
        self.assertEqual(batch.call_count, 1)
        self.assertEqual(len(batch.call_args.args[0]), 1, "the one command, sent once")
        self.assertEqual(run.call_count, 0, "the batch ran it, no process of its own")
        self.assertEqual([r.result.state for r in rows], [P.PRESENT] * 3)

    def test_commands_run_in_one_process_with_their_own_answers(self):
        # 6.12.2026: nine probes were nine Pythons; in one process the same answers took half the processor.
        session = self.session()
        argvs = [["fake/exit.py", "0", "first"], ["fake/exit.py", "3", "second"], ["fake/err.py", "1", "oops"]]
        checks = [R.Check(id=f"c{i}", scope="station", step="setup", what="w", effect="e", fix="f", blocks=[],
                          slow=False, person_action=False, probe={"kind": "command", "argv": argv},
                          layer="extra", source=self.root / "x.yaml") for i, argv in enumerate(argvs)]
        ctx = O.make_context(session)
        with mock.patch.object(P, "run_command", wraps=P.run_command) as run:
            P.prefetch(checks, ctx)
        self.assertEqual(run.call_count, 0)
        got = [ctx.commands[tuple(P.command_argv(c, ctx))] for c in checks]
        self.assertEqual([(r.code, r.stdout, r.stderr) for r in got],
                         [(0, "first\n", ""), (3, "second\n", ""), (1, "", "oops\n")])

    def test_a_batch_past_its_time_keeps_the_answers_it_has(self):
        session = self.session()
        argvs = [["fake/exit.py", "0", "quick"], ["fake/sleep.py", "30"], ["fake/exit.py", "0", "never"]]
        checks = [R.Check(id=f"c{i}", scope="station", step="setup", what="w", effect="e", fix="f", blocks=[],
                          slow=False, person_action=False, probe={"kind": "command", "argv": argv},
                          layer="extra", source=self.root / "x.yaml") for i, argv in enumerate(argvs)]
        ctx = O.make_context(session, timeout=3)
        start = time.monotonic()
        P.prefetch(checks, ctx)
        self.assertLess(time.monotonic() - start, 15)
        got = [ctx.commands[tuple(P.command_argv(c, ctx))] for c in checks]
        self.assertEqual((got[0].code, got[0].stdout, got[0].timed_out), (0, "quick\n", False))
        self.assertTrue(got[1].timed_out and got[2].timed_out)
        self.assertTrue(ctx.ran_out_of_time)

    def test_file(self):
        self.assertEqual(self.probe({"kind": "file", "path": "present.txt"}).state, P.PRESENT)
        self.assertEqual(self.probe({"kind": "file", "path": "absent.txt"}).state, P.MISSING)
        self.assertEqual(self.probe({"kind": "file", "path": "present.txt", "min_bytes": 100}).state, P.MISSING)
        self.assertEqual(self.probe({"kind": "file", "path": "{root}/present.txt"}).state, P.PRESENT)
        self.assertEqual(self.probe({"kind": "file", "path": "{company}/data.md"}).state, P.PRESENT)

    def test_glob(self):
        self.assertEqual(self.probe({"kind": "glob", "pattern": "skills/*/SKILL.md", "min": 3}).state, P.PRESENT)
        self.assertEqual(self.probe({"kind": "glob", "pattern": "skills/*/SKILL.md", "min": 4}).state, P.MISSING)
        self.assertEqual(self.probe({"kind": "glob", "pattern": "nothing/*"}).state, P.MISSING)

    def test_record(self):
        write(self.root / "data/m1.md", "---\npomiar: bazowy\nliczby:\n  - proces: outreach\n---\ntext\n")
        write(self.root / "data/m2.yaml", "pomiar: bazowy\nliczby:\n  - proces: other\ntags: [a, b]\n")
        write(self.root / "data/m3.md", "---\npomiar: [unclosed\n---\n")
        where = {"pomiar": "bazowy", "liczby[].proces": "outreach"}
        self.assertEqual(self.probe({"kind": "record", "pattern": "data/*", "where": where}).state, P.PRESENT)
        res = self.probe({"kind": "record", "pattern": "data/*", "where": where, "min": 2})
        self.assertEqual(res.state, P.MISSING)
        self.assertIn("1 unreadable", res.reason)
        self.assertEqual(self.probe({"kind": "record", "pattern": "data/*.yaml",
                                     "where": {"tags": ["b"]}}).state, P.PRESENT)
        self.assertEqual(self.probe({"kind": "record", "pattern": "data/*.yaml",
                                     "where": {"tags": ["c"]}}).state, P.MISSING)

    def test_yaml_value(self):
        contract = "{task_contract}"
        cases = [
            ({"equals": "ACME"}, "id_prefix", P.PRESENT),
            ({"equals": "REPO"}, "id_prefix", P.MISSING),
            ({"not_equals": "REPO"}, "id_prefix", P.PRESENT),
            ({"not_equals": "ACME"}, "id_prefix", P.MISSING),
            ({"not_equals": "REPO"}, "no_such_key", P.MISSING),
            ({"present": True}, "departments.marker", P.PRESENT),
            ({"absent": True}, "template_example_entity", P.PRESENT),
            ({"absent": True}, "id_prefix", P.MISSING),
            ({"nonempty": True}, "owners", P.PRESENT),
            ({"contains": "{person}"}, "owners", P.PRESENT),
            ({"contains": "carol"}, "owners", P.MISSING),
        ]
        for cond, key, state in cases:
            with self.subTest(cond=cond, key=key):
                self.assertEqual(self.probe({"kind": "yaml_value", "path": contract, "key": key, **cond}).state, state)
        write(self.root / "broken.yaml", "a: [unclosed\n")
        self.assertEqual(self.probe({"kind": "yaml_value", "path": "broken.yaml", "key": "a",
                                     "present": True}).state, P.UNKNOWN)
        self.assertEqual(self.probe({"kind": "yaml_value", "path": "nowhere.yaml", "key": "a",
                                     "present": True}).state, P.UNKNOWN)

    def test_person_field(self):
        self.assertEqual(self.probe({"kind": "person_field", "field": "role", "present": True}).state, P.PRESENT)
        self.assertEqual(self.probe({"kind": "person_field", "field": "channels", "nonempty": True}).state,
                         P.PRESENT)
        self.assertEqual(self.probe({"kind": "person_field", "field": "first_name", "present": True}).state, P.MISSING)
        # `unsettled` counts as absent; [] is present but not non-empty
        self.assertEqual(self.probe({"kind": "person_field", "field": "role", "present": True},
                                    person="bob").state, P.MISSING)
        self.assertEqual(self.probe({"kind": "person_field", "field": "channels", "present": True},
                                    person="bob").state, P.PRESENT)
        self.assertEqual(self.probe({"kind": "person_field", "field": "channels", "nonempty": True},
                                    person="bob").state, P.MISSING)
        res = self.probe({"kind": "person_field", "field": "role", "present": True}, person="carol")
        self.assertEqual((res.state, res.reason), (P.MISSING, "no entry for carol"))
        self.assertEqual(self.probe({"kind": "person_field", "field": "role", "present": True},
                                    person=None).state, P.UNKNOWN)

    def test_git_identity(self):
        self.assertEqual(self.probe({"kind": "git_identity"}).state, P.PRESENT)
        git(self.root, "config", "user.email", "someone@else.example")
        res = self.probe({"kind": "git_identity"})
        self.assertEqual(res.state, P.MISSING)
        self.assertIn("someone@else.example", res.reason)
        self.assertEqual(self.probe({"kind": "git_identity"}, person="bob").state, P.MISSING)

    def test_git_hooks(self):
        probe = {"kind": "git_hooks", "hooks": ["pre-commit", "post-commit"]}
        res = self.probe(probe)
        self.assertEqual(res.state, P.MISSING)
        self.assertIn("pre-commit", res.reason)
        hooks = self.root / ".git" / "hooks"
        write(self.root / "tools/hooks/pre-commit", "#!/bin/sh\nexit 0\n", 0o755)
        (hooks / "pre-commit").symlink_to(self.root / "tools/hooks/pre-commit")
        write(hooks / "post-commit", "#!/bin/sh\nexit 0\n", 0o644)
        if EXEC_BIT:
            res = self.probe(probe)
            self.assertEqual((res.state, res.reason), (P.MISSING, "not executable: post-commit"))
        (hooks / "post-commit").chmod(0o755)
        self.assertEqual(self.probe(probe).state, P.PRESENT)

    def hooks_path(self, folder: str, hooks: dict[str, int]) -> None:
        """Point `core.hooksPath` at `folder` and put the given hooks (name -> mode) into `.githooks`."""
        git(self.root, "config", "core.hooksPath", folder)
        for name, mode in hooks.items():
            write(self.root / ".githooks" / name, "#!/bin/sh\nexit 0\n", mode)

    def test_git_hooks_path_with_both_hooks(self):
        # `.git/hooks` stays empty: with `core.hooksPath` set it is the folder git does not look in.
        probe = {"kind": "git_hooks", "hooks": ["pre-commit", "post-commit"]}
        self.hooks_path(".githooks", {"pre-commit": 0o755, "post-commit": 0o755})
        res = self.probe(probe)
        self.assertEqual((res.state, res.reason), (P.PRESENT, ""))
        git(self.root, "config", "core.hooksPath", str(self.root / ".githooks"))
        res = self.probe(probe)
        self.assertEqual((res.state, res.reason), (P.PRESENT, ""))

    def test_git_hooks_path_with_a_hook_lacking(self):
        probe = {"kind": "git_hooks", "hooks": ["pre-commit", "post-commit"]}
        self.hooks_path(".githooks", {"pre-commit": 0o755})
        res = self.probe(probe)
        self.assertEqual((res.state, res.reason),
                         (P.MISSING, "not installed: post-commit (in core.hooksPath .githooks)"))
        git(self.root, "config", "core.hooksPath", ".husky")
        res = self.probe(probe)
        self.assertEqual((res.state, res.reason),
                         (P.MISSING, "not installed: pre-commit, post-commit (in core.hooksPath .husky)"))

    def test_git_hooks_path_with_a_hook_not_executable(self):
        probe = {"kind": "git_hooks", "hooks": ["pre-commit", "post-commit"]}
        self.hooks_path(".githooks", {"pre-commit": 0o755, "post-commit": 0o644})
        real_access = os.access

        def access(path, mode, **kwargs):
            # Where a mode means nothing (Windows) the stand-in plays the file system that honours it.
            if not EXEC_BIT and mode == os.X_OK and Path(path).name == "post-commit":
                return False
            return real_access(path, mode, **kwargs)

        with mock.patch.object(P.os, "access", access):
            res = self.probe(probe)
            self.assertEqual((res.state, res.reason),
                             (P.MISSING, "not executable: post-commit (in core.hooksPath .githooks)"))
            (self.root / ".githooks" / "pre-commit").unlink()
            res = self.probe(probe)
        self.assertEqual((res.state, res.reason), (P.MISSING, "not installed: pre-commit; "
                                                              "not executable: post-commit "
                                                              "(in core.hooksPath .githooks)"))

    def test_skill_links(self):
        res = self.probe({"kind": "skill_links", "dir": ".claude/skills"})
        self.assertEqual(res.state, P.MISSING)
        self.assertIn("5 of 5 skills", res.reason)
        links = self.root / ".claude" / "skills"
        links.mkdir(parents=True)
        for folder in ("skills/alpha", "skills/beta", "skills/gamma", "company/skills/org-x",
                       "departments/SALES/skills/sales-day"):
            (links / Path(folder).name).symlink_to(self.root / folder)
        self.assertEqual(self.probe({"kind": "skill_links", "dir": ".claude/skills"}).state, P.PRESENT)

    def test_mcp_station(self):
        settings = self.root / ".claude" / "settings.local.json"
        write(settings, json.dumps({"enabledMcpjsonServers": ["a"], "disabledMcpjsonServers": ["b"],
                                    "secret": "do-not-show"}))
        self.assertEqual(self.probe({"kind": "mcp_station", "run": "plan-same"}).state, P.PRESENT)
        res = self.probe({"kind": "mcp_station", "run": "plan-diff"})
        self.assertEqual(res.state, P.PERSON)
        self.assertIn("+c", res.reason)
        self.assertNotIn("do-not-show", res.reason)
        res = self.probe({"kind": "mcp_station", "run": "plan-none"})
        self.assertEqual((res.state, res.reason), (P.MISSING, "mcp_servers: the station names nobody"))
        self.assertEqual(self.probe({"kind": "mcp_station", "run": "plan-garbage"}).state, P.UNKNOWN)
        settings.unlink()  # no file: both lists empty
        self.assertEqual(self.probe({"kind": "mcp_station", "run": "plan-same"}).state, P.PERSON)
        write(settings, "{broken")
        self.assertEqual(self.probe({"kind": "mcp_station", "run": "plan-same"}).state, P.UNKNOWN)

    def test_sqlite_fts5(self):
        self.assertIn(self.probe({"kind": "sqlite_fts5"}).state, (P.PRESENT, P.MISSING))
        import sqlite3

        class NoFts:
            def execute(self, sql):
                raise sqlite3.OperationalError("no such module: fts5")

            def close(self):
                pass

        with mock.patch.object(sqlite3, "connect", return_value=NoFts()):
            res = self.probe({"kind": "sqlite_fts5"})
        self.assertEqual(res.state, P.MISSING)
        self.assertIn("FTS5", res.reason)

    def test_env_present(self):
        write(self.root / ".env", "# keys\nexport A_KEY = 'secret-a'\nB_KEY=\nC_KEY=\"\"\nD_KEY=plain # note\n"
                                  "A_KEY_LONGER=x\n")
        for name, state in (("A_KEY", P.PRESENT), ("B_KEY", P.MISSING), ("C_KEY", P.MISSING),
                            ("D_KEY", P.PRESENT), ("E_KEY", P.MISSING)):
            with self.subTest(name=name):
                res = self.probe({"kind": "env_present", "file": ".env", "name": name})
                self.assertEqual(res.state, state)
                self.assertNotIn("secret", res.reason)
                self.assertNotIn("plain", res.reason)
        res = self.probe({"kind": "env_present", "file": "no.env", "name": "A_KEY"})
        self.assertEqual((res.state, res.reason), (P.MISSING, "no file no.env"))

    def test_person_action_turns_missing_into_person(self):
        res = self.probe({"kind": "file", "path": "absent.txt"}, person_action=True)
        self.assertEqual(res.state, P.PERSON)

    def test_department_placeholder(self):
        write(self.root / "departments/SALES/crm.md", "crm\n")
        self.assertEqual(self.probe({"kind": "file", "path": "{department}/crm.md"},
                                    department="departments/SALES").state, P.PRESENT)
        res = self.probe({"kind": "file", "path": "{department}/crm.md"})
        self.assertEqual((res.state, res.reason), (P.UNKNOWN, "no department for this check file"))


# --- 3: statuses from the person's state file -------------------------------------------------------------


class Statuses(Base):
    EXTRA = """\
schema: onboarding-checks/1
checks:
""" + "".join(f"""\
  - id: m{i}
    scope: organization
    step: onboarding:marks
    what: "Mark {i}."
    effect: "Effect {i}."
    fix: "Fix {i}."
    probe: {{kind: file, path: m{i}.txt}}
""" for i in range(1, 8))

    def test_marks_and_current(self):
        extra = write(self.root / "extra.yaml", self.EXTRA)
        today = date.today()
        write(self.root / "m7.txt", "present\n")
        self.write_run("run.yaml", "2026-10-13T10:00:00+02:00", {
            "m1": {"mark": "skipped", "at": "2026-10-13", "reason": "later"},
            "m2": {"mark": "declined", "at": "2026-10-13", "reason": "no"},
            "m3": {"mark": "dont_know", "at": "2026-10-13"},
            "m4": {"mark": "deferred", "at": "2026-10-13", "until": str(today + timedelta(days=5))},
            "m5": {"mark": "deferred", "at": "2026-10-01", "until": str(today - timedelta(days=1))},
            "m7": {"mark": "declined", "at": "2026-10-13"},
        }, current="m6")
        code, data = self.run_json("status", "--extra-checks", str(extra))
        self.assertEqual(code, 0)
        got = {i: c["status"] for i, c in self.by_id(data).items() if i.startswith("m")}
        self.assertEqual(got, {"m1": "skipped", "m2": "declined", "m3": "dont_know", "m4": "deferred",
                               "m5": "waiting", "m6": "in_progress", "m7": "done"})
        self.assertEqual(self.by_id(data)["m2"]["mark"]["reason"], "no")
        self.assertEqual(data["summary"]["by_step"]["onboarding:marks"],
                         {"done": 1, "waiting": 1, "in_progress": 1, "skipped": 1, "declined": 1, "dont_know": 1,
                          "deferred": 1})

    def test_newest_run_wins_with_a_warning(self):
        extra = write(self.root / "extra.yaml", self.EXTRA)
        self.write_run("old.yaml", "2026-10-01T10:00:00+02:00", {"m1": {"mark": "declined", "at": "2026-10-01"}})
        self.write_run("new.yaml", "2026-10-12T10:00:00+02:00", {"m1": {"mark": "skipped", "at": "2026-10-12"}})
        code, data = self.run_json("status", "--extra-checks", str(extra))
        self.assertEqual(self.by_id(data)["m1"]["status"], "skipped")
        self.assertTrue(any("2 live onboarding runs" in w for w in data["warnings"]))
        self.assertEqual(data["run_file"], "state/sa-onboarding/ala/new.yaml")

    STATION = """\
schema: onboarding-checks/1
checks:
""" + "".join(f"""\
  - id: {cid}
    scope: {scope}
    step: setup
    what: "Check {cid}."
    effect: "Effect {cid}."
    fix: "Fix {cid}."
    probe: {{kind: file, path: {cid}.txt}}
""" for cid, scope in (("s1", "station"), ("s2", "station"), ("s3", "station"), ("o1", "organization"),
                       ("p1", "person")))

    def station_marks(self) -> dict:
        extra = write(self.root / "extra.yaml", self.STATION)
        self.write_run("run.yaml", "2026-10-13", {
            "s1": {"mark": "declined", "at": "2026-10-13", "station": "mac-ala"},
            "s2": {"mark": "declined", "at": "2026-10-13", "station": "other-mac"},
            "s3": {"mark": "declined", "at": "2026-10-13"},
            "o1": {"mark": "declined", "at": "2026-10-13"},
            "p1": {"mark": "skipped", "at": "2026-10-13", "station": "other-mac"},
        })
        code, data = self.run_json("status", "--extra-checks", str(extra))
        self.assertEqual(code, 0)
        return {i: (c["status"], c["mark_ignored"]) for i, c in self.by_id(data).items() if i in
                ("s1", "s2", "s3", "o1", "p1")}

    def test_station_marks_hold_only_on_their_station(self):
        got = self.station_marks()
        self.assertEqual(got["s1"], ("declined", None))
        self.assertEqual(got["s2"][0], "waiting")
        self.assertIn("written on station `other-mac`, this is `mac-ala`", got["s2"][1])
        self.assertEqual(got["s3"][0], "waiting")
        self.assertIn("names no station", got["s3"][1])
        self.assertEqual(got["o1"], ("declined", None))      # organization and person marks hold everywhere
        self.assertEqual(got["p1"], ("skipped", None))
        os.environ["STATION_NAME"] = "other-mac"               # the variable names the station before the file
        got = self.station_marks()
        self.assertEqual(got["s2"], ("declined", None))
        self.assertEqual(got["s1"][0], "waiting")
        code, out, _ = self.run_cli("status", "--extra-checks", str(self.root / "extra.yaml"))
        self.assertIn("station: other-mac", out)
        self.assertIn("mark ignored: the mark was written on station `mac-ala`", out)

    def test_unnamed_station_ignores_station_marks(self):
        write(self.root / "CLAUDE.local.md", "person: ala\n")
        got = self.station_marks()
        for cid in ("s1", "s2", "s3"):
            self.assertEqual(got[cid][0], "waiting")
            self.assertIn("this station has no name", got[cid][1])
        self.assertEqual(got["o1"], ("declined", None))

    def test_marks_never_unblock(self):
        for status in O.STATUSES:
            self.assertEqual(O.unblocks(status), status == "done")
        self.write_run("run.yaml", "2026-10-13", {"st-missing": {"mark": "declined", "at": "2026-10-13",
                                                                 "station": "mac-ala"}})
        code, data = self.run_json("require", "alpha")
        self.assertEqual(data["checks"][0]["status"], "declined")
        self.assertEqual(code, 1)

    def test_next_order(self):
        code, data = self.run_json("next")
        self.assertEqual((code, data["next"]["id"]), (0, "org-bg"))            # the person first, then settings
        code, data = self.run_json("next", "--scope", "organization")
        self.assertEqual(data["next"]["id"], "org-bg")
        self.write_run("run.yaml", "2026-10-13", {}, current="org-bg")
        code, data = self.run_json("next")
        self.assertEqual(data["next"]["id"], "org-bg")                         # the run's current step first
        write(self.root / "absent.txt", "x")
        write(self.root / "nope.txt", "x")
        write(self.root / "departments/SALES/crm.md", "x")
        code, out, _ = self.run_cli("next")
        self.assertEqual(code, 1)
        self.assertIn("nothing left", out)

    def test_a_box_comes_after_the_foundation_and_the_company(self):
        # A box's check of the person or the station waits behind the organisation's blocks, as Step 5 of the
        # skill says; ordered by scope alone, the box's station checks came before the company's blocks (the
        # clean station's trial, 23.10.2026).
        write(self.root / "absent.txt", "x")
        code, data = self.run_json("next")
        self.assertEqual(data["next"]["id"], "org-bg")                         # not the box's `sales-crm`
        write(self.root / "nope.txt", "x")
        code, data = self.run_json("next")
        self.assertEqual(data["next"]["id"], "sales-crm")
        code, data = self.run_json("status")
        ids = [c["id"] for c in data["checks"]]
        self.assertLess(ids.index("org-bg"), ids.index("sales-crm"))


# --- 4, 5, 10: what is shown ----------------------------------------------------------------------------------


class Selection(Base):
    def test_departments_follow_the_person(self):
        code, data = self.run_json("status")
        ids = set(self.by_id(data))
        self.assertIn("sales-crm", ids)
        self.assertNotIn("ops-runbook", ids)
        self.assertEqual(data["hidden"], ["ops-runbook"])
        self.assertEqual(self.by_id(data)["sales-crm"]["layer"], "department:SALES")
        code, data = self.run_json("status", "--all-departments")
        self.assertTrue({"sales-crm", "ops-runbook"} <= set(self.by_id(data)))
        code, data = self.run_json("status", "--person", "bob")      # departments `unsettled`: none shown
        self.assertFalse({"sales-crm", "ops-runbook"} & set(self.by_id(data)))
        code, out, _ = self.run_cli("status", "--person", "bob")
        self.assertIn("the person's departments are not set", out)

    def test_only_onboarding_folder_files(self):
        _, data = self.run_json("status", "--all-departments")
        layers = {c["layer"] for c in data["checks"]}
        self.assertEqual(layers, {"foundation", "company", "department:SALES", "department:OPS"})
        self.assertEqual(self.by_id(data)["co-data"]["status"], "done")

    def test_scope(self):
        code, data = self.run_json("status", "--scope", "station")
        self.assertEqual({c["scope"] for c in data["checks"]}, {"station"})
        code, data = self.run_json("gaps", "--scope", "person", "--scope", "organization")
        self.assertEqual({c["scope"] for c in data["checks"]}, {"person", "organization"})

    def test_slow_only_with_full(self):
        code, data = self.run_json("status")
        self.assertNotIn("st-slow", self.by_id(data))
        self.assertEqual(data["not_run"], ["st-slow"])
        code, data = self.run_json("status", "--full")
        self.assertEqual(self.by_id(data)["st-slow"]["status"], "done")

    def test_gaps(self):
        code, out, _ = self.run_cli("gaps")
        self.assertEqual(code, 1)
        self.assertLess(out.index("onboarding:people"), out.index("setup"))   # the conversation before the settings
        self.assertLess(out.index("onboarding:people"), out.index("box:SALES"))
        self.assertIn("st-missing — missing: no file absent.txt", out)
        for name in ("absent.txt", "nope.txt", "departments/SALES/crm.md"):
            write(self.root / name, "x")
        code, out, _ = self.run_cli("gaps")
        self.assertEqual(code, 0)
        self.assertIn("no gaps", out)

    def test_options_before_the_command(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = O.main(["--root", str(self.root), "--config", str(self.config), "--json", "status",
                           "--scope", "station"])
        self.assertEqual(code, 0)
        self.assertEqual({c["scope"] for c in json.loads(out.getvalue())["checks"]}, {"station"})


# --- 6: report and require --------------------------------------------------------------------------------


class Report(Base):
    def test_report(self):
        code, out, _ = self.run_cli("report")
        self.assertEqual(code, 1)
        self.assertLess(out.index("may switch on"), out.index("blocked"))
        self.assertLess(out.index("blocked"), out.index("background"))
        self.assertIn("1 of 5 skills in the repository are named in no check's `blocks`", out)
        code, data = self.run_json("report")
        self.assertEqual([m["skill"] for m in data["may"]], ["beta", "org-x"])
        blocked = {b["skill"]: [c["id"] for c in b["checks"]] for b in data["blocked"]}
        self.assertEqual(blocked, {"alpha": ["st-missing"], "sales-day": ["sales-crm"]})
        self.assertEqual([c["id"] for c in data["background"]], ["org-bg"])
        self.assertEqual((data["unlisted_skills"], data["unlisted_skill_names"]), (1, ["gamma"]))

    def test_report_names_unchecked_blockers(self):
        code, data = self.run_json("report", "--scope", "person")
        self.assertEqual(data["may"], [{"skill": "beta", "not_run": []}])
        self.assertEqual([b["skill"] for b in data["blocked"]], ["sales-day"])

    def test_require(self):
        code, out, _ = self.run_cli("require", "beta")
        self.assertEqual(code, 0)
        self.assertIn("may start", out)
        code, out, _ = self.run_cli("require", "alpha")
        self.assertEqual(code, 1)
        self.assertIn("st-missing", out)
        self.assertIn("Alpha has no data.", out)
        self.assertNotIn("st-present", out)
        code, _, _ = self.run_cli("require", "gamma")
        self.assertEqual(code, 0)
        # a department's skill is checked whatever the person's departments
        code, out, _ = self.run_cli("require", "sales-day", "--person", "bob")
        self.assertEqual(code, 1)
        self.assertIn("sales-crm", out)


# --- 7: the hook ------------------------------------------------------------------------------------------


class Hook(Base):
    def hook(self, event) -> tuple[int, str]:
        stdin = event if isinstance(event, str) else json.dumps(event)
        code, out, _ = self.run_cli("hook", stdin=stdin)
        return code, out

    def test_blocked_skill_gets_context(self):
        code, out = self.hook({"hook_event_name": "PostToolUse", "tool_name": "Skill",
                               "tool_input": {"skill": "alpha"}, "cwd": str(self.root)})
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["hookSpecificOutput"]["hookEventName"], "PostToolUse")
        context = data["hookSpecificOutput"]["additionalContext"]
        self.assertIn("`alpha` may not start", context)
        self.assertIn("st-missing", context)

    def test_free_skill_is_silent(self):
        self.assertEqual(self.hook({"hook_event_name": "PostToolUse", "tool_name": "Skill",
                                    "tool_input": {"skill": "beta"}}), (0, ""))
        self.assertEqual(self.hook({"hook_event_name": "PostToolUse", "tool_name": "Skill",
                                    "tool_input": {"skill": "ss:cfo"}}), (0, ""))
        self.assertEqual(self.hook({"hook_event_name": "PostToolUse", "tool_name": "Bash",
                                    "tool_input": {"command": "ls"}}), (0, ""))

    def test_broken_input_is_silent(self):
        self.assertEqual(self.hook("{not json"), (0, ""))
        self.assertEqual(self.hook("[1, 2]"), (0, ""))
        self.config.write_text("schema: wrong\n", encoding="utf-8")
        self.assertEqual(self.hook({"hook_event_name": "PostToolUse", "tool_name": "Skill",
                                    "tool_input": {"skill": "alpha"}}), (0, ""))

    def test_prompt_and_read(self):
        code, out = self.hook({"hook_event_name": "UserPromptSubmit", "prompt": "/alpha go"})
        self.assertIn("additionalContext", out)
        code, out = self.hook({"hook_event_name": "PostToolUse", "tool_name": "Read",
                               "tool_input": {"file_path": str(self.root / "skills/alpha/SKILL.md")}})
        self.assertIn("`alpha` may not start", out)
        code, out = self.hook({"hook_event_name": "PostToolUse", "tool_name": "Read",
                               "tool_input": {"file_path": str(self.root / "present.txt")}})
        self.assertEqual(out, "")

    def test_skill_name(self):
        self.assertEqual(O.hook_skill({"hook_event_name": "PreToolUse", "tool_name": "Skill",
                                       "tool_input": {"skill": "alpha"}}), "alpha")
        self.assertIsNone(O.hook_skill({"hook_event_name": "UserPromptSubmit", "prompt": "/ss:cfo now"}))

    SKILL = {"hook_event_name": "PostToolUse", "tool_name": "Skill"}

    def test_skill_no_check_names_ends_before_the_layout_skills_people_and_probes(self):
        with mock.patch.object(R, "load_layout", wraps=R.load_layout) as layout, \
                mock.patch.object(R, "discover_skills", wraps=R.discover_skills) as skills, \
                mock.patch.object(R, "people_entry", wraps=R.people_entry) as people, \
                mock.patch.object(O, "evaluate", wraps=O.evaluate) as evaluate:
            for event in ({**self.SKILL, "tool_input": {"skill": "gamma"}},
                          {"hook_event_name": "UserPromptSubmit", "prompt": "/gamma now"},
                          {"hook_event_name": "PostToolUse", "tool_name": "Read",
                           "tool_input": {"file_path": str(self.root / "skills/gamma/SKILL.md")}}):
                with self.subTest(event=event["hook_event_name"]):
                    self.assertEqual(self.hook(event), (0, ""))
        for fn in (layout, skills, people, evaluate):
            fn.assert_not_called()

    def test_named_skill_runs_only_the_checks_that_block_it(self):
        with mock.patch.object(R, "discover_skills", wraps=R.discover_skills) as skills, \
                mock.patch.object(O, "evaluate", wraps=O.evaluate) as evaluate:
            code, out = self.hook({**self.SKILL, "tool_input": {"skill": "alpha"}})
        self.assertIn("`alpha` may not start", out)
        self.assertEqual([c.id for c in evaluate.call_args.args[1]], ["st-present", "st-missing"])
        skills.assert_not_called()                           # no `skill_links` probe blocks alpha

    def test_slow_blocking_checks_are_left_out_and_skill_links_reads_the_skills(self):
        extra = write(self.root / "extra.yaml", "schema: onboarding-checks/1\nchecks:\n" + "".join(f"""\
  - id: {cid}
    scope: station
    step: setup
    what: "w"
    effect: "e"
    fix: "f"
    blocks: [gamma]
{extra_line}    probe: {probe}
""" for cid, extra_line, probe in (
            ("slow-one", "    slow: true\n", '{kind: command, argv: [fake/sleep.py, "5"]}'),
            ("links", "", "{kind: skill_links, dir: .claude/skills}"))))
        with mock.patch.object(R, "discover_skills", wraps=R.discover_skills) as skills:
            started = time.monotonic()
            code, out, _ = self.run_cli("hook", "--extra-checks", str(extra),
                                        stdin=json.dumps({**self.SKILL, "tool_input": {"skill": "gamma"}}))
        self.assertLess(time.monotonic() - started, 4)       # the slow probe did not run
        self.assertIn("links (waiting, missing: 5 of 5 skills have no entry", out)
        self.assertNotIn("slow-one", out)
        skills.assert_called_once()

    def test_in_the_cloud_station_checks_do_not_refuse(self):
        event = {**self.SKILL, "tool_input": {"skill": "alpha"}}
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_REMOTE": "true"}):
            self.assertEqual(self.hook(event), (0, ""))       # alpha is blocked by station checks only
        self.assertIn("`alpha` may not start", self.hook(event)[1])

    def test_a_marked_gap_still_refuses(self):
        self.write_run("run.yaml", "2026-10-13", {
            "st-missing": {"mark": "declined", "at": "2026-10-13", "station": "mac-ala", "reason": "later"}})
        code, out = self.hook({**self.SKILL, "tool_input": {"skill": "alpha"}})
        self.assertEqual(code, 0)
        self.assertIn("`alpha` may not start", out)
        self.assertIn("st-missing (declined, missing: no file absent.txt)", out)
        write(self.root / "absent.txt", "x")                 # only the thing in place lifts it
        self.assertEqual(self.hook({**self.SKILL, "tool_input": {"skill": "alpha"}}), (0, ""))

    def test_the_first_question_reads_wider_than_the_layers(self):
        config = R.load_config(self.root, self.config)
        # a folder under the department root without `box.yaml` is no department, but its file is read
        write(self.root / "departments/DRAFT/onboarding/x.yaml", "schema: onboarding-checks/1\nchecks:\n"
              "  - {id: draft, scope: station, step: setup, what: w, effect: e, fix: f, blocks: [gamma],\n"
              "     probe: {kind: file, path: nowhere.txt}}\n")
        self.assertTrue(R.may_block(config, [], "gamma"))
        self.assertEqual(self.hook({**self.SKILL, "tool_input": {"skill": "gamma"}}), (0, ""))   # the layout decides
        self.assertTrue(R.may_block(config, [], "sales-day"))                                 # a department's file
        self.assertTrue(R.may_block(config, [], "org-x"))                                     # the company's file
        self.assertFalse(R.may_block(config, [], "beta-nothing"))
        write(self.root / "departments/OPS/onboarding/broken.yaml", "checks: [unclosed\n")
        self.assertTrue(R.may_block(config, [], "beta-nothing"))                              # unreadable: full reading
        self.assertEqual(self.hook({**self.SKILL, "tool_input": {"skill": "beta-nothing"}}), (0, ""))


# --- 11: the session hook and the skip of setup -----------------------------------------------------------


class SessionBase(Base):
    SID = "11111111-aaaa-4bbb-8ccc-000000000001"

    def event(self, name: str = "SessionStart", sid: str | None = None, **extra) -> dict:
        event = {"hook_event_name": name, "session_id": sid or self.SID, "cwd": str(self.root)}
        if name == "SessionStart":
            event["source"] = "startup"
        event.update(extra)
        return event

    def session_hook(self, event, *argv: str) -> tuple[int, str | None]:
        """(exit code, the context the agent gets — None when the hook says nothing)."""
        stdin = event if isinstance(event, str) else json.dumps(event)
        code, out, _ = self.run_cli("session", *argv, stdin=stdin)
        if not out.strip():
            return code, None
        data = json.loads(out)
        self.assertEqual(data["hookSpecificOutput"]["hookEventName"], event["hook_event_name"])
        return code, data["hookSpecificOutput"]["additionalContext"]

    def start(self, *argv: str, **extra) -> str | None:
        code, text = self.session_hook(self.event(**extra), *argv)
        self.assertEqual(code, 0)
        return text

    def prompt(self, prompt: str, *argv: str, sid: str | None = None) -> str | None:
        code, text = self.session_hook(self.event("UserPromptSubmit", sid=sid, prompt=prompt), *argv)
        self.assertEqual(code, 0)
        return text

    def station_file(self, name: str) -> dict:
        return json.loads((self.root / "station" / name).read_text(encoding="utf-8"))["sessions"]

    def ledger_entries(self) -> list:
        path = self.root / "ledger-in.yaml"
        if not path.exists():
            return []
        import yaml
        return [d for d in yaml.safe_load_all(path.read_text(encoding="utf-8")) if d]

    def fill_setup(self):
        write(self.root / "absent.txt", "x")

    def fill_everything(self):
        for name in ("absent.txt", "nope.txt", "departments/SALES/crm.md"):
            write(self.root / name, "x")


class SessionStartMessages(SessionBase):
    def test_missing_setup_blocks(self):
        text = self.start()
        self.assertIn("**Onboarding — setup first.**", text)
        self.assertIn("- `st-missing`: Another file is there. Breaks: Alpha has no data.", text)
        self.assertIn("`/sa-onboarding-setup`", text)
        self.assertIn(f"skip-session --session {self.SID}", text)
        self.assertNotIn("box `SALES`", text)               # the block stands alone
        self.assertNotIn("st-present", text)

    def test_resume_and_compaction_block_too(self):
        for source in ("resume", "compact", "clear"):
            with self.subTest(source=source):
                self.assertIn("setup first", self.start(source=source))

    def test_only_blocks_and_boxes_suggest(self):
        self.fill_setup()
        text = self.start()
        self.assertIn("**Onboarding — gaps to fill.**", text)
        self.assertNotIn("setup first", text)
        self.assertIn("- block `people` — gaps: 1", text)
        self.assertIn("- box `SALES` — gaps: 1 (`/sa-onboarding SALES`)", text)
        self.assertLess(text.index("block `people`"), text.index("box `SALES`"))
        self.assertIn("do not hold up the work", text)

    def test_departments_follow_the_person(self):
        self.fill_setup()
        self.assertNotIn("OPS", self.start())                # ala works in SALES only
        people = (self.root / "company/people.yaml").read_text(encoding="utf-8")
        write(self.root / "company/people.yaml", people.replace("departments: [SALES]", "departments: [SALES, OPS]"))
        self.assertIn("- box `OPS` — gaps: 1", self.start())

    def test_marks_leave_the_list_and_are_counted(self):
        self.write_run("run.yaml", "2026-10-13", {
            "st-missing": {"mark": "declined", "at": "2026-10-13", "station": "mac-ala"},
            "org-bg": {"mark": "skipped", "at": "2026-10-13"},
        })
        text = self.start()
        self.assertNotIn("setup first", text)                # the one setup gap is marked
        self.assertNotIn("block `people`", text)
        self.assertIn("- box `SALES` — gaps: 1", text)
        self.assertIn("not shown: 2.", text)

    def test_nothing_missing_is_silent(self):
        self.fill_everything()
        self.assertIsNone(self.start())
        self.assertEqual(self.station_file("cache.json")[self.SID]["setup"], 0)

    def test_at_most_max_lines(self):
        extra = write(self.root / "many.yaml", "schema: onboarding-checks/1\nchecks:\n" + "".join(f"""\
  - id: many-{i}
    scope: station
    step: setup
    what: "Thing {i}."
    effect: "Effect {i}."
    fix: "Fix {i}."
    probe: {{kind: file, path: many-{i}.txt}}
""" for i in range(10)))
        text = self.start("--extra-checks", str(extra))
        self.assertEqual(sum(1 for line in text.splitlines() if line.startswith("- `")), 8)
        self.assertIn("- and 3 more", text)

    def test_own_texts(self):
        self.config.write_text(config_text(session=session_section(extra=textwrap.dedent("""\
              messages:
                item_setup: "* {id} — {effect}"
                block: "Najpierw setup ({count}):\\n{items}\\nKomenda: tools/py {script} skip-session --session {session}"
            """))), encoding="utf-8")
        text = self.start()
        self.assertTrue(text.startswith("Najpierw setup (1):\n* st-missing — Alpha has no data."), text)
        self.assertIn(f"skip-session --session {self.SID}", text)


class StationMemory(SessionBase):
    """The hooks remember the probes' answers for the station (6.12.2026: the session hook ran every probe at
    every start, 5 s of processor, past its budget)."""

    def test_a_second_start_runs_no_probe_and_says_the_same(self):
        first = self.start()
        with mock.patch.object(P, "evaluate", wraps=P.evaluate) as probed, \
                mock.patch.object(P, "run_batch", wraps=P.run_batch) as batch:
            second = self.start(sid="11111111-aaaa-4bbb-8ccc-000000000002")
        self.assertEqual(second, first.replace(self.SID, "11111111-aaaa-4bbb-8ccc-000000000002"))
        self.assertEqual((probed.call_count, batch.call_count), (0, 0))

    def test_a_file_a_check_names_changes_the_answer_at_once(self):
        self.assertIn("setup first", self.start())
        self.fill_setup()
        self.assertNotIn("setup first", self.start())

    def test_answers_past_their_time_are_asked_again(self):
        self.start()
        later = time.time() + 61 * 60
        with mock.patch.object(O.time, "time", return_value=later), \
                mock.patch.object(P, "evaluate", wraps=P.evaluate) as probed:
            self.start()
        self.assertGreater(probed.call_count, 0)

    def test_switched_off_it_keeps_nothing(self):
        write(self.config, config_text(session=session_section(extra="station_cache_minutes: 0\n")))
        self.start()
        self.assertFalse((self.root / "agent-state" / O.MEMORY_FILE).exists())

    def test_worktrees_of_one_commit_share_the_answers(self):
        # The desktop app opens every conversation in a fresh worktree: a memory per checkout never helped.
        write(self.root / ".gitignore", "CLAUDE.local.md\nstation/\nagent-state/\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "fixture")
        trees = [self.root / ".wt" / name for name in ("one", "two")]
        for tree in trees:
            git(self.root, "worktree", "add", "-q", "--detach", str(tree))

        def start_in(tree: Path) -> None:
            event = json.dumps(self.event(cwd=str(tree)))
            with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(sys, "stdin", io.StringIO(event)):
                O.main(["session", "--root", str(tree), "--config", str(tree / "onboarding.yaml")])

        start_in(trees[0])
        with mock.patch.object(P, "evaluate", wraps=P.evaluate) as probed:
            start_in(trees[1])
        self.assertEqual(probed.call_count, 0)


class SessionSilence(SessionBase):
    def assert_silent(self, event, *argv: str):
        self.assertEqual(self.session_hook(event, *argv), (0, None))

    def test_subagents_roles_and_the_cloud_are_not_counted(self):
        with mock.patch.object(O, "evaluate") as evaluate:
            self.assert_silent(self.event(agent_type="helper"))
            self.assert_silent(self.event("UserPromptSubmit", prompt="hello", agent_type="helper"))
            os.environ["CLAUDE_CODE_REMOTE"] = "true"
            self.assert_silent(self.event())
            self.assert_silent(self.event("UserPromptSubmit", prompt="hello"))
        evaluate.assert_not_called()
        self.assertFalse((self.root / "station").exists())

    def test_time_limit_is_silent(self):
        self.config.write_text(config_text(hook_timeout=0.5), encoding="utf-8")
        quick = write(self.root / "quick.yaml", "schema: onboarding-checks/1\nchecks:\n" + textwrap.indent(
            CheckConfig.ENTRY + "  probe: {kind: command, argv: [fake/sleep.py, \"0.05\"]}\n", "  "))
        self.assertIn("setup first", self.start("--extra-checks", str(quick)))     # within the limit: speaks
        slow = write(self.root / "slow.yaml", quick.read_text(encoding="utf-8").replace('"0.05"', '"5"'))
        self.assert_silent(self.event(), "--extra-checks", str(slow))
        self.assert_silent(self.event("UserPromptSubmit", prompt="hello", sid="fresh-session"),
                           "--extra-checks", str(slow))

    def test_broken_configuration_and_input_are_silent(self):
        self.assert_silent("{not json")
        self.assert_silent("[1, 2]")
        self.assert_silent(self.event("PostToolUse", tool_name="Skill", tool_input={"skill": "alpha"}))
        self.config.write_text(config_text(session=session_section().replace("max_lines: 8", "max_lines: 0")),
                               encoding="utf-8")
        self.assert_silent(self.event())
        self.config.write_text(config_text(session=""), encoding="utf-8")        # no session section
        self.assert_silent(self.event())
        self.config.write_text("schema: wrong\n", encoding="utf-8")
        self.assert_silent(self.event())

    def test_an_exception_is_silent(self):
        with mock.patch.object(O, "session_gaps", side_effect=RuntimeError("boom")):
            self.assert_silent(self.event())
            self.assert_silent(self.event("UserPromptSubmit", prompt="hello"))
        code, _, _ = self.run_cli("session", "--no-such-option", stdin="{}")
        self.assertEqual(code, 0)


class SessionPrompt(SessionBase):
    REMINDER = "Onboarding: setup still unfinished (gaps: 1)"

    def test_reminder_while_setup_is_unfinished(self):
        self.start()
        with mock.patch.object(O, "evaluate", wraps=O.evaluate) as evaluate:
            text = self.prompt("let us work")
        evaluate.assert_not_called()                          # the session start's count, from the cache
        self.assertTrue(text.startswith(self.REMINDER), text)
        self.assertEqual(len(text.splitlines()), 1)
        self.assertIn(self.REMINDER, self.prompt("/alpha go"))

    def test_silent_when_the_prompt_opens_setup(self):
        self.start()
        for prompt in ("/sa-onboarding-setup", "  /sa-onboarding-setup now", "/setup", "/setup please"):
            with self.subTest(prompt=prompt):
                self.assertIsNone(self.prompt(prompt))
        self.assertIsNotNone(self.prompt("/setup-other"))

    def test_stale_cache_counts_setup_again(self):
        self.start()
        cache = self.root / "station" / "cache.json"
        data = json.loads(cache.read_text(encoding="utf-8"))
        old = (datetime.now().astimezone() - timedelta(minutes=11)).isoformat(timespec="seconds")
        data["sessions"][self.SID]["at"] = old
        cache.write_text(json.dumps(data), encoding="utf-8")
        self.fill_setup()
        with mock.patch.object(O, "evaluate", wraps=O.evaluate) as evaluate:
            self.assertIsNone(self.prompt("next"))
        checks = evaluate.call_args.args[1]
        self.assertEqual({c.step for c in checks}, {"setup"})          # only the setup checks run
        entry = self.station_file("cache.json")[self.SID]
        self.assertEqual(entry["setup"], 0)
        self.assertNotEqual(entry["at"], old)
        self.assertEqual(entry["boxes"], 1)                            # the start's other counts are kept

    def test_no_cache_counts_and_nothing_missing_is_silent(self):
        self.assertIn(self.REMINDER, self.prompt("first", sid="never-started"))
        self.fill_setup()
        self.assertIsNone(self.prompt("first", sid="another-one"))     # block and box gaps: no reminder


class SkipSession(SessionBase):
    def skip(self, *argv: str) -> tuple[int, str, str]:
        return self.run_cli("skip-session", *argv)

    def test_skip_holds_for_the_session_and_compaction(self):
        code, out, err = self.skip("--session", self.SID, "--reason", "a demo   today,\nnot now")
        self.assertEqual(code, 0, err)
        self.assertIn(f"setup skipped for session {self.SID} — written to station/skips.json", out)
        self.assertIn("ledger: EV-test-1", out)
        entry = self.station_file("skips.json")[self.SID]
        self.assertEqual((entry["person"], entry["setup_gaps"], entry["reason"]), ("ala", 1, "a demo today, not now"))
        self.assertEqual(self.ledger_entries(), [{"typ": "decyzja", "encja": ".", "przez": "ala",
                                                  "co": f"skip of setup in {self.SID} (gaps: 1); "
                                                        "reason: a demo today, not now"}])
        text = self.start(source="compact")
        self.assertTrue(text.startswith("Onboarding: setup skipped in this session on the person's word (gaps: 1)"),
                        text)
        self.assertNotIn("st-missing", text)
        self.assertIsNone(self.prompt("go on"))
        other = "22222222-aaaa-4bbb-8ccc-000000000002"
        self.assertIn("setup first", self.start(sid=other))             # the next session blocks again
        self.assertIn("setup still unfinished", self.prompt("go on", sid=other))

    def test_second_skip_writes_nothing(self):
        self.skip("--session", self.SID)
        code, out, _ = self.skip("--session", self.SID, "--reason", "again")
        self.assertEqual(code, 0)
        self.assertIn("already skipped", out)
        self.assertEqual(len(self.ledger_entries()), 1)

    def test_session_from_the_environment_and_unset_reason(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "env-session"
        code, data = self.run_json("skip-session")
        self.assertEqual((code, data["session"], data["ledger"]["written"]), (0, "env-session", True))
        self.assertIn("reason: unsettled", self.ledger_entries()[0]["co"])

    def test_without_ledger_no_entry(self):
        self.config.write_text(config_text(session=session_section(ledger="")), encoding="utf-8")
        code, out, _ = self.skip("--session", self.SID)
        self.assertEqual(code, 0)
        self.assertIn("ledger: no ledger command in the configuration — no entry written", out)
        self.assertEqual(self.ledger_entries(), [])
        self.assertIn(self.SID, self.station_file("skips.json"))

    def test_failed_ledger_keeps_the_skip(self):
        self.config.write_text(config_text(session=session_section(
            ledger=LEDGER.replace('[fake/ledger.py, "0"]', '[fake/ledger.py, "1"]'))), encoding="utf-8")
        code, out, _ = self.skip("--session", self.SID)
        self.assertEqual(code, 1)
        self.assertIn("ledger: the ledger command failed (exit 1): ledger refused the entry", out)
        self.assertIn(self.SID, self.station_file("skips.json"))
        self.assertIn("skipped in this session", self.start())

    def test_refusals(self):
        code, _, err = self.skip()
        self.assertEqual(code, 2)
        self.assertIn("no session id", err)
        self.config.write_text(config_text(session=""), encoding="utf-8")
        code, _, err = self.skip("--session", self.SID)
        self.assertEqual(code, 2)
        self.assertIn("no `session` section", err)

    def test_old_entries_are_dropped(self):
        old = (datetime.now().astimezone() - timedelta(days=31)).isoformat(timespec="seconds")
        write(self.root / "station/skips.json", json.dumps({"version": 1, "sessions": {"old": {"at": old}}}))
        self.skip("--session", self.SID)
        self.assertEqual(set(self.station_file("skips.json")), {self.SID})

    def test_a_stale_lock_is_taken_over_and_a_held_one_refuses(self):
        lock = write(self.root / "station/skips.json.lock", "")
        os.utime(lock, (time.time() - 60, time.time() - 60))
        code, _, _ = self.skip("--session", self.SID)
        self.assertEqual(code, 0)
        self.assertFalse(lock.exists())
        write(lock, "")
        with mock.patch.object(O, "LOCK_WAIT_SECONDS", 0.1):
            code, _, err = self.skip("--session", "another")
        self.assertEqual(code, 2)
        self.assertIn("is held", err)


# --- 8: check-config --------------------------------------------------------------------------------------


class CheckConfig(Base):
    def test_clean(self):
        code, out, _ = self.run_cli("check-config")
        self.assertEqual(code, 0, out)
        self.assertIn("ok — 9 check(s) in 4 file(s)", out)

    def test_duplicate_id_across_layers(self):
        write(self.root / "company/onboarding/20-dup.yaml", FOUNDATION.split("  - id: st-missing")[0])
        code, out, _ = self.run_cli("check-config")
        self.assertEqual(code, 1)
        self.assertIn("company/onboarding/20-dup.yaml: check `st-present`: id already used in foundation.yaml", out)
        code, _, err = self.run_cli("status")
        self.assertEqual(code, 2)
        self.assertIn("already used", err)

    def broken(self, entry: str) -> str:
        write(self.root / "bad.yaml", "schema: onboarding-checks/1\nchecks:\n" + textwrap.indent(entry, "  "))
        code, out, _ = self.run_cli("check-config", "--extra-checks", str(self.root / "bad.yaml"))
        self.assertEqual(code, 1, out)
        return out

    ENTRY = """\
- id: bad-one
  scope: station
  step: setup
  what: "w"
  effect: "e"
  fix: "f"
"""

    def test_unknown_skill(self):
        out = self.broken(self.ENTRY + "  blocks: [no-such-skill]\n  probe: {kind: sqlite_fts5}\n")
        self.assertIn("`blocks` names `no-such-skill`", out)

    def test_unknown_kind(self):
        out = self.broken(self.ENTRY + "  probe: {kind: teleport}\n")
        self.assertIn("probe kind `teleport` is unknown", out)

    def test_unknown_command(self):
        out = self.broken(self.ENTRY + "  probe: {kind: command, run: nope}\n")
        self.assertIn("command `nope` is not named", out)

    def test_other_shapes(self):
        out = self.broken(self.ENTRY.replace("scope: station", "scope: galaxy")
                          + "  departments: [SALES]\n  probe: {kind: file, path: \"{nowhere}/x\", extra: 1}\n")
        self.assertIn("`scope: galaxy`", out)
        self.assertIn("set from the file a check lies in", out)
        self.assertIn("placeholder `{nowhere}` is unknown", out)
        self.assertIn("unknown field `extra`", out)
        out = self.broken(self.ENTRY + "  probe: {kind: command, argv: [fake/ghost.py]}\n")
        self.assertIn("script `fake/ghost.py` does not exist", out)
        out = self.broken(self.ENTRY + "  probe: {kind: file, path: \"{department}/x\"}\n")
        self.assertIn("`{department}` outside a department's check file", out)
        out = self.broken(self.ENTRY.replace("step: setup", "step: box:NOPE") + "  probe: {kind: sqlite_fts5}\n")
        self.assertIn("names no department", out)

    def test_extra_file_with_department(self):
        write(self.root / "draft.yaml", "schema: onboarding-checks/1\ndepartment: OPS\nchecks:\n"
              + textwrap.indent(self.ENTRY + "  probe: {kind: file, path: \"{department}/box.yaml\"}\n", "  "))
        code, out, _ = self.run_cli("check-config", "--extra-checks", str(self.root / "draft.yaml"))
        self.assertEqual(code, 0, out)
        code, data = self.run_json("status", "--extra-checks", str(self.root / "draft.yaml"), "--all-departments")
        self.assertEqual(self.by_id(data)["bad-one"]["status"], "done")
        self.assertEqual(self.by_id(data)["bad-one"]["layer"], "extra:OPS")

    def test_session_section(self):
        code, out, _ = self.run_cli("check-config")
        self.assertEqual(code, 0, out)
        self.assertIn("`setup_skill` names `sa-onboarding-setup`, which is no skill of the repository (yet)", out)
        broken = session_section(ledger=LEDGER.replace("fake/ledger.py", "fake/ghost.py"), extra=textwrap.dedent("""\
              colour: blue
              messages:
                block: "Setup {items} {nowhere}"
                farewell: "bye"
            """)).replace("max_lines: 8", "max_lines: many").replace("setup_aliases: [setup]",
                                                                    "setup_aliases: setup")
        self.config.write_text(config_text(session=broken), encoding="utf-8")
        code, out, _ = self.run_cli("check-config")
        self.assertEqual(code, 1)
        for expected in ("unknown key `colour`", "`max_lines` must be a whole number",
                         "`setup_aliases` must be a list of skill names", "unknown message `farewell`",
                         "`messages.block`: placeholder `{nowhere}` is unknown"):
            self.assertIn(expected, out)
        code, _, err = self.run_cli("gaps")
        self.assertEqual(code, 2)                            # a strict command refuses a broken section too
        self.config.write_text(config_text(session=session_section(
            ledger=LEDGER.replace("fake/ledger.py", "fake/ghost.py").replace("{reason}", "{why}"))), encoding="utf-8")
        code, out, _ = self.run_cli("check-config")
        self.assertIn("`ledger.entry.co`: placeholder `{why}` is unknown", out)
        self.config.write_text(config_text(session=session_section(
            ledger=LEDGER.replace("fake/ledger.py", "fake/ghost.py"))), encoding="utf-8")
        code, out, _ = self.run_cli("check-config")
        self.assertIn("`ledger.command`: script `fake/ghost.py` does not exist", out)

    def test_real_foundation_file_is_well_formed(self):
        """The shipped checks.yaml against the shipped config.yaml, on the real repository — read only."""
        args = O.parser().parse_args(["check-config", "--root", str(REPO), "--config", str(TOOL / "config.yaml")])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = O.cmd_check_config(args)
        self.assertEqual(code, 0, out.getvalue())


# --- the old shape: the key `schemat` of before 23.10.2026 ------------------------------------------------


class OldShape(Base):
    """A file with the old key is refused with the command that migrates it — never read as if it were new, never passed
    over, and a data file in the old shape is a named reason, not a plain miss."""

    MIGRATION = "tools/py migrate.py --write --paths {path}"
    OLD_BLOCK = f"old_shape:\n  migration: {json.dumps(MIGRATION)}\n"

    def test_a_configuration_with_the_old_key_is_refused_with_the_command(self):
        old = config_text().replace("schema: onboarding-config/1", "schemat: onboarding-config/1") + self.OLD_BLOCK
        self.config.write_text(old, encoding="utf-8")
        code, out, err = self.run_cli("check-config")
        self.assertNotEqual(code, 0)
        self.assertIn("onboarding.yaml: old shape — key `schemat` (now `schema`); migrate it: "
                      "tools/py migrate.py --write --paths onboarding.yaml", out + err)
        code, out, err = self.run_cli("status")
        self.assertEqual(code, 2)                                   # no command reads it as if it were new
        self.assertIn("old shape — key `schemat` (now `schema`)", out + err)

    def test_the_refusal_names_the_readme_when_the_configuration_has_no_command(self):
        old = config_text().replace("schema: onboarding-config/1", "schemat: onboarding-config/1")
        self.config.write_text(old, encoding="utf-8")
        code, out, err = self.run_cli("check-config")
        self.assertNotEqual(code, 0)
        self.assertIn("old shape — key `schemat` (now `schema`); migrate it: see tools/onboarding/README.md", out + err)

    def test_the_old_shape_section_must_be_a_mapping_with_a_command(self):
        for block in ("old_shape: yes\n", "old_shape:\n  migration: 5\n", "old_shape:\n  command: x\n"):
            self.config.write_text(config_text() + block, encoding="utf-8")
            code, out, err = self.run_cli("check-config")
            self.assertNotEqual(code, 0, block)
            self.assertIn("`old_shape` must be a mapping with `migration`", out + err)
        self.config.write_text(config_text() + self.OLD_BLOCK, encoding="utf-8")
        code, out, _ = self.run_cli("check-config")
        self.assertEqual(code, 0, out)

    def test_a_check_file_with_the_old_header_key_is_refused_and_its_checks_are_not_loaded(self):
        self.config.write_text(config_text() + self.OLD_BLOCK, encoding="utf-8")
        write(self.root / "old.yaml", "schemat: onboarding-checks/1\nchecks:\n"
              + textwrap.indent(CheckConfig.ENTRY + "  probe: {kind: sqlite_fts5}\n", "  "))
        code, out, _ = self.run_cli("check-config", "--extra-checks", str(self.root / "old.yaml"))
        self.assertEqual(code, 1)
        self.assertIn("old shape — key `schemat` (now `schema`); migrate it: "
                      "tools/py migrate.py --write --paths old.yaml", out)
        self.assertNotIn("unknown key", out)                        # one line about the file, not a pile of shape errors
        code, _, err = self.run_cli("status", "--extra-checks", str(self.root / "old.yaml"))
        self.assertEqual(code, 2)
        self.assertIn("old shape", err)

    def test_a_probe_that_still_asks_for_the_old_key_is_refused(self):
        entry = CheckConfig.ENTRY + "  probe: {kind: record, pattern: \"data/*.yaml\", where: {schemat: pipedrive/1}}\n"
        write(self.root / "x.yaml", "schema: onboarding-checks/1\nchecks:\n" + textwrap.indent(entry, "  "))
        code, out, _ = self.run_cli("check-config", "--extra-checks", str(self.root / "x.yaml"))
        self.assertEqual(code, 1)
        self.assertIn("check `bad-one`, probe `where`: old shape — key `schemat` (now `schema`)", out)

    def test_a_data_file_in_the_old_shape_is_a_named_reason_not_a_plain_miss(self):
        self.config.write_text(config_text() + self.OLD_BLOCK, encoding="utf-8")
        write(self.root / "data/pipedrive.yaml", "schemat: pipedrive/1\nlejki: []\n")
        res = self.probe({"kind": "record", "pattern": "data/*.yaml", "where": {"schema": "pipedrive/1"}})
        self.assertEqual(res.state, P.MISSING)
        self.assertEqual(res.reason, "data/pipedrive.yaml: old shape — key `schemat` (now `schema`); migrate it: "
                                     "tools/py migrate.py --write --paths data/pipedrive.yaml")
        write(self.root / "data/pipedrive.yaml", "schema: pipedrive/1\nlejki: []\n")        # migrated: matches
        res = self.probe({"kind": "record", "pattern": "data/*.yaml", "where": {"schema": "pipedrive/1"}})
        self.assertEqual((res.state, res.reason), (P.PRESENT, "1 of 1 records match"))

    def test_a_plain_miss_is_still_a_plain_miss(self):
        write(self.root / "data/other.yaml", "schema: fireflies/1\n")
        res = self.probe({"kind": "record", "pattern": "data/*.yaml", "where": {"schema": "pipedrive/1"}})
        self.assertEqual((res.state, res.reason), (P.MISSING, "0 of 1 records match, needs 1"))

    def test_asking_for_the_old_key_on_purpose_is_not_an_old_shape_finding(self):
        write(self.root / "data/pipedrive.yaml", "schemat: pipedrive/1\n")
        res = self.probe({"kind": "record", "pattern": "data/*.yaml", "where": {"schemat": "pipedrive/1"}})
        self.assertEqual(res.state, P.PRESENT)

    @unittest.skip("(b) sprawdza nasz skrypt migracji w konfiguracji naszego repozytorium; konfiguracja startowa nie ma `old_shape`")
    def test_the_shipped_configuration_names_the_migration_script_of_this_repository(self):
        import yaml
        data = yaml.safe_load((TOOL / "config.yaml").read_text(encoding="utf-8"))
        command = data["old_shape"]["migration"]
        script = command.split()[1]
        self.assertTrue((REPO / script).is_file(), script)
        self.assertIn("{path}", command)


# --- 9: no company ----------------------------------------------------------------------------------------


class NoCompany(Base):
    company = False

    def test_company_files_not_read(self):
        code, data = self.run_json("status")
        self.assertEqual(code, 0)
        self.assertNotIn("co-data", self.by_id(data))
        res = self.probe({"kind": "file", "path": "{company}/data.md"})
        self.assertEqual((res.state, res.reason), (P.UNKNOWN, "no company declared in the task contract"))

    def test_company_placeholder_is_a_config_error(self):
        write(self.root / "x.yaml", "schema: onboarding-checks/1\nchecks:\n" + textwrap.indent(
            CheckConfig.ENTRY + "  probe: {kind: file, path: \"{company}/x\"}\n", "  "))
        code, out, _ = self.run_cli("check-config", "--extra-checks", str(self.root / "x.yaml"))
        self.assertEqual(code, 1)
        self.assertIn("declares no company", out)


class CompanyProbe(Base):
    def test_company_declared_with_its_file(self):
        res = self.probe({"kind": "company", "file": "company.yaml"})
        self.assertEqual((res.state, res.reason), (P.MISSING, "no company/company.yaml"))
        write(self.root / "company/company.yaml", "name: ACME\n")
        self.assertEqual(self.probe({"kind": "company", "file": "company.yaml"}).state, P.PRESENT)

    def test_the_foundation_checks_carry_it(self):
        entries = R.read_yaml(TOOL / "checks.yaml")["checks"]
        company = next(c for c in entries if c["id"] == "org-company")
        self.assertEqual((company["step"], company["probe"]), ("setup", {"kind": "company", "file": "company.yaml"}))


class CompanyProfileIsAStartupTask(unittest.TestCase):
    """The company's profile and its people are not questions of the conversation: no foundation check sends `next` or
    the session-start message to them, and a startup task of the company carries them — the onboarding test, 25.10."""

    def test_no_foundation_check_asks_for_the_company_profile_and_a_startup_task_carries_it(self):
        entries = R.read_yaml(TOOL / "checks.yaml")["checks"]
        self.assertFalse([c["id"] for c in entries if c["step"] in ("onboarding:company", "onboarding:people")
                          and c["scope"] == "organization"])
        self.assertFalse([c["id"] for c in entries if c["probe"].get("home") == "company-profile"])
        templates = sorted((REPO / "tools" / "tasks" / "seed" / "company").glob("*.md"))
        self.assertTrue([t.name for t in templates if "`company-profile`" in t.read_text(encoding="utf-8")],
                        "no startup task of the company names the home of the company's profile")


class CompanyProbeWithoutCompany(Base):
    company = False

    def test_no_company_is_missing_not_unknown(self):
        res = self.probe({"kind": "company", "file": "company.yaml"})
        self.assertEqual((res.state, res.reason), (P.MISSING, "the task contract declares no company (`company:`)"))


PLACEMENT = """\
schema: placement/1
kinds:
  - kind: company facts
    id: company-facts
    home: company/data/
    match: ["/company/data/**"]
    read: on_demand
    source: test
  - kind: a system outside
    id: crm-outside
    home: a CRM
    read: outside — through a connector
    source: test
"""


class PlacementHome(Base):
    def setUp(self):
        super().setUp()
        write(self.root / "placement.yaml", PLACEMENT)
        tool = REPO / "tools" / "placement" / "placement.py"
        self.config.write_text(config_text() + f"placement: {json.dumps(str(tool))}\n", encoding="utf-8")

    def test_counts_the_files_in_the_kinds_home(self):
        res = self.probe({"kind": "placement_home", "home": "company-facts"})
        self.assertEqual((res.state, res.reason), (P.MISSING, "0 file(s) in company/data/, needs 1"))
        write(self.root / "company/data/company.md", "# facts\n")
        res = self.probe({"kind": "placement_home", "home": "company-facts"})
        self.assertEqual((res.state, res.reason), (P.PRESENT, "1 file(s) in company/data/"))
        self.assertEqual(self.probe({"kind": "placement_home", "home": "company-facts", "min": 2}).state, P.MISSING)

    def test_a_home_outside_or_an_unknown_id_is_unknown(self):
        res = self.probe({"kind": "placement_home", "home": "crm-outside"})
        self.assertEqual(res.state, P.UNKNOWN)
        self.assertIn("lies outside the repository", res.reason)
        res = self.probe({"kind": "placement_home", "home": "nothing-here"})
        self.assertEqual((res.state, res.reason), (P.UNKNOWN, "no kind of the placement rule set has `id: nothing-here`"))

    def test_check_config_names_the_unknown_id_and_the_missing_tool(self):
        entry = CheckConfig.ENTRY + "  probe: {kind: placement_home, home: nothing-here}\n"
        write(self.root / "x.yaml", "schema: onboarding-checks/1\nchecks:\n" + textwrap.indent(entry, "  "))
        code, out, _ = self.run_cli("check-config", "--extra-checks", str(self.root / "x.yaml"))
        self.assertEqual(code, 1)
        self.assertIn("no kind of the placement rule set has `id: nothing-here`", out)
        self.config.write_text(config_text(), encoding="utf-8")
        code, out, _ = self.run_cli("check-config", "--extra-checks", str(self.root / "x.yaml"))
        self.assertEqual(code, 1)
        self.assertIn("a `placement_home` probe needs `placement`", out)

    def test_where_counts_only_the_files_whose_record_meets_it(self):
        probe = {"kind": "placement_home", "home": "company-facts", "where": {"umowy[].rodzaj": ["nda", "dpa"]}}
        write(self.root / "company/data/company.md", "---\ndescription: facts\n---\n# facts\n")
        write(self.root / "company/data/agreements.yaml", "umowy:\n  - rodzaj: nda\n    stan: zawarta\n")
        res = self.probe(probe)
        self.assertEqual((res.state, res.reason),
                         (P.MISSING, "0 of 2 file(s) in company/data/ match, needs 1"))     # no `dpa` entry
        write(self.root / "company/data/agreements.yaml", "umowy:\n  - rodzaj: nda\n    stan: zawarta\n"
              "  - rodzaj: dpa\n    stan: w_przygotowaniu\n")
        res = self.probe(probe)
        self.assertEqual((res.state, res.reason), (P.PRESENT, "1 of 2 file(s) in company/data/ match"))
        write(self.root / "company/data/broken.yaml", "umowy: [unclosed\n")
        res = self.probe({**probe, "min": 2})
        self.assertEqual(res.reason, "1 of 3 file(s) in company/data/ match, needs 2; 1 unreadable")

    def test_where_must_be_a_mapping(self):
        entry = CheckConfig.ENTRY + "  probe: {kind: placement_home, home: company-facts, where: []}\n"
        write(self.root / "x.yaml", "schema: onboarding-checks/1\nchecks:\n" + textwrap.indent(entry, "  "))
        code, out, _ = self.run_cli("check-config", "--extra-checks", str(self.root / "x.yaml"))
        self.assertEqual(code, 1)
        self.assertIn("probe `placement_home`: `where` must map keys to values", out)


class RecordLists(unittest.TestCase):
    def test_a_list_is_met_by_one_list_or_by_the_single_values_a_path_reaches(self):
        doc = {"tags": ["a", "b"], "umowy": [{"rodzaj": "nda"}, {"rodzaj": "dpa"}], "one": "a"}
        self.assertTrue(P.record_matches(doc, {"tags": ["a", "b"]}))
        self.assertFalse(P.record_matches(doc, {"tags": ["a", "c"]}))
        self.assertTrue(P.record_matches(doc, {"umowy[].rodzaj": ["nda", "dpa"]}))
        self.assertFalse(P.record_matches(doc, {"umowy[].rodzaj": ["nda", "other"]}))
        self.assertTrue(P.record_matches(doc, {"one": ["a"]}))
        self.assertFalse(P.record_matches(doc, {"missing[].x": ["a"]}))


class UnblockedBy(Base):
    def test_a_listed_mark_lets_the_skill_start(self):
        foundation = FOUNDATION.replace('fix: "Create absent.txt."\n    blocks: [alpha]\n',
                                        'fix: "Create absent.txt."\n    blocks: [alpha]\n    unblocked_by: [declined]\n')
        write(self.root / "foundation.yaml", foundation)
        mark = {"at": "2026-10-15", "station": "mac-ala"}
        self.write_run("run.yaml", "2026-10-15", {"st-missing": {"mark": "skipped", **mark}})
        code, data = self.run_json("require", "alpha")
        self.assertEqual(code, 1)                              # skipped is not listed: still refused
        self.write_run("run.yaml", "2026-10-15", {"st-missing": {"mark": "declined", **mark}})
        code, data = self.run_json("require", "alpha")
        self.assertEqual((code, data["may_start"]), (0, True))
        code, data = self.run_json("report")
        self.assertIn("alpha", [m["skill"] for m in data["may"]])

    def test_shape(self):
        for value, said in (("[maybe]", "must be a list of marks"), ("[skipped, skipped]", "names a mark twice")):
            write(self.root / "x.yaml", "schema: onboarding-checks/1\nchecks:\n" + textwrap.indent(
                CheckConfig.ENTRY + f"  unblocked_by: {value}\n  probe: {{kind: file, path: x}}\n", "  "))
            code, out, _ = self.run_cli("check-config", "--extra-checks", str(self.root / "x.yaml"))
            self.assertEqual(code, 1)
            self.assertIn(said, out)


class Informs(Base):
    """A check that names a skill in `informs` never refuses it: the skill starts and the agent hears what is
    missing, why, and how to settle it (D825)."""

    SKILL = {"hook_event_name": "PostToolUse", "tool_name": "Skill"}

    def extra(self, informs: str = "[gamma]", blocks: str = "", path: str = "agreements.txt") -> Path:
        return write(self.root / "extra.yaml", "schema: onboarding-checks/1\nchecks:\n" + textwrap.indent(
            CheckConfig.ENTRY.replace("scope: station", "scope: organization")
            + f"  informs: {informs}\n" + (f"  blocks: {blocks}\n" if blocks else "")
            + f"  probe: {{kind: file, path: {path}}}\n", "  "))

    def hook(self, skill: str, extra: Path) -> str:
        return self.run_cli("hook", "--extra-checks", str(extra),
                            stdin=json.dumps({**self.SKILL, "tool_input": {"skill": skill}}))[1]

    def test_an_open_gap_informs_and_lets_the_skill_start(self):
        extra = self.extra()
        out = self.hook("gamma", extra)
        context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("`gamma` starts — do its work", context)
        self.assertIn("Do not refuse the skill", context)
        self.assertIn("missing: no file agreements.txt", context)
        self.assertNotIn("may not start", context)
        code, data = self.run_json("require", "gamma", "--extra-checks", str(extra))
        self.assertEqual((code, data["may_start"]), (0, True))
        write(self.root / "agreements.txt", "x")
        self.assertEqual(self.hook("gamma", extra), "")

    def test_a_mark_of_the_person_silences_it(self):
        extra = self.extra()
        check_id = R.read_yaml(extra)["checks"][0]["id"]
        self.write_run("run.yaml", "2026-10-21", {check_id: {"mark": "deferred", "at": "2026-10-21",
                                                             "until": "2999-01-01", "reason": "later"}})
        self.assertEqual(self.hook("gamma", extra), "")

    def test_a_refusal_and_information_come_together(self):
        extra = self.extra(informs="[alpha]")
        context = json.loads(self.hook("alpha", extra))["hookSpecificOutput"]["additionalContext"]
        self.assertIn("`alpha` may not start", context)            # the foundation's station checks
        self.assertIn("`alpha` starts — do its work", context.split("\n\n")[1])

    def test_the_first_question_sees_informs(self):
        config = R.load_config(self.root, self.config)
        self.assertTrue(R.may_block(config, [self.extra(informs="[beta-nothing]")], "beta-nothing"))

    def test_shape(self):
        for informs, blocks, said in (("[nobody]", "", "`informs` names `nobody`, which is no skill"),
                                      ("gamma", "", "`informs` must be a list of skill names"),
                                      ("[gamma]", "[gamma]", "`gamma` stands in both `blocks` and `informs`")):
            with self.subTest(said=said):
                code, out, _ = self.run_cli("check-config", "--extra-checks",
                                            str(self.extra(informs=informs, blocks=blocks)))
                self.assertEqual(code, 1)
                self.assertIn(said, out)


class OneDepartment(Base):
    def test_only_the_named_box(self):
        code, data = self.run_json("status", "--department", "OPS")
        self.assertEqual((code, set(self.by_id(data)), data["department"]), (0, {"ops-runbook"}, "OPS"))
        self.assertEqual(data["hidden"], [])                   # named explicitly, though ala works in SALES only
        code, data = self.run_json("next", "--department", "SALES")
        self.assertEqual(data["next"]["id"], "sales-crm")
        code, data = self.run_json("gaps", "--department", "SALES")
        self.assertEqual([c["id"] for c in data["checks"]], ["sales-crm"])
        code, data = self.run_json("report", "--department", "SALES")
        self.assertEqual([b["skill"] for b in data["blocked"]], ["sales-day"])

    def test_an_unknown_department_exits_2(self):
        code, out, err = self.run_cli("status", "--department", "NOPE")
        self.assertEqual(code, 2)
        self.assertIn("names no department", err)

    def test_require_counts_only_the_named_box(self):
        # The box's own blocking check counts, whatever the person's departments (bob's are unsettled).
        code, data = self.run_json("require", "sales-day", "--department", "SALES", "--person", "bob")
        self.assertEqual((code, data["may_start"], data["blocking"], data["department"]),
                         (1, False, ["sales-crm"], "SALES"))
        self.assertEqual(data["left_out"], [])
        # A foundation skill: its blocking checks lie outside the box — not evaluated, named.
        code, out, _ = self.run_cli("require", "alpha", "--department", "SALES")
        self.assertEqual(code, 0)
        self.assertIn("alpha: may start — no check of box SALES names it", out)
        self.assertIn("left out by --department: 2 blocking check(s) outside box SALES: st-present, st-missing", out)
        code, data = self.run_json("require", "alpha", "--department", "SALES")
        self.assertEqual((data["blocking"], data["left_out"]), ([], ["st-present", "st-missing"]))
        # Another box's check is left out the same way.
        code, data = self.run_json("require", "sales-day", "--department", "OPS")
        self.assertEqual((code, data["may_start"], data["left_out"]), (0, True, ["sales-crm"]))
        # Without the option nothing is left out and every blocking check counts, as before.
        code, data = self.run_json("require", "alpha")
        self.assertEqual((code, data["left_out"], data["department"]), (1, [], None))

    def test_require_with_the_box_done_says_so(self):
        write(self.root / "departments/SALES/crm.md", "# crm\n")
        code, out, _ = self.run_cli("require", "sales-day", "--department", "SALES")
        self.assertEqual(code, 0)
        self.assertIn("sales-day: may start — 1 blocking check(s) of box SALES done", out)
        self.assertNotIn("left out", out)

    def test_require_refuses_an_unknown_department(self):
        code, out, err = self.run_cli("require", "alpha", "--department", "NOPE")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("--department NOPE names no department", err)
        code, data = self.run_json("require", "alpha", "--department", "NOPE")
        self.assertEqual((code, data["errors"]), (2, ["no department NOPE"]))


class BoxBlock(Base):
    """A box's check belongs to the block its file is named after, and every place that sends the person to fix
    it — gaps, next, the report, require and the refusal — names the box and the block beside its id."""

    def test_the_block_comes_from_the_file_or_the_step(self):
        code, data = self.run_json("status", "--all-departments")
        blocks = {c["id"]: c["block"] for c in data["checks"]}
        self.assertEqual(blocks["sales-crm"], "people")       # departments/SALES/onboarding/people.yaml
        self.assertEqual(blocks["ops-runbook"], "base")
        self.assertEqual(blocks["pe-entry"], "people")        # step onboarding:people
        self.assertIsNone(blocks["st-missing"])               # setup is no block
        self.assertIsNone(blocks["co-data"])

    def test_the_box_and_the_block_are_named_where_the_person_is_sent(self):
        said = "sales-crm [box SALES · block people]"
        for argv in (("gaps", "--department", "SALES"), ("next", "--department", "SALES"),
                     ("report", "--department", "SALES"), ("require", "sales-day")):
            with self.subTest(command=argv[0]):
                _, out, _ = self.run_cli(*argv)
                self.assertIn(said, out)
        _, out, _ = self.run_cli("report", "--department", "OPS")       # a background check of a box
        self.assertIn("ops-runbook [box OPS · block base]", out)
        _, out, _ = self.run_cli("hook", stdin=json.dumps({"hook_event_name": "PostToolUse", "tool_name": "Skill",
                                                            "tool_input": {"skill": "sales-day"}}))
        self.assertIn(f"- {said} (waiting, missing: no file departments/SALES/crm.md)",
                      json.loads(out)["hookSpecificOutput"]["additionalContext"])
        _, out, _ = self.run_cli("require", "alpha")                     # a foundation check names no box
        self.assertIn("  st-missing  waiting", out)
        self.assertNotIn("[box", out)


class LayoutFallback(Base):
    def test_missing_layout_module(self):
        self.config.write_text(config_text().replace(json.dumps(str(LAYOUT)), "nowhere/layout.py"), encoding="utf-8")
        session = self.session()
        self.assertEqual(set(session.layout.departments), {"OPS", "SALES"})
        self.assertEqual(session.layout.company, "company")
        self.assertTrue(session.warnings)
        code, out, _ = self.run_cli("check-config")
        self.assertEqual(code, 1)
        self.assertIn("nowhere/layout.py, which does not exist", out)


class MarkPatchContract(unittest.TestCase):
    """The deferral the skill shows is a patch the state organ takes against the skill's schema; the shape a
    client's onboarding wrote (29.10–1.11) — a deferral with no `until` — is refused with one line naming the
    field, and the run is left as it was."""

    SKILL = REPO / "skills" / "sa-onboarding"
    PATCH = REPO / "tools" / "state" / "patch.py"
    RUN = "2026-11-02"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.runs = Path(tmp.name)
        started = self.patch(f"state: {{started: {self.RUN}, marks: {{}}}}\n", "--reset")
        self.assertEqual(started.returncode, 0, started.stderr)

    def patch(self, text: str, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(self.PATCH), "sa-onboarding", "--runs-dir", str(self.runs),
                               "--schema", str(self.SKILL / "state.schema.yaml"), "--person", "ala",
                               "--run", self.RUN, *args],
                              input=text, capture_output=True, text=True, encoding="utf-8",
                              env={**os.environ, "PYTHONIOENCODING": "utf-8"})

    def example(self) -> str:
        """The skill's deferral patch, its placeholders filled with made-up values."""
        text = (self.SKILL / "SKILL.md").read_text(encoding="utf-8")
        found = [b for b in re.findall(r"patch\.py sa-onboarding <<'EOF'\n(.*?)\nEOF", text, flags=re.S)
                 if "mark: deferred" in b]
        self.assertEqual(len(found), 1, "the skill shows one deferral patch")
        return re.sub(r"<[^<>]*YYYY-MM-DD>", "2026-11-09", found[0].replace("<check-id>", "demo-check"))

    def test_the_deferral_the_skill_shows_is_taken_and_one_without_until_is_refused_naming_it(self):
        example = self.example()
        self.assertIn("until: 2026-11-09", example)
        run_file = self.runs / f"{self.RUN}.yaml"
        before = run_file.read_bytes()
        refused = self.patch(example.replace(", until: 2026-11-09", ""))
        self.assertEqual(refused.returncode, 1, refused.stdout)
        problems = [line for line in refused.stderr.splitlines() if line.startswith("  ")]
        self.assertEqual(len(problems), 1, refused.stderr)
        self.assertIn("'until'", problems[0])
        self.assertEqual(run_file.read_bytes(), before)
        taken = self.patch(example)
        self.assertEqual(taken.returncode, 0, taken.stderr)
        marks = O.yaml.safe_load(run_file.read_text(encoding="utf-8"))["state"]["marks"]
        self.assertEqual((marks["demo-check"]["mark"], str(marks["demo-check"]["until"])), ("deferred", "2026-11-09"))


if __name__ == "__main__":
    unittest.main()
