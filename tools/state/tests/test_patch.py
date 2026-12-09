"""Tests of the state-patch organ against an example process schema of its own.

Run: tools/py -m unittest discover -s tools/state/tests -v

The organ knows no field of any process: the schema is the process's, the organ is the
foundation's. So the tests bring an example process (`process`) with its schema written into a
throwaway folder, which exercises every rule the organ enforces — required fields, closed lists,
keyed items, conditions, patterns, limits, the field that names a run — and read no schema of a
real department, which a repository made from the template does not have (item 23).
Every state schema the repository does hold is checked against the text-limit rule by
`Schema.test_every_state_schema_of_the_repository_is_bounded`.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE.parent
REPO = STATE.parents[1]
sys.path.insert(0, str(STATE))
import patch as P  # noqa: E402

SKILL = "process"

# The example process: one run a day, named by its date, with a queue keyed by item — a keyed
# map lets a patch touch or delete one item instead of rewriting the whole queue.
SCHEMA = textwrap.dedent(r"""
    skill: process
    schema_version: 2
    run_key: date
    notebook_max: 1500
    state:
      type: object
      required: [date, step, queue]
      additionalProperties: false
      properties:
        date: {type: string, format: date}
        step: {enum: [start, kolejka, przeglad, wykonanie, zamkniety]}
        done_today: {type: integer, minimum: 0}
        reserve: {type: integer, minimum: 0}
        backlog: {type: integer, minimum: 0}
        waiting_on_person:
          type: array
          items: {type: string, minLength: 1, maxLength: 200}
        queue:
          type: object
          propertyNames:
            type: string
            pattern: '^[A-Za-z0-9._/-]+:(a|b)$'
          additionalProperties:
            type: object
            required: [name, channel, gate, status]
            additionalProperties: false
            properties:
              name: {type: string, minLength: 1, maxLength: 120}
              group: {type: string, maxLength: 120}
              channel: {enum: [a, b]}
              gate: {enum: [ok, stop]}
              reason: {type: string, minLength: 1, maxLength: 300}
              status: {enum: [zaplanowany, w_przegladzie, wykonany, pominiety]}
              intent: {type: string, pattern: '^EV-\d{8}T\d{6}\.\d{3}Z-[a-z][a-z0-9-]{0,35}$'}
              file:
                type: string
                maxLength: 300
                pattern: '^output/[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*$'
              variant:
                type: object
                additionalProperties: false
                properties:
                  number: {enum: [1, 2]}
                  version: {enum: [krotka, pelna]}
                anyOf:
                  - required: [number]
                  - required: [version]
              next:
                type: object
                required: [kind]
                additionalProperties: false
                properties:
                  kind: {type: string, pattern: '^[a-z][a-z_]{0,40}$'}
                  due: {type: string, format: date}
              flags:
                type: array
                items: {type: string, minLength: 1, maxLength: 80}
            allOf:
              - if: {required: [gate], properties: {gate: {const: stop}}}
                then: {required: [powod]}
              - if: {required: [status], properties: {status: {const: pominiety}}}
                then: {required: [powod]}
        to_check:
          type: array
          items: {type: string, minLength: 1, maxLength: 120}
    """)

ITEM = "pozycja0001:a"
DAY = textwrap.dedent(f"""\
    state:
      date: 2026-09-17
      step: kolejka
      done_today: 3
      queue:
        {ITEM}:
          name: Pierwsza pozycja
          group: Grupa A
          channel: a
          gate: ok
          status: zaplanowany
      to_check: [ALFA, BETA]
    """)
NEXT_DAY = "state: {date: 2026-09-18, step: start, queue: {}}\n"


def env(session: str | None = None) -> dict[str, str]:
    # Outside any session unless a test names one: the chat running the tests would otherwise be the
    # writer of every run and the committing chat of every stage (LABS-929).
    out = {k: v for k, v in os.environ.items()
           if k not in ("STATE_PERSON", "STATION_PERSON", "AGENT_STATE_DIR", P.SESSION_ENV)}
    out["PYTHONIOENCODING"] = "utf-8"
    if session:
        out[P.SESSION_ENV] = session
    return out


class Organ(unittest.TestCase):
    """One person's runs of the example process in a throwaway folder; the schema beside it."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="state-test-"))
        self.dir = self.tmp / "runs"
        self.dir.mkdir()
        self.schema = self.tmp / SKILL / "state.schema.yaml"
        self.schema.parent.mkdir()
        self.schema.write_text(SCHEMA, encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def argv(self, *args: str) -> list[str]:
        return [sys.executable, str(STATE / "patch.py"), SKILL, "--runs-dir", str(self.dir),
                "--schema", str(self.schema), *args]

    def run_file(self, run: str = "2026-09-17") -> Path:
        return self.dir / f"{run}.yaml"

    def cli(self, *args: str, stdin: str = "") -> subprocess.CompletedProcess:
        return subprocess.run(self.argv(*args), input=stdin, capture_output=True, text=True,
                              encoding="utf-8", env=env())

    def patch(self, text: str, *args: str, ok: bool = True) -> subprocess.CompletedProcess:
        proc = self.cli(*args, stdin=textwrap.dedent(text))
        if ok:
            self.assertEqual(proc.returncode, 0, proc.stderr)
        else:
            self.assertNotEqual(proc.returncode, 0, "the patch should have been rejected")
        return proc

    def state(self, run: str = "2026-09-17") -> dict:
        return P.minischema.load_yaml(self.run_file(run).read_text(encoding="utf-8"))

    def start_day(self):
        self.patch(DAY, "--reset")


class PatchOrgan(Organ):
    def test_the_example_is_a_valid_run_named_by_its_date(self):
        self.start_day()
        s = self.state()
        self.assertEqual((s["skill"], s["schema_version"]), (SKILL, 2))
        self.assertTrue(P.minischema.is_datetime(s["updated"]))
        self.assertEqual(s["state"]["queue"][ITEM]["name"], "Pierwsza pozycja")
        self.assertEqual(P.live_runs(self.dir), ["2026-09-17"])
        self.assertEqual(self.cli("--check").returncode, 0)

    def test_a_patch_changes_only_what_it_names(self):
        self.start_day()
        proc = self.patch(f"""\
            state:
              step: przeglad
              queue:
                {ITEM}: {{status: w_przegladzie, intent: EV-20260917T091200.000Z-alice-k3x9}}
            """)
        self.assertIn("~ state.step: 'kolejka' → 'przeglad'", proc.stdout)
        item = self.state()["state"]["queue"][ITEM]
        self.assertEqual((item["status"], item["group"]), ("w_przegladzie", "Grupa A"))

    def test_null_deletes_a_fact_that_went_out_of_date(self):
        self.start_day()
        self.patch(f"""\
            state:
              queue:
                {ITEM}: null
              to_check: null
            """)
        s = self.state()["state"]
        self.assertEqual(s["queue"], {})
        self.assertNotIn("do_sprawdzenia", s)

    def test_a_patch_that_breaks_the_schema_leaves_the_file_untouched(self):
        self.start_day()
        before = self.run_file().read_bytes()
        rejected = {
            "unknown status": f"state:\n  queue:\n    {ITEM}: {{status: wykonany_chyba}}\n",
            "unknown field": "state:\n  humor: dobry\n",
            "required deleted": "state:\n  step: null\n",
            "new item incomplete": "state:\n  queue:\n    pozycja0002:a: {name: Druga}\n",
            "gate stop without reason": f"state:\n  queue:\n    {ITEM}: {{gate: stop}}\n",
            "skipped without reason": f"state:\n  queue:\n    {ITEM}: {{status: pominiety}}\n",
            "bad item key": "state:\n  queue:\n    'Pierwsza pozycja': {name: A, channel: a, gate: ok, status: zaplanowany}\n",
            "managed field": "updated: '2026-01-01T00:00:00+00:00'\n",
            "not a patch key": "queue: {}\n",
            "file in a temporary folder": f"state:\n  queue:\n    {ITEM}: {{file: /private/tmp/claude-501/scratchpad/out_p1.md}}\n",
            "file named from the repository root": f"state:\n  queue:\n    {ITEM}: {{file: departments/ALFA/output/p.md}}\n",
            "file leaving the folder": f"state:\n  queue:\n    {ITEM}: {{file: output/../data/p.md}}\n",
            "empty variant": f"state:\n  queue:\n    {ITEM}: {{variant: {{}}}}\n",
            "variant out of range": f"state:\n  queue:\n    {ITEM}: {{variant: {{number: 3}}}}\n",
            "the run renamed from inside": "state:\n  date: 2026-09-18\n",
        }
        for name, text in rejected.items():
            with self.subTest(name):
                proc = self.patch(text, ok=False)
                self.assertIn("unchanged", proc.stderr)
                self.assertEqual(self.run_file().read_bytes(), before)

    def test_a_file_in_the_output_folder_and_a_chosen_variant_are_kept(self):
        self.start_day()
        self.patch(f"""\
            state:
              queue:
                {ITEM}:
                  file: output/2026-09-17-wynik-1.md
                  variant: {{number: 2, version: krotka}}
                  flags: [do sprawdzenia przed wykonaniem]
            """)
        item = self.state()["state"]["queue"][ITEM]
        self.assertEqual(item["file"], "output/2026-09-17-wynik-1.md")
        self.assertEqual(item["variant"], {"number": 2, "version": "krotka"})

    def test_a_nested_object_numbers_and_a_whole_list_are_kept(self):
        self.start_day()
        self.patch(f"""\
            state:
              reserve: 41
              backlog: 11
              queue:
                {ITEM}:
                  next: {{kind: zmiana_adresata, due: 2026-10-13}}
            """)
        s = self.state()["state"]
        self.assertEqual((s["reserve"], s["backlog"]), (41, 11))
        self.assertEqual(s["queue"][ITEM]["next"]["kind"], "zmiana_adresata")
        for bad in ("{kind: 'Zmiana adresata'}", "{kind: null}", "{kind: ponowienie, due: 13.10}"):
            with self.subTest(bad):
                self.patch(f"state:\n  queue:\n    {ITEM}: {{next: {bad}}}\n", ok=False)
        self.patch("state: {reserve: -1}\n", ok=False)
        self.patch("state: {waiting_on_person: ['potwierdź wykonanie', 'sprawdź drugi kanał']}\n")
        self.assertEqual(len(self.state()["state"]["waiting_on_person"]), 2)
        self.patch("state: {waiting_on_person: ['potwierdź wykonanie']}\n")  # a whole list replaces the old one
        self.assertEqual(self.state()["state"]["waiting_on_person"], ["potwierdź wykonanie"])
        self.patch(f"state: {{waiting_on_person: ['{'x' * 201}']}}\n", ok=False)

    def test_notebook_has_a_limit_and_can_be_deleted(self):
        self.start_day()
        self.patch("notebook: 'co dalej: po przeglądzie sprawdzić dwie pozycje'\n")
        self.assertIn("co dalej", self.state()["notebook"])
        self.patch(f"notebook: '{'x' * 1501}'\n", ok=False)
        self.patch("notebook: null\n")
        self.assertNotIn("notatnik", self.state())

    def test_a_run_from_an_older_schema_needs_a_reset(self):
        self.start_day()
        text = self.run_file().read_text(encoding="utf-8").replace("schema_version: 2", "schema_version: 1")
        self.run_file().write_text(text, encoding="utf-8")
        self.patch("state: {step: przeglad}\n", ok=False)
        self.patch(DAY, "--reset")

    def test_merge_is_rfc_7396(self):
        target = {"a": "b", "c": {"d": "e", "f": "g"}, "l": [1, 2]}
        patch = {"a": "z", "c": {"f": None}, "l": [3]}
        self.assertEqual(P.merge(target, patch), {"a": "z", "c": {"d": "e"}, "l": [3]})


class Runs(Organ):
    """D280: every run of a process has its own file; the folder lists the live ones."""

    def test_the_next_day_gets_its_own_file_and_the_open_day_survives(self):
        self.start_day()
        self.patch(NEXT_DAY, "--reset")
        self.assertEqual(P.live_runs(self.dir), ["2026-09-17", "2026-09-18"])
        self.assertEqual(self.state("2026-09-17")["state"]["step"], "kolejka")
        self.assertEqual(self.state("2026-09-18")["state"]["step"], "start")

    def test_with_two_live_runs_a_patch_has_to_name_its_run(self):
        self.start_day()
        self.patch(NEXT_DAY, "--reset")
        proc = self.patch("state: {step: przeglad}\n", ok=False)
        self.assertIn("several live runs", proc.stderr)
        self.patch("state: {step: przeglad}\n", "--run", "2026-09-18")
        self.assertEqual(self.state("2026-09-18")["state"]["step"], "przeglad")
        self.assertEqual(self.state("2026-09-17")["state"]["step"], "kolejka")

    def test_show_is_the_handover(self):
        self.assertIn("no live run", self.cli("--show").stdout)
        self.start_day()
        shown = self.cli("--show").stdout
        self.assertEqual(P.minischema.load_yaml(shown)["state"]["step"], "kolejka")
        self.patch(NEXT_DAY, "--reset")
        listed = self.cli("--show").stdout
        self.assertIn("2026-09-17", listed)
        self.assertIn("2026-09-18", listed)
        self.assertIn("several live runs", listed)
        one = self.cli("--show", "--run", "2026-09-18").stdout
        self.assertEqual(P.minischema.load_yaml(one)["state"]["date"], "2026-09-18")

    def test_close_removes_the_run_and_only_that_run(self):
        self.start_day()
        self.patch(NEXT_DAY, "--reset")
        proc = self.cli("--close", "--run", "2026-09-17")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(P.live_runs(self.dir), ["2026-09-18"])
        self.patch("state: {step: przeglad}\n")  # one live run again: no --run needed

    def test_a_new_run_needs_its_name(self):
        proc = self.patch("state: {step: start, queue: {}}\n", "--reset", ok=False)
        self.assertIn("no live run", proc.stderr)
        self.assertEqual(P.live_runs(self.dir), [])

    def test_a_subagent_gets_a_copy_outside_the_runs_folder(self):
        self.start_day()
        dest = self.tmp / "copy" / "state.yaml"
        proc = self.cli("--copy", str(dest))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(dest.read_bytes(), self.run_file().read_bytes())
        inside = self.cli("--copy", str(self.dir / "2026-09-99.yaml"))
        self.assertNotEqual(inside.returncode, 0)
        self.assertEqual(P.live_runs(self.dir), ["2026-09-17"])

    def test_parallel_patches_lose_nothing(self):
        """Tool calls run in parallel; without the lock two patches read the same old state
        and the second write drops the first."""
        self.start_day()
        procs = [
            subprocess.Popen(self.argv(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, encoding="utf-8", env=env())
            for _ in range(8)
        ]
        for i, proc in enumerate(procs):
            proc.stdin.write(f"state:\n  queue:\n    rownolegla{i:04d}:a: "
                             "{name: X, channel: a, gate: ok, status: zaplanowany}\n")
            proc.stdin.close()
        for proc in procs:
            self.assertEqual(proc.wait(), 0, proc.stderr.read())
            proc.stdout.close()
            proc.stderr.close()
        queue = self.state()["state"]["queue"]
        self.assertEqual(sum(1 for key in queue if key.startswith("rownolegla")), 8)


class OldShape(Organ):
    """A run left in the shape before a rename of its process is refused with the migration command, never read as new
    and never passed over (decision D897, LABS-1115)."""

    OLD = "stary-proces"
    COMMAND = "tools/py migruj.py . --write"
    BLOCK = textwrap.dedent(f"""\
        old_shape:
          process: stary-proces
          values:
            step: {{przeglad: review}}
          migration: "{COMMAND}"
        """)

    def setUp(self):
        super().setUp()
        self.state_root = self.tmp / "state"
        self.dir = self.state_root / SKILL / "carol"          # <state>/<process>/<person>/, as the organ lays it out
        self.dir.mkdir(parents=True)
        self.old_dir = self.state_root / self.OLD / "carol"
        self.schema.write_text(SCHEMA + self.BLOCK, encoding="utf-8")

    def old_run(self, text: str = "skill: stary-proces\nschema_version: 2\nstate: {date: 2026-09-17, step: start, queue: {}}\n"):
        self.old_dir.mkdir(parents=True, exist_ok=True)
        (self.old_dir / "2026-09-17.yaml").write_text(text, encoding="utf-8")

    def assert_refused(self, proc, *needles: str):
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        text = proc.stdout + proc.stderr
        self.assertIn("old shape", text)
        self.assertIn(self.COMMAND, text)
        for needle in needles:
            self.assertIn(needle, text)

    def test_a_run_in_the_folder_of_the_old_name_is_refused_by_every_command(self):
        self.old_run()
        for args in (("--list",), ("--show",), ("--check",), ("--close",), ("--copy", str(self.tmp / "copy.yaml"))):
            with self.subTest(args=args):
                self.assert_refused(self.cli(*args), "stary-proces", "2026-09-17")
        self.assert_refused(self.cli("--reset", stdin=DAY), "stary-proces")
        self.assertEqual(P.live_runs(self.dir), [], "nothing was written")
        self.assertTrue((self.old_dir / "2026-09-17.yaml").exists(), "and nothing was removed")

    def test_an_old_value_of_a_field_is_refused(self):
        self.patch(DAY, "--reset")
        run = self.dir / "2026-09-17.yaml"
        run.write_text(run.read_text(encoding="utf-8").replace("step: kolejka", "step: przeglad"), encoding="utf-8")
        for args in (("--check",), ("--show",), ("--list",)):
            with self.subTest(args=args):
                self.assert_refused(self.cli(*args), "state.step przeglad (now review)", "run 2026-09-17")
        self.assert_refused(self.cli(stdin="state: {done_today: 4}\n"), "state.step przeglad (now review)")

    def test_the_old_skill_line_is_named(self):
        self.patch(DAY, "--reset")
        run = self.dir / "2026-09-17.yaml"
        run.write_text(run.read_text(encoding="utf-8").replace(f"skill: {SKILL}", "skill: stary-proces"), encoding="utf-8")
        self.assert_refused(self.cli("--check"), "`skill: stary-proces` (now process)")

    def test_the_library_call_refuses_the_same_way(self):
        self.old_run()
        with self.assertRaises(P.Rejected) as caught:
            P.apply(SKILL, P.minischema.load_yaml(DAY), directory=self.dir, schema_file=self.schema)
        self.assertEqual(len(caught.exception.problems), 1)
        self.assertTrue(caught.exception.problems[0].startswith("old shape — "))
        self.assertTrue(caught.exception.problems[0].endswith(f"migrate it: {self.COMMAND}"))

    def test_nothing_old_nothing_refused(self):
        self.patch(DAY, "--reset")
        self.assertEqual(self.cli("--check").returncode, 0)
        self.assertIsNone(P.old_shape_problem(P.load_schema(self.schema, SKILL), self.dir))

    def test_where_still_answers(self):
        self.old_run()
        self.assertEqual(self.cli("--where").returncode, 0)

    def test_a_schema_without_the_block_refuses_nothing(self):
        self.schema.write_text(SCHEMA, encoding="utf-8")
        self.old_run()
        self.assertEqual(self.cli("--list").returncode, 0)
        self.patch(DAY, "--reset")

    def test_the_block_without_a_command_still_refuses(self):
        self.old_run()
        text = self.schema.read_text(encoding="utf-8").replace(f'  migration: "{self.COMMAND}"\n', "")
        self.schema.write_text(text, encoding="utf-8")
        proc = self.cli("--list")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("by hand", proc.stderr)


class Schema(unittest.TestCase):
    """D281: the organ refuses a schema whose text field has no limit."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="state-schema-"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def schema(self, body: str) -> Path:
        path = self.dir / "state.schema.yaml"
        path.write_text(textwrap.dedent(body), encoding="utf-8")
        return path

    def test_the_example_schema_is_bounded(self):
        path = self.schema(SCHEMA)
        self.assertEqual(P.unbounded_text(P.load_schema(path, SKILL)["state"]), [])

    def test_every_state_schema_of_the_repository_is_bounded(self):
        """Whatever processes the repository declares — beside a foundation skill or in a
        department — their schemas keep the rule; a repository with none passes."""
        found = sorted(REPO.glob("skills/*/state.schema.yaml"))
        for department in P._layout(REPO).departments:
            found += sorted(Path(department.path).glob("skills/*/state.schema.yaml"))
        for path in found:
            skill = path.parent.name
            with self.subTest(skill):
                self.assertEqual(P.unbounded_text(P.load_schema(path, skill)["state"]), [])

    def test_free_text_without_a_limit_is_refused(self):
        path = self.schema("""\
            skill: process
            schema_version: 1
            state:
              type: object
              required: [step]
              properties:
                step: {enum: [a, b]}
                description: {type: string, minLength: 1}
            """)
        with self.assertRaises(SystemExit) as caught:
            P.load_schema(path, "process")
        self.assertIn("state.properties.description", str(caught.exception))

    def test_the_run_field_must_be_required(self):
        path = self.schema("""\
            skill: process
            schema_version: 1
            run_key: date
            state:
              type: object
              required: [step]
              properties:
                date: {type: string, format: date}
                step: {enum: [a, b]}
            """)
        with self.assertRaises(SystemExit):
            P.load_schema(path, "process")


class Locations(unittest.TestCase):
    """A department's process keeps its runs in the department, a foundation
    process at the repository root; the hook stages the person's own changed files."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="state-repo-"))
        (self.root / "tools" / "tasks").mkdir(parents=True)
        (self.root / "tools" / "tasks" / "schema.yaml").write_text(
            "departments:\n  roots: [departments]\n  marker: box.yaml\n  projects_dir: projects\n",
            encoding="utf-8")
        self.dept = self.root / "departments" / "ALFA"
        (self.dept / "skills" / SKILL).mkdir(parents=True)
        (self.dept / "box.yaml").write_text("name: ALFA\nprefix: alfa\n", encoding="utf-8")
        (self.root / "skills" / "onboarding").mkdir(parents=True)
        for args in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "T"]):
            subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)
        (self.root / "README.md").write_text("x\n", encoding="utf-8")
        self.git("add", "README.md")
        self.git("commit", "-q", "-m", "start")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def write(self, rel: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("state: {}\n", encoding="utf-8")

    def test_a_department_process_lives_in_its_department_a_foundation_process_at_the_root(self):
        self.assertEqual(P.runs_dir(SKILL, "alice", self.root),
                         self.dept / "state" / SKILL / "alice")
        self.assertEqual(P.runs_dir("onboarding", "alice", self.root),
                         self.root / "state" / "onboarding" / "alice")

    def test_the_hook_stages_the_persons_own_changed_files_and_closed_runs(self):
        mine = f"departments/ALFA/state/{SKILL}/alice/2026-09-17.yaml"
        closed = f"departments/ALFA/state/{SKILL}/alice/2026-09-16.yaml"
        theirs = f"departments/ALFA/state/{SKILL}/bob/2026-09-17.yaml"
        foundation = "state/onboarding/alice/pierwszy.yaml"
        for rel in (closed,):
            self.write(rel)
        self.git("add", closed)
        self.git("commit", "-q", "-m", "a run")
        (self.root / closed).unlink()
        for rel in (mine, theirs, foundation):
            self.write(rel)
        self.assertEqual(P.stage_paths("alice", self.root), sorted([closed, mine, foundation]))
        self.assertEqual(P.stage_paths("bob", self.root), [theirs])


CHAT_A = "aaaaaaaa-1111-2222-3333-444444444444"
CHAT_B = "bbbbbbbb-1111-2222-3333-444444444444"


class WhoseRun(unittest.TestCase):
    """LABS-929: two chats of one person share the working tree, and each commit carries only the runs
    of the chat that commits — the chat the organ wrote into the run (`session`) — or of a chat that
    finished on this station; another live chat's run waits for that chat's commit."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="state-whose-")).resolve()
        (self.root / "skills" / SKILL).mkdir(parents=True)
        (self.root / "skills" / SKILL / "state.schema.yaml").write_text(SCHEMA, encoding="utf-8")
        # The station and its person, as the hook and the session register read them.
        (self.root / "CLAUDE.local.md").write_text("person: alice\nstation: st-1\n", encoding="utf-8")
        for args in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "T"]):
            subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)
        (self.root / "README.md").write_text("x\n", encoding="utf-8")
        self.git("add", "README.md")
        self.git("commit", "-q", "-m", "start")
        self.register(CHAT_A)
        self.register(CHAT_B)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def git(self, *args: str) -> str:
        return subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True,
                              text=True, encoding="utf-8").stdout

    def register(self, sid: str, finished: bool = False, station: str = "st-1", person: str = "alice") -> None:
        """The session register's entry of a chat — only the fields the hook reads."""
        path = self.root / "sessions" / "2026" / "11" / f"{sid}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\nsesja: {sid}\nosoba: {person}\nstacja: {station}\n"
                        f"zakonczona: {'true' if finished else 'false'}\n---\n", encoding="utf-8")

    def cli(self, *args: str, session: str | None = None, stdin: str = "") -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(STATE / "patch.py"), *args, "--root", str(self.root)],
                              input=stdin, capture_output=True, text=True, encoding="utf-8",
                              env=env(session), cwd=self.root)

    def start(self, day: str, session: str | None) -> str:
        """A run of the example process started by a chat (or outside any); its repository path."""
        proc = self.cli(SKILL, "--run", day, "--reset", session=session,
                        stdin=f"state: {{date: {day}, step: start, queue: {{}}}}\n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return f"state/{SKILL}/alice/{day}.yaml"

    def doc(self, rel: str) -> dict:
        return P.minischema.load_yaml((self.root / rel).read_text(encoding="utf-8"))

    def test_the_organ_names_the_chat_that_wrote_the_run_last(self):
        run = self.start("2026-11-16", CHAT_A)
        self.assertEqual(self.doc(run)[P.SESSION_KEY], CHAT_A)
        proc = self.cli(SKILL, "--run", "2026-11-16", session=CHAT_B, stdin="state: {step: kolejka}\n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.doc(run)[P.SESSION_KEY], CHAT_B)          # the chat that took the run over
        proc = self.cli(SKILL, "--run", "2026-11-16", stdin="state: {step: przeglad}\n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn(P.SESSION_KEY, self.doc(run))                  # written outside any session
        proc = self.cli(SKILL, "--run", "2026-11-16", session=CHAT_A, stdin=f"session: {CHAT_B}\n")
        self.assertNotEqual(proc.returncode, 0)                        # a patch cannot name the writer
        self.assertIn("set by this script", proc.stderr)

    def test_a_run_whose_chat_cannot_be_told_stays_and_is_named(self):
        outside = self.start("2026-11-15", None)                          # no `session`
        stranger = self.start("2026-11-16", "cccccccc-0000-0000-0000-000000000000")   # not in the register
        elsewhere = self.start("2026-11-17", "dddddddd-0000-0000-0000-000000000000")
        self.register("dddddddd-0000-0000-0000-000000000000", finished=True, station="st-2")
        self.assertEqual(P.stage_plan("alice", self.root, CHAT_A), ([], sorted([outside, stranger, elsewhere])))
        # A commit outside any session carries what was written outside one.
        self.assertEqual(P.stage_plan("alice", self.root, None), ([outside], sorted([stranger, elsewhere])))


if __name__ == "__main__":
    unittest.main()
