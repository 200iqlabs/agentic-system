"""Tests for block 3 of tools/hooks/pre-commit — run with `tools/py -m unittest tools/tasks/test_tasks_hook.py`.

Each test builds a throwaway repository holding the real hook, this repository's task contract
and the template's generator, and makes a real commit through it. What is checked is what this
block adds to the template's own hook: which paths count as a task change, and that the commit
carries what the commit holds, not what the shared working tree holds. The hook's other blocks
find none of their tools here and step aside.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

STATUS = "# Status\n\n## Zadania\n\n<!-- AUTO:START -->\n<!-- AUTO:END -->\n"
INDEX = "registry/task-index.md"


def task(task_id: str, title: str) -> str:
    # `open`, not `todo`: a board gives a full row only to a task in progress or blocked, and
    # these tests find a task on its board by the link in that row.
    return (f"---\nid: {task_id}\ntitle: \"{title}\"\nowner: alice\nstatus: open\n"
            "priority: normal\ncreated: 2026-09-29\n---\n\nBody.\n")


@unittest.skipIf(all(shutil.which(n) is None for n in ("python3", "python", "py")),
                 "the hook starts Python through tools/py, which finds no interpreter here")
class TasksBlockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        # tools/py and the template's launcher behind it: the hook starts Python through them,
        # and without them it reports "Python is unavailable" and steps aside.
        for rel in ("tools/hooks/pre-commit",
                    "tools/tasks/schema.yaml", "tools/py",
                    "tools/py", "tools/tasks/regen.py",
                    "tools/tasks/layout.py", "tools/tasks/task_header.py"):
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, self.root / rel)
        shutil.copytree(REPO / "tools/_vendor", self.root / "tools/_vendor",
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.write(INDEX, "# Zadania\n\n<!-- AUTO:START -->\n<!-- AUTO:END -->\n")
        # the clients the entities below are — a collection the department declares
        self.write("departments/EXAMPLE_DEPT/box.yaml", "name: EXAMPLE_DEPT\nprefix: example-dept\n"
                   "collections:\n  clients:\n    shape: folder\n    anchor: client.md\n")
        for entity in ("ALFA", "ŁÓDŹ"):
            self.write(f"departments/EXAMPLE_DEPT/clients/{entity}/status.md", STATUS)
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", "init", "--no-verify")
        self.git("config", "core.hooksPath", "tools/hooks")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def git(self, *args) -> subprocess.CompletedProcess:
        # No `-c core.quotePath=false` here: a `-c` reaches the hook through the environment,
        # and would hide the very default the hook has to override itself.
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
        env["GIT_CONFIG_GLOBAL"] = os.devnull
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                              cwd=self.root, capture_output=True, text=True, encoding="utf-8", env=env)

    def commit(self, path: str) -> subprocess.CompletedProcess:
        self.git("add", path)
        proc = self.git("commit", "-m", "work")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc

    def test_somebody_elses_untracked_task_stays_out_of_the_committed_index(self):
        self.write("departments/EXAMPLE_DEPT/clients/ALFA/tasks/theirs.md", task("REPO-7", "Theirs"))
        self.write("departments/EXAMPLE_DEPT/clients/ALFA/tasks/mine.md", task("REPO-3", "Mine"))
        self.commit("departments/EXAMPLE_DEPT/clients/ALFA/tasks/mine.md")
        committed = self.git("show", f"HEAD:{INDEX}").stdout
        self.assertIn("`REPO-3`", committed)
        self.assertNotIn("`REPO-7`", committed)
        board = self.git("show", "HEAD:departments/EXAMPLE_DEPT/clients/ALFA/status.md").stdout
        self.assertIn("(tasks/mine.md)", board)
        self.assertNotIn("theirs.md", board)
        # The working tree shows the whole picture, and the other session's file is still theirs.
        self.assertIn("`REPO-7`", (self.root / INDEX).read_text(encoding="utf-8"))
        self.assertEqual(self.git("status", "--porcelain", "--", "departments/EXAMPLE_DEPT/clients/ALFA/tasks/theirs.md").stdout,
                         "?? departments/EXAMPLE_DEPT/clients/ALFA/tasks/theirs.md\n")

    def test_a_board_committed_alone_does_not_carry_somebody_elses_task(self):
        self.write("departments/EXAMPLE_DEPT/clients/ALFA/tasks/theirs.md", task("REPO-7", "Theirs"))
        self.write("departments/EXAMPLE_DEPT/clients/ALFA/tasks/mine.md", task("REPO-3", "Mine"))
        self.commit("departments/EXAMPLE_DEPT/clients/ALFA/tasks/mine.md")
        board = self.root / "departments/EXAMPLE_DEPT/clients/ALFA/status.md"
        self.assertIn("theirs.md", board.read_text(encoding="utf-8"))
        board.write_text(board.read_text(encoding="utf-8").replace(
            "## Zadania", "| 🟢 | Sesja domknięta | — |\n\n## Zadania"), encoding="utf-8")
        self.commit("departments/EXAMPLE_DEPT/clients/ALFA/status.md")
        committed = self.git("show", "HEAD:departments/EXAMPLE_DEPT/clients/ALFA/status.md").stdout
        self.assertIn("Sesja domknięta", committed)
        self.assertIn("(tasks/mine.md)", committed)
        self.assertNotIn("theirs.md", committed)

    def test_a_commit_left_with_nothing_but_somebody_elses_work_is_named(self):
        self.write("departments/EXAMPLE_DEPT/clients/ALFA/tasks/theirs.md", task("REPO-7", "Theirs"))
        self.write("departments/EXAMPLE_DEPT/clients/ALFA/tasks/mine.md", task("REPO-3", "Mine"))
        self.commit("departments/EXAMPLE_DEPT/clients/ALFA/tasks/mine.md")
        self.commit(INDEX)
        proc = self.git("log", "-1", "--format=%s")
        self.assertEqual(proc.stdout.strip(), "work")
        self.assertEqual(self.git("rev-parse", "HEAD^{tree}").stdout,
                         self.git("rev-parse", "HEAD~1^{tree}").stdout)

    def test_the_warning_names_what_the_commit_lacks(self):
        self.write("departments/EXAMPLE_DEPT/clients/ALFA/tasks/theirs.md", task("REPO-7", "Theirs"))
        self.write("departments/EXAMPLE_DEPT/clients/ALFA/tasks/mine.md", task("REPO-3", "Mine"))
        self.commit("departments/EXAMPLE_DEPT/clients/ALFA/tasks/mine.md")
        proc = self.commit(INDEX)
        self.assertIn("this commit records nothing", proc.stderr)

    def test_a_task_in_an_entity_named_with_a_polish_letter_regenerates_its_board(self):
        self.write("departments/EXAMPLE_DEPT/clients/ŁÓDŹ/tasks/plan.md", task("REPO-3", "Plan"))
        self.commit("departments/EXAMPLE_DEPT/clients/ŁÓDŹ/tasks/plan.md")
        self.assertIn("(tasks/plan.md)", self.git("show", "HEAD:departments/EXAMPLE_DEPT/clients/ŁÓDŹ/status.md").stdout)
        self.assertIn("`REPO-3`", self.git("show", f"HEAD:{INDEX}").stdout)
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no").stdout, "")

    def test_somebody_elses_uncommitted_generator_and_contract_stay_out_of_the_commit(self):
        # 07.10.2026: another session's uncommitted change to the generator and the contract put
        # 18 boards and the registry index, in a format nobody had committed, into a commit of
        # one task. The commit is regenerated by the generator and the contract it holds.
        for rel, old, new in (("tools/tasks/regen.py", 'DEFAULT_BOARD_ROW_STATUSES = ("open", "blocked")',
                               'DEFAULT_BOARD_ROW_STATUSES = ("blocked",)'),
                              ("tools/tasks/schema.yaml", '"| ID | State |', '"| NEW ID | State |')):
            path = self.root / rel
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text.count(old), 1, f"{old!r} in {rel}")
            path.write_text(text.replace(old, new), encoding="utf-8")
        self.write("departments/EXAMPLE_DEPT/clients/ALFA/tasks/mine.md", task("REPO-3", "Mine"))
        self.commit("departments/EXAMPLE_DEPT/clients/ALFA/tasks/mine.md")
        board = self.git("show", "HEAD:departments/EXAMPLE_DEPT/clients/ALFA/status.md").stdout
        self.assertIn("(tasks/mine.md)", board)
        self.assertNotIn("NEW ID", board)
        self.assertEqual(self.git("status", "--porcelain", "--untracked-files=no").stdout,
                         " M tools/tasks/regen.py\n M tools/tasks/schema.yaml\n")

    @unittest.skip("(b) wyłączenie folderu `.template` działu ustawia nasz hak (HOOK_TASKS_EXCLUDE); hak fundamentu, który jedzie w wydaniu, go nie ustawia")
    def test_a_task_of_the_template_leaves_this_registry_alone(self):
        # The template's example entity carries tasks of the template's own registry.
        before = self.git("rev-parse", f"HEAD:{INDEX}").stdout
        self.write("departments/EXAMPLE_DEPT/.template/context/projects/EXAMPLE/tasks/example.md", task("REPO-9", "Example"))
        proc = self.commit("departments/EXAMPLE_DEPT/.template/context/projects/EXAMPLE/tasks/example.md")
        self.assertNotIn("regenerating task registry", proc.stdout + proc.stderr)
        self.assertEqual(self.git("rev-parse", f"HEAD:{INDEX}").stdout, before)

    def test_a_field_validator_that_will_not_load_lets_the_commit_through_with_a_warning(self):
        # The contract names a validator whose module fails on import: the generator stops with
        # code 2, the hook warns and the commit goes on, with the index as it was.
        schema = self.root / "tools/tasks/schema.yaml"
        schema.write_text(schema.read_text(encoding="utf-8").rstrip("\n") + "\n\n"
                          "field_validators:\n  remind:\n    module: tools/acme/remind.py\n"
                          "    function: remind_errors\n    settings: reminders\n"
                          "reminders:\n  lead_days: 3\n", encoding="utf-8")
        self.write("tools/acme/remind.py", "raise RuntimeError('half-edited')\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "validator", "--no-verify")
        before = self.git("rev-parse", f"HEAD:{INDEX}").stdout
        self.write("departments/EXAMPLE_DEPT/clients/ALFA/tasks/mine.md", task("REPO-3", "Mine"))
        proc = self.commit("departments/EXAMPLE_DEPT/clients/ALFA/tasks/mine.md")
        self.assertIn("regen.py failed", proc.stderr)
        self.assertEqual(self.git("rev-parse", f"HEAD:{INDEX}").stdout, before)
        self.assertEqual(self.git("log", "-1", "--format=%s").stdout.strip(), "work")


if __name__ == "__main__":
    unittest.main()
