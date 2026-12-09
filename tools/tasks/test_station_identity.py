"""Tests for station_identity.py — run with `tools/py -m unittest tools/tasks/test_station_identity.py`.

Each test builds a throwaway git repository with, or without, a station identity file.
The daily report is run once through its command line against the neutral task
contract, so what is checked is the owner a person actually gets when they type `/today`
with no argument.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
# The neutral task contract the tests were written for: the neutral copy in tools/_neutral/ keeps it,
# and the contract beside this file is this repository's own, which the tools read by default.
NEUTRAL_SCHEMA = HERE.parents[1] / "tools" / "_neutral" / "tools" / "tasks" / "schema.yaml"
sys.path.insert(0, str(HERE))
import station_identity as station  # noqa: E402

SCHEMA = {"owners": ["alice", "bob", "shared"], "default_owner": "alice",
          "shared_owner": "shared"}


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


class StationFixture(unittest.TestCase):
    def setUp(self):
        # A session in the cloud may set the variable for real; every case starts without it.
        self.saved_env = os.environ.pop(station.PERSON_ENV, None)
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        self.repo = self.base / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "Alice")
        git(self.repo, "config", "user.email", "alice@example.com")
        (self.repo / ".gitignore").write_text(f"{station.IDENTITY_FILE}\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "seed")

    def tearDown(self):
        self.tmp.cleanup()
        os.environ.pop(station.PERSON_ENV, None)
        if self.saved_env is not None:
            os.environ[station.PERSON_ENV] = self.saved_env

    def station(self, text: str, root: Path | None = None) -> Path:
        path = (root or self.repo) / station.IDENTITY_FILE
        path.write_text(text, encoding="utf-8")
        return path


class FindIdentityTest(StationFixture):
    def test_person_line_among_the_persons_own_notes(self):
        path = self.station("# My notes\n\nKeep answers short.\n\nperson: bob\n")
        self.assertEqual(station.find_identity(self.repo), (path.resolve(), "bob"))

    def test_no_file_names_nobody(self):
        self.assertEqual(station.find_identity(self.repo), (None, None))

    def test_a_file_without_the_line_names_nobody(self):
        self.station("Only notes here; person is mentioned but not as the line.\n")
        self.assertEqual(station.find_identity(self.repo), (None, None))

    def test_linked_worktree_reads_the_main_trees_file(self):
        path = self.station("person: bob\n")
        sibling = self.base / "sibling"
        git(self.repo, "worktree", "add", "-q", str(sibling))
        self.assertEqual(station.find_identity(sibling), (path.resolve(), "bob"))

    def test_outside_git_is_an_error_for_the_reader(self):
        with self.assertRaises(station.StationError):
            station.find_identity(self.base)

    def test_the_variable_names_the_person_with_no_file(self):
        os.environ[station.PERSON_ENV] = "bob"
        self.assertEqual(station.find_identity(self.repo), (None, "bob"))
        self.assertEqual(station.source_of(None), "$STATION_PERSON")

    def test_the_variable_wins_over_the_file(self):
        path = self.station("person: alice\n")
        os.environ[station.PERSON_ENV] = "bob"
        self.assertEqual(station.find_identity(self.repo), (None, "bob"))
        os.environ[station.PERSON_ENV] = "  "
        self.assertEqual(station.find_identity(self.repo), (path.resolve(), "alice"),
                         "a blank variable is no variable")


class FindStationTest(StationFixture):
    def test_the_station_line_beside_the_person_line(self):
        path = self.station("person: bob\nstation: bobs-laptop\n")
        self.assertEqual(station.find_station(self.repo), (path.resolve(), "bobs-laptop"))
        self.assertEqual(station.find_identity(self.repo), (path.resolve(), "bob"))

    def test_a_file_without_the_line_names_no_station(self):
        self.station("person: bob\n")
        self.assertEqual(station.find_station(self.repo), (None, None))

    def test_linked_worktree_reads_the_main_trees_station(self):
        path = self.station("person: bob\nstation: bobs-laptop\n")
        sibling = self.base / "sibling"
        git(self.repo, "worktree", "add", "-q", str(sibling))
        self.assertEqual(station.find_station(sibling), (path.resolve(), "bobs-laptop"))
        self.assertEqual(station.person_and_station(sibling), ("bob", "bobs-laptop"))

    def test_both_in_one_pass_give_what_the_two_readers_give(self):
        self.assertEqual(station.person_and_station(self.repo), (None, None))
        self.station("person: bob\n")
        self.assertEqual(station.person_and_station(self.repo), ("bob", None))
        self.station("station: bobs-laptop\nperson: bob\n")
        self.assertEqual(station.person_and_station(self.repo), ("bob", "bobs-laptop"))
        with self.assertRaises(station.StationError):
            station.person_and_station(self.base)
        os.environ[station.PERSON_ENV] = "alice"
        self.assertEqual(station.person_and_station(self.repo), ("alice", "bobs-laptop"),
                         "the variable names the person; the machine's name stays the file's")


class ResolveOwnerTest(StationFixture):
    def test_explicit_id_wins_and_is_left_to_the_caller_to_validate(self):
        self.station("person: bob\n")
        self.assertEqual(station.resolve_owner("zoe", SCHEMA, self.repo), ("zoe", "explicit"))

    def test_station_wins_over_the_default(self):
        self.station("person: bob\n")
        self.assertEqual(station.resolve_owner(None, SCHEMA, self.repo), ("bob", "station"))

    def test_no_station_falls_back_to_the_default(self):
        self.assertEqual(station.resolve_owner(None, SCHEMA, self.repo),
                         ("alice", "default_owner"))

    def test_outside_git_falls_back_to_the_default(self):
        self.assertEqual(station.resolve_owner(None, SCHEMA, self.base),
                         ("alice", "default_owner"))

    def test_unknown_station_id_is_an_error_naming_the_file_not_a_fallback(self):
        self.station("person: zoe\n")
        with self.assertRaises(station.StationError) as caught:
            station.resolve_owner(None, SCHEMA, self.repo)
        self.assertIn(station.IDENTITY_FILE, str(caught.exception))
        self.assertIn("zoe", str(caught.exception))

    def test_the_variable_wins_over_the_file_and_the_default(self):
        self.station("person: bob\n")
        os.environ[station.PERSON_ENV] = "alice"
        self.assertEqual(station.resolve_owner(None, SCHEMA, self.repo), ("alice", "station"))
        os.environ[station.PERSON_ENV] = "bob"
        self.assertEqual(station.resolve_owner(None, SCHEMA, self.base), ("bob", "station"),
                         "outside git the variable still names the person")

    def test_unknown_id_in_the_variable_is_an_error_naming_the_variable(self):
        self.station("person: bob\n")
        os.environ[station.PERSON_ENV] = "zoe"
        with self.assertRaises(station.StationError) as caught:
            station.resolve_owner(None, SCHEMA, self.repo)
        self.assertIn("$STATION_PERSON", str(caught.exception))
        self.assertNotIn(station.IDENTITY_FILE, str(caught.exception))
        os.environ[station.PERSON_ENV] = "shared"
        with self.assertRaises(station.StationError) as caught:
            station.resolve_owner(None, SCHEMA, self.repo)
        self.assertIn("shared owner", str(caught.exception))
        self.assertIn("STATION_PERSON", str(caught.exception))

    def test_shared_owner_on_the_station_is_an_error(self):
        self.station("person: shared\n")
        with self.assertRaises(station.StationError) as caught:
            station.resolve_owner(None, SCHEMA, self.repo)
        self.assertIn("shared owner", str(caught.exception))


class DailyReportTest(StationFixture):
    """`/today` with no argument, through the generator's command line."""

    def report(self, *extra: str, person: str | None = None) -> subprocess.CompletedProcess:
        (self.repo / "context" / "tasks").mkdir(parents=True, exist_ok=True)
        env = {k: v for k, v in os.environ.items() if k != station.PERSON_ENV}
        if person is not None:
            env[station.PERSON_ENV] = person
        return subprocess.run(
            [sys.executable, str(HERE / "regen_today.py"), "--root", str(self.repo),
             "--schema", str(NEUTRAL_SCHEMA), "--date", "2026-09-29", *extra],
            capture_output=True, text=True, encoding="utf-8", env=env)

    def test_no_argument_builds_the_station_persons_report(self):
        self.station("person: bob\n")
        done = self.report()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Bob", done.stdout.splitlines()[0])

    def test_no_station_builds_the_default_owners_report(self):
        done = self.report()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Alice", done.stdout.splitlines()[0])

    def test_an_argument_wins_over_the_station(self):
        self.station("person: bob\n")
        done = self.report("--owner", "alice")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Alice", done.stdout.splitlines()[0])

    def test_unknown_station_id_stops_the_report_and_names_the_file(self):
        self.station("person: zoe\n")
        done = self.report()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(station.IDENTITY_FILE, done.stderr)
        self.assertEqual(done.stdout, "")

    def test_a_clone_with_no_station_file_takes_the_person_from_the_variable(self):
        done = self.report(person="bob")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Bob", done.stdout.splitlines()[0], "not the default owner")


if __name__ == "__main__":
    unittest.main()
