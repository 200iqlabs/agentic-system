"""Tests for the check of a registry that takes no tasks — run with
`tools/py -m unittest tools/tasks/test_registry_closed.py`.

Each test builds a throwaway repository with a task registry and one entity and runs the real
script on it, the way the linter does. What is checked is what the linter would show: an ERROR
for a task file lying straight in a closed registry, and nothing for the registry's other files —
the generated index, its README, the archive — nor for an entity's task, nor for a registry the
contract leaves open.
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "registry_closed.py"

CONTRACT = "id_prefix: TST\nregistry_path: context/tasks\nentity_dir_name: tasks\narchive_dir: _archive\n"


def task(id_: str) -> str:
    return (f"---\nid: {id_}\ntitle: \"Zadanie {id_}\"\nowner: alice\nstatus: todo\npriority: normal\n"
            "created: 2026-10-12\n---\n\nTreść.\n")


class RegistryClosedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.write("context/tasks/_index.md", "# Indeks\n")
        self.write("context/tasks/README.md", "# Rejestr\n")
        self.write("context/tasks/_archive/stare.md", task("TST-1"))
        self.write("departments/DEPT/tasks/encji.md", task("TST-2"))

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def run_check(self, contract: str) -> subprocess.CompletedProcess:
        self.write("tools/tasks/schema.yaml", contract)
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root)],
                              capture_output=True, text=True, encoding="utf-8")

    def test_a_task_straight_in_a_closed_registry_is_an_error(self):
        self.write("context/tasks/nowe-zadanie.md", task("TST-3"))
        done = self.run_check(CONTRACT + "registry_takes_tasks: false\n")
        self.assertEqual(done.returncode, 1, done.stderr)
        lines = done.stdout.splitlines()
        self.assertEqual(len(lines), 1, done.stdout)
        level, check, path, message = lines[0].split("\t")
        self.assertEqual((level, check, path), ("ERROR", "registry-task", "context/tasks/nowe-zadanie.md"))
        self.assertIn("git mv", message)

    def test_the_index_readme_archive_and_entity_tasks_are_left_alone(self):
        done = self.run_check(CONTRACT + "registry_takes_tasks: false\n")
        self.assertEqual((done.returncode, done.stdout), (0, ""), done.stderr)

    def test_an_open_registry_takes_tasks_as_in_the_template(self):
        self.write("context/tasks/nowe-zadanie.md", task("TST-3"))
        for contract in (CONTRACT, CONTRACT + "registry_takes_tasks: true\n"):
            with self.subTest(contract=contract):
                done = self.run_check(contract)
                self.assertEqual((done.returncode, done.stdout), (0, ""), done.stderr)

    def test_an_unreadable_contract_stops_the_check(self):
        done = self.run_check("registry_path: [\n")
        self.assertEqual(done.returncode, 2)
        self.assertIn("cannot read the task contract", done.stderr)


if __name__ == "__main__":
    unittest.main()
