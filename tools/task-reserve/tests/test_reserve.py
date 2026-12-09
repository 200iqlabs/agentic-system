"""Tests of tools/task-reserve/reserve.py against throwaway repositories.

Every case builds a bare origin and stations cloned from it — never the real origin. The
race between two stations is staged in process: the test runs the other station's push in
the moment between our fetch and our push.

    tools/py -m unittest discover -s tools/task-reserve/tests
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent
REPO = TOOL.parents[1]
SCRIPT = TOOL / "reserve.py"
TASK_IDS = REPO / "tools" / "sync-git" / "task_ids.py"
sys.path.insert(0, str(TOOL))

NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}
GIT_REPO_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                 "GIT_COMMON_DIR", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_PREFIX")
SETTINGS_VARS = ("TASK_RESERVE_REMOTE", "TASK_RESERVE_BRANCH", "TASK_RESERVE_SCHEMA",
                 "TASK_RESERVE_MAX_ATTEMPTS", "TASK_RESERVE_NETWORK_TIMEOUT", "TASK_RESERVE_PAUSE",
                 "TASK_RESERVE_EVENTS_APPEND", "TASK_RESERVE_MESSAGE_CHECK")

SCHEMA = """\
id_prefix: TST
required_fields: [id, title, owner, status, priority, created]
owners: [t, u]
statuses: [todo, open, blocked, done]
priorities: [urgent, high, normal, low]
forbidden_fields:
  entity: encja wynika ze ścieżki pliku
registry_path: context/tasks
entity_dir_name: tasks
archive_dir: _archive
entity_roots: [projekty]
"""

RECORD = """\
import os, sys
data = sys.stdin.read()
with open(os.environ["EVENTS_LOG"], "a", encoding="utf-8") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n" + data + "\\n---\\n")
"""

# A message check that records what it saw in the index and refuses like the commit-msg hook.
REFUSE = """\
import os, subprocess, sys
seen = subprocess.run(["git", "diff", "--cached", "--name-only"], capture_output=True, text=True).stdout
with open(os.environ["SEEN_FILE"], "w", encoding="utf-8") as f:
    f.write(seen)
print("brak dopisku dla właściciela", file=sys.stderr)
sys.exit(3)
"""


def task(tid: str, title: str = "", body: str = "Treść zadania.\n") -> str:
    title = title or f"zadanie {tid}"
    return (f"---\nid: {tid}\ntitle: \"{title}\"\nowner: t\nstatus: todo\npriority: normal\n"
            f"created: 2026-10-06\n---\n\n{body}")


def rmtree(path: Path) -> None:
    def onerror(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    shutil.rmtree(path, onerror=onerror)


def break_origin_ref(r: "Repos", station: Path) -> None:
    """The station's `refs/remotes/origin/<branch>` as a loose ref to a commit the repository does
    not have — a mandatory source of the number that exists and cannot be read."""
    r.git(station, "pack-refs", "--all")
    ref = station / ".git" / "refs" / "remotes" / "origin" / r.branch
    ref.parent.mkdir(parents=True, exist_ok=True)
    ref.write_text("1" * 40 + "\n", encoding="ascii")


class Repos:
    """A bare origin with its main branch (`master` unless a case names another) and stations
    cloned from it. The environment names the same branch through DEPLOYMENT_MAIN_BRANCH, so the
    tool never takes it from the repository's own `tools/deployment/deployment.yaml`."""

    def __init__(self, base: Path, branch: str = "master"):
        self.base = base
        self.branch = branch
        self.gitconfig = base / "gitconfig"
        self.gitconfig.write_text("[user]\n\tname = Test\n\temail = test@example.test\n"
                                  f"[init]\n\tdefaultBranch = {branch}\n[core]\n\tautocrlf = false\n",
                                  encoding="utf-8")
        self.origin = base / "origin.git"
        self.git(base, "init", "-q", "--bare", "-b", branch, str(self.origin))
        seed = self.clone("seed")
        self.write(seed, "tools/tasks/schema.yaml", SCHEMA)
        self.write(seed, "context/tasks/pierwsze.md", task("TST-1"))
        self.write(seed, "projekty/ALFA/tasks/trzecie.md", task("TST-3"))
        self.write(seed, "projekty/ALFA/tasks/_archive/siodme.md", task("TST-7"))
        self.write(seed, "projekty/ALFA/status.md", "# ALFA\n\n- TST-3 w toku\n- TST-80 to inny numer\n")
        self.write(seed, ".template/projekty/WZOR/tasks/wzor.md", task("TST-50"))
        self.write(seed, "a.txt", "alpha\n")
        self.commit(seed, "seed")
        self.git(seed, "push", "-q", "origin", f"HEAD:{branch}")

    def env(self) -> dict:
        env = {k: v for k, v in os.environ.items() if k not in GIT_REPO_VARS and k not in SETTINGS_VARS}
        env.update(GIT_CONFIG_GLOBAL=str(self.gitconfig), GIT_CONFIG_NOSYSTEM="1", LC_ALL="C",
                   GIT_TERMINAL_PROMPT="0", TASK_RESERVE_PAUSE="0", DEPLOYMENT_MAIN_BRANCH=self.branch)
        return env

    def git(self, cwd: Path, *args: str, ok: bool = True) -> str:
        r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=self.env(), **NO_WINDOW)
        if ok and r.returncode != 0:
            raise AssertionError(f"git {' '.join(args)} in {cwd}: {r.stderr}")
        # rstrip only: the first line of `status --porcelain` starts with a meaningful space
        return r.stdout.rstrip()

    def clone(self, name: str, *extra: str) -> Path:
        path = self.base / name
        self.git(self.base, "clone", "-q", *extra, str(self.origin), str(path))
        return path

    @staticmethod
    def write(repo: Path, rel: str, text: str) -> Path:
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode("utf-8"))
        return p

    @staticmethod
    def read(repo: Path, rel: str) -> str:
        return (repo / rel).read_bytes().decode("utf-8")

    def commit(self, repo: Path, message: str) -> str:
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", message)
        return self.git(repo, "rev-parse", "HEAD")

    def push_other(self, station: Path, rel: str, text: str, message: str = "other") -> str:
        """The other station brings itself up to origin and pushes one file."""
        self.git(station, "pull", "-q", "--ff-only", "origin", self.branch)
        self.write(station, rel, text)
        self.git(station, "add", "--", rel)
        self.git(station, "commit", "-q", "-m", message, "--", rel)
        self.git(station, "push", "-q", "origin", f"HEAD:{self.branch}")
        return self.git(station, "rev-parse", "HEAD")

    def origin_files(self, ref: str | None = None) -> list[str]:
        return self.git(self.origin, "ls-tree", "-r", "--name-only", ref or self.branch).splitlines()

    def origin_show(self, rel: str, ref: str | None = None) -> str:
        return self.git(self.origin, "show", f"{ref or self.branch}:{rel}")

    def origin_ids(self) -> list[str]:
        ids = []
        for path in self.origin_files():
            if "/tasks/" in "/" + path and path.endswith(".md") and not path.startswith(".template/"):
                for line in self.origin_show(path).splitlines():
                    if line.startswith("id: "):
                        ids.append(line[4:].strip())
        return ids


class Base(unittest.TestCase):
    BRANCH = "master"   # the origin's main branch in the case

    def setUp(self) -> None:
        import reserve  # noqa: PLC0415 — the module under test; a missing one fails every case
        self.R = reserve
        saved_env = dict(os.environ)

        def restore_env():
            os.environ.clear()
            os.environ.update(saved_env)

        self.addCleanup(restore_env)
        self.tmp = Path(tempfile.mkdtemp(prefix="trs-"))
        self.addCleanup(rmtree, self.tmp)
        self.r = Repos(self.tmp, self.BRANCH)
        self.a = self.r.clone("a")
        self.b = self.r.clone("b")
        self.events = self.tmp / "events.log"
        (self.tmp / "record.py").write_text(RECORD, encoding="utf-8")
        env = self.r.env()
        os.environ.clear()
        os.environ.update(env)
        os.environ["TASK_RESERVE_EVENTS_APPEND"] = str(self.tmp / "record.py")
        os.environ["EVENTS_LOG"] = str(self.events)

    # ── helpers ──

    def settings(self, **over):
        s = self.R.load_settings()
        for key, value in over.items():
            setattr(s, key, value)
        return s

    def claim(self, station: Path, *paths: str, **kw):
        kw.setdefault("settings", self.settings())
        return self.R.claim(station, list(paths), **kw)

    def cli(self, station: Path, *args: str, extra_env: dict | None = None) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env.update(extra_env or {})
        return subprocess.run([sys.executable, str(SCRIPT), *args, "--root", str(station)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              env=env, cwd=str(station), timeout=180, **NO_WINDOW)

    def recorded(self) -> list[str]:
        if not self.events.exists():
            return []
        return [e.strip() for e in self.events.read_text(encoding="utf-8").split("\n---\n") if e.strip()]

    def head(self, station: Path) -> str:
        return self.r.git(station, "rev-parse", "HEAD")

    def origin_head(self) -> str:
        return self.r.git(self.r.origin, "rev-parse", self.r.branch)

    def patch_id(self, repo: Path, sha: str) -> str:
        diff = subprocess.run(["git", "show", "--format=", sha], cwd=str(repo), capture_output=True,
                              env=self.r.env(), **NO_WINDOW).stdout
        out = subprocess.run(["git", "patch-id", "--stable"], cwd=str(repo), input=diff,
                             capture_output=True, env=self.r.env(), **NO_WINDOW).stdout.decode()
        return out.split()[0]


class SubjectLengthTest(Base):
    """The subject of the reservation commit fits the length standard; what was cut
    stays in the body, since the commit skips the hooks and nothing else holds it to the limit."""

    def render(self, title, message=None):
        item = self.R.Item(path="E/tasks/x.md", was="TST-1", id="TST-1", title=title)
        return self.R.render_message(message, [item], "EXAMPLE_DEPARTMENT", self.settings())

    def test_a_short_title_leaves_the_subject_as_the_template_gives_it(self):
        message = self.render("Krótki tytuł")
        self.assertEqual(message.count("\n\n"), 0)
        self.assertIn("Krótki tytuł", message)

    def test_a_long_title_is_cut_in_the_subject_and_whole_in_the_body(self):
        title = "Bardzo długi tytuł zadania, " * 6
        message = self.render(title.strip())
        subject, _, body = message.partition("\n\n")
        self.assertLessEqual(len(subject), 100)
        self.assertIn("…", subject)
        self.assertIn(title.strip(), body)

    def test_a_long_subject_given_by_the_caller_is_cut_the_same_way(self):
        message = self.render("Tytuł", "docs(X): " + "efekt " * 40)
        subject, _, body = message.partition("\n\n")
        self.assertLessEqual(len(subject), 100)
        self.assertIn("efekt " * 5, body)


class NextTest(Base):
    def test_next_counts_origin_head_and_working_tree(self):
        self.r.push_other(self.b, "projekty/BETA/tasks/ich-osme.md", task("TST-8"))
        self.r.write(self.a, "projekty/ALFA/tasks/innej-sesji.md", task("TST-9"))
        p = self.cli(self.a, "next")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "TST-10")

    def test_next_without_origin_uses_the_local_view_and_says_so(self):
        self.r.git(self.a, "remote", "set-url", "origin", str(self.tmp / "nie-ma.git"))
        self.r.write(self.a, "projekty/ALFA/tasks/osme.md", task("TST-8"))
        p = self.cli(self.a, "next")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.strip(), "TST-9")
        self.assertIn("widoku lokalnego", p.stderr)

    def test_template_and_files_outside_tasks_do_not_count(self):
        self.r.write(self.a, "notatki/opis.md", task("TST-60"))
        p = self.cli(self.a, "next", "--no-fetch")
        self.assertEqual(p.stdout.strip(), "TST-8", p.stderr)

    def test_a_contract_key_in_an_unknown_shape_refuses_with_code_2(self):
        """The contract is read through task_header.load_contract: a key the generator and the
        linter refuse is refused here too, in their words, before any number is counted."""
        self.r.write(self.a, "tools/tasks/schema.yaml", SCHEMA + "repeats: [weekly]\n")
        p = self.cli(self.a, "next", "--no-fetch")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertEqual(p.stdout.strip(), "")
        self.assertIn("`repeats`: `weekly` is not one of", p.stderr)

    def test_a_contract_without_report_labels_is_taken_as_before(self):
        self.r.write(self.a, "tools/tasks/schema.yaml", SCHEMA + "reminders: {lead_days: 3}\n")
        p = self.cli(self.a, "next", "--no-fetch")
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "TST-8"), p.stderr)

    # The sources of the number are id_alloc.taken_ids (D1 of `mechanizmy-rejestru-dla-instancji`).

    def test_next_skips_a_number_on_another_local_branch(self):
        self.r.git(self.a, "checkout", "-q", "-b", "boczna")
        self.r.write(self.a, "projekty/ALFA/tasks/boczne.md", task("TST-12"))
        self.r.commit(self.a, "zadanie na gałęzi bocznej")
        self.r.git(self.a, "checkout", "-q", self.r.branch)
        p = self.cli(self.a, "next", "--no-fetch")
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "TST-13"), p.stderr)

    def test_next_skips_a_task_of_an_entity_that_exists_only_on_the_origin(self):
        self.r.push_other(self.b, "dzialy/NOWY/tasks/daleko.md", task("TST-20"))
        p = self.cli(self.a, "next")
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "TST-21"), p.stderr)

    def test_next_refuses_when_the_origin_ref_points_at_a_missing_commit(self):
        break_origin_ref(self.r, self.a)
        p = self.cli(self.a, "next", "--no-fetch")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertEqual(p.stdout.strip(), "")
        self.assertIn("origin/master", p.stderr)


class ClaimTest(Base):
    NEW = "projekty/ALFA/tasks/nowe-zadanie.md"

    def test_free_number_pushes_only_the_task_file_and_moves_the_branch(self):
        tip = self.origin_head()
        self.r.write(self.a, "a.txt", "alpha — praca innej sesji w toku\n")
        self.r.write(self.a, "obce.md", "nieśledzony plik innej sesji\n")
        self.r.write(self.a, self.NEW, task("TST-8", "Nowe zadanie"))
        res = self.claim(self.a, self.NEW)
        self.assertEqual(res.code, 0, res.sentence)
        self.assertEqual(res.tasks[0].id, "TST-8")
        new_tip = self.origin_head()
        self.assertEqual(self.r.git(self.r.origin, "rev-parse", f"{new_tip}^"), tip)
        self.assertEqual(self.r.git(self.r.origin, "diff", "--name-only", tip, new_tip), self.NEW)
        self.assertEqual(self.r.git(self.r.origin, "log", "-1", "--format=%s", new_tip),
                         "docs(ALFA): założone zadanie TST-8 „Nowe zadanie”")
        self.assertEqual(self.head(self.a), new_tip)
        status = self.r.git(self.a, "status", "--porcelain", "--untracked-files=all")
        self.assertEqual(sorted(status.splitlines()), [" M a.txt", "?? obce.md"])
        self.assertEqual(self.r.read(self.a, "a.txt"), "alpha — praca innej sesji w toku\n")
        self.assertIn(f"[master {new_tip[:7]}] docs(ALFA): założone zadanie TST-8", "\n".join(res.lines))
        self.assertEqual(self.recorded(), [])

    def test_station_with_own_commit_gets_identical_patch_and_rebase_drops_it(self):
        self.r.write(self.a, "a.txt", "alpha 2\n")
        own = self.r.commit(self.a, "nasz commit")
        self.r.push_other(self.b, "b.txt", "beta\n")
        self.r.write(self.a, self.NEW, task("TST-8"))
        res = self.claim(self.a, self.NEW)
        self.assertEqual(res.code, 0, res.sentence)
        reservation = self.origin_head()
        local = self.head(self.a)
        self.assertNotEqual(local, reservation)
        self.assertEqual(self.r.git(self.a, "rev-parse", f"{local}^"), own)
        self.assertEqual(self.patch_id(self.a, local), self.patch_id(self.a, reservation))
        self.assertEqual(self.r.git(self.a, "status", "--porcelain"), "")
        forecast = subprocess.run([sys.executable, str(TASK_IDS), "collisions", "--against", "origin/master"],
                                  cwd=str(self.a), capture_output=True, text=True, encoding="utf-8",
                                  env=self.r.env(), **NO_WINDOW)
        self.assertEqual(forecast.returncode, 0, forecast.stdout + forecast.stderr)
        self.r.git(self.a, "rebase", "-q", "origin/master")
        self.assertEqual(self.r.git(self.a, "log", "--format=%s", "origin/master..HEAD").splitlines(),
                         ["nasz commit"])
        subjects = self.r.git(self.a, "log", "--format=%s").splitlines()
        self.assertEqual(subjects.count("docs(ALFA): założone zadanie TST-8 „zadanie TST-8”"), 1)
        self.assertEqual(self.r.git(self.a, "ls-files", "--", self.NEW), self.NEW)

    def test_race_two_stations_same_number_renumbers_once(self):
        self.r.write(self.a, self.NEW, task("TST-8"))
        theirs = "projekty/BETA/tasks/ich-zadanie.md"
        calls = []

        def other_station_wins(attempt):
            calls.append(attempt)
            if attempt == 1:
                self.r.write(self.b, theirs, task("TST-8"))
                res_b = self.claim(self.b, theirs)
                self.assertEqual(res_b.code, 0, res_b.sentence)

        res = self.claim(self.a, self.NEW, before_push=other_station_wins)
        self.assertEqual(res.code, 0, res.sentence)
        self.assertEqual(res.attempts, 2)
        self.assertEqual(res.tasks[0].id, "TST-9")
        self.assertEqual(res.tasks[0].was, "TST-8")
        self.assertIn("TST-9", res.sentence)
        ids = self.r.origin_ids()
        self.assertEqual(sorted(ids), ["TST-1", "TST-3", "TST-7", "TST-8", "TST-9"])
        self.assertIn("id: TST-8", self.r.origin_show(theirs))
        self.assertIn("id: TST-9", self.r.origin_show(self.NEW))
        self.assertIn("id: TST-9", self.r.read(self.a, self.NEW))
        message = self.r.git(self.r.origin, "log", "-1", "--format=%B", "master")
        self.assertIn("Rezerwacja numeru: TST-8 zajęty na originie — zadanie dostało TST-9.", message)

    def test_a_number_held_only_by_its_own_path_is_reserved_even_from_another_branch(self):
        self.r.git(self.a, "checkout", "-q", "-b", "szkic")
        self.r.write(self.a, self.NEW, task("TST-8"))
        self.r.commit(self.a, "szkic zadania")
        self.r.git(self.a, "checkout", "-q", self.r.branch)
        self.r.write(self.a, self.NEW, task("TST-8"))
        res = self.claim(self.a, self.NEW)
        self.assertEqual((res.code, res.tasks[0].id), (0, "TST-8"), res.sentence)
        self.assertIn("id: TST-8", self.r.origin_show(self.NEW))

    def test_a_number_on_another_local_branch_renumbers_the_claim(self):
        self.r.git(self.a, "checkout", "-q", "-b", "boczna")
        self.r.write(self.a, "projekty/ALFA/tasks/boczne.md", task("TST-8"))
        self.r.commit(self.a, "zadanie na gałęzi bocznej")
        self.r.git(self.a, "checkout", "-q", self.r.branch)
        self.r.write(self.a, self.NEW, task("TST-8"))
        res = self.claim(self.a, self.NEW)
        self.assertEqual((res.code, res.tasks[0].id), (0, "TST-9"), res.sentence)
        self.assertIn("id: TST-9", self.r.origin_show(self.NEW))

    def test_an_origin_ref_to_a_missing_commit_refuses_with_code_2_and_pushes_nothing(self):
        self.r.write(self.a, self.NEW, task("TST-8"))
        tip = self.origin_head()
        break_origin_ref(self.r, self.a)
        with mock.patch.object(self.R, "fetch", lambda root, s: (True, "")):
            res = self.claim(self.a, self.NEW)
        self.assertEqual(res.code, 2, res.sentence)
        self.assertEqual(self.origin_head(), tip)
        self.assertNotIn(self.NEW, self.r.origin_files())

    def test_a_source_the_reader_cannot_read_refuses_the_claim_with_code_2(self):
        """Each attempt reads the taken numbers strictly (`id_alloc.taken_ids(strict=True)`): a
        source it cannot read stops the claim before the push, never a number from fewer sources."""
        self.r.write(self.a, self.NEW, task("TST-8"))
        tip = self.origin_head()
        alloc = self.R._foundation("id_alloc", "tasks")

        def unreadable(*args, **kwargs):
            self.assertTrue(kwargs.get("strict"), kwargs)
            raise alloc.SourceUnreadable("HEAD — fatal: bad object")

        with mock.patch.object(alloc, "taken_ids", unreadable):
            res = self.claim(self.a, self.NEW)
        self.assertEqual(res.code, 2, res.sentence)
        self.assertIn("nie da się przeczytać zajętych numerów", res.sentence)
        self.assertEqual(self.origin_head(), tip)
        self.assertNotIn(self.NEW, self.r.origin_files())

    def test_race_without_new_tasks_keeps_the_number(self):
        self.r.write(self.a, self.NEW, task("TST-8"))

        def unrelated_push(attempt):
            if attempt == 1:
                self.r.push_other(self.b, "b.txt", "beta\n")

        res = self.claim(self.a, self.NEW, before_push=unrelated_push)
        self.assertEqual((res.code, res.attempts, res.tasks[0].id), (0, 2, "TST-8"), res.sentence)
        self.assertIn("b.txt", self.r.origin_files())

    def test_limit_of_attempts_is_a_clear_error_with_a_trace(self):
        self.r.write(self.a, self.NEW, task("TST-8"))
        counter = iter(range(100))

        def origin_always_moves(attempt):
            self.r.push_other(self.b, f"ruch-{next(counter)}.txt", "x\n")

        res = self.claim(self.a, self.NEW, settings=self.settings(max_attempts=3),
                         before_push=origin_always_moves)
        self.assertEqual(res.code, 2, res.sentence)
        self.assertEqual(res.attempts, 3)
        self.assertIn("3", res.sentence)
        self.assertNotIn(self.NEW, self.r.origin_files())
        self.assertTrue((self.a / self.NEW).exists())
        [entry] = self.recorded()
        self.assertIn("przebieg_synchronizacji", entry)
        self.assertIn('"wynik": "blad"', entry)
        self.assertIn('"zadanie": "TST-8"', entry)

    def test_lost_push_response_does_not_make_a_second_commit(self):
        self.r.write(self.a, self.NEW, task("TST-8"))
        real_push = self.R.push

        def push_then_lose_the_answer(root, settings, sha):
            outcome = real_push(root, settings, sha)
            self.R.push = real_push
            self.assertEqual(outcome[0], "ok")
            return "network", "Connection reset by peer"

        self.R.push = push_then_lose_the_answer
        try:
            tip = self.origin_head()
            res = self.claim(self.a, self.NEW)
        finally:
            self.R.push = real_push
        self.assertEqual(res.code, 0, res.sentence)
        self.assertEqual(self.r.git(self.r.origin, "rev-list", "--count", f"{tip}..master"), "1")
        self.assertEqual(self.head(self.a), self.origin_head())

    def test_server_refusal_stops_at_once(self):
        hook = self.r.origin / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\necho 'gałąź chroniona' >&2\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        self.r.write(self.a, self.NEW, task("TST-8"))
        res = self.claim(self.a, self.NEW)
        self.assertEqual((res.code, res.attempts), (2, 1), res.sentence)
        self.assertIn("odmow", res.sentence)

    def test_renumbering_rewrites_the_number_in_the_task_file_and_the_message(self):
        self.r.push_other(self.b, "projekty/BETA/tasks/ich-osme.md", task("TST-8"))
        self.r.write(self.a, self.NEW, task("TST-8", body="To jest TST-8, nie TST-80.\n"))
        res = self.claim(self.a, self.NEW, message="docs(ALFA): założone zadanie {id} (było TST-8)")
        self.assertEqual((res.code, res.tasks[0].id), (0, "TST-9"), res.sentence)
        text = self.r.read(self.a, self.NEW)
        self.assertIn("id: TST-9", text)
        self.assertIn("To jest TST-9, nie TST-80.", text)
        self.assertEqual(self.r.git(self.r.origin, "log", "-1", "--format=%s", "master"),
                         "docs(ALFA): założone zadanie TST-9 (było TST-9)")

    def test_task_already_committed_locally_is_refused(self):
        """A reservation carries only a task no commit has carried yet: one already committed
        locally went through the hooks with its own commit, and synchronisation settles its
        number — with a free number as much as with a taken one."""
        for taken in (False, True):
            with self.subTest(taken=taken):
                path = f"projekty/ALFA/tasks/zacommitowane-{int(taken)}.md"
                self.r.write(self.a, path, task("TST-8" if taken else "TST-20"))
                self.r.commit(self.a, f"zadanie zacommitowane przed rezerwacją {taken}")
                if taken:
                    self.r.push_other(self.b, "projekty/BETA/tasks/ich-osme.md", task("TST-8"))
                tip = self.origin_head()
                res = self.claim(self.a, path)
                self.assertEqual(res.code, 2, res.sentence)
                self.assertIn("sa-sync-git", res.sentence)
                self.assertEqual(self.origin_head(), tip)

    def test_there_is_no_way_to_add_another_file(self):
        """The reservation commit skips the hooks, so it must not be a way to put any file on
        master: the API takes task files and nothing else."""
        import inspect  # noqa: PLC0415
        self.assertEqual(list(inspect.signature(self.R.claim).parameters),
                         ["root", "paths", "message", "settings", "dry_run", "before_push"])
        self.r.write(self.a, self.NEW, task("TST-8"))
        self.r.write(self.a, "a.txt", "podrzucona treść\n")
        tip = self.origin_head()
        with self.assertRaises(TypeError):
            self.R.claim(self.a, [self.NEW], with_paths=["a.txt"], settings=self.settings())
        res = self.claim(self.a, self.NEW, "a.txt")
        self.assertEqual(res.code, 2, res.sentence)
        self.assertIn("a.txt", res.sentence)
        self.assertEqual(self.origin_head(), tip)

    def test_header_breaking_the_contract_is_refused(self):
        cases = {
            "brak owner": task("TST-8").replace("owner: t\n", ""),
            "owner spoza kontraktu": task("TST-8").replace("owner: t\n", "owner: zz\n"),
            "data spoza kalendarza": task("TST-8").replace("created: 2026-10-06", "created: 2026-02-30"),
            "pole zakazane": task("TST-8").replace("owner: t\n", "owner: t\nentity: ALFA\n"),
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.r.write(self.a, self.NEW, text)
                tip = self.origin_head()
                res = self.claim(self.a, self.NEW)
                self.assertEqual(res.code, 2, res.sentence)
                self.assertIn("łamie kontrakt", res.sentence)
                self.assertEqual(self.origin_head(), tip)
                self.assertEqual(self.r.git(self.a, "status", "--porcelain", "--", self.NEW), f"?? {self.NEW}")

    def title_limit(self) -> int:
        length = self.R._foundation("text_length", "context-lint")
        settings = length.read_settings()
        if settings.variant == "report":
            self.skipTest("the length standard only reports here")
        return settings.limit(length.TASK_TITLE)

    def test_title_over_the_length_standard_is_refused(self):
        # The reservation commit skips the hook whose block 25 halts a long new title (D8743).
        limit = self.title_limit()
        self.r.write(self.a, self.NEW, task("TST-8", "x" * (limit + 1)))
        tip = self.origin_head()
        res = self.claim(self.a, self.NEW)
        self.assertEqual(res.code, 2, res.sentence)
        self.assertIn(f"{limit + 1} znaków przy limicie {limit}", res.sentence)
        self.assertEqual(self.origin_head(), tip)
        self.assertEqual(self.r.git(self.a, "status", "--porcelain", "--", self.NEW), f"?? {self.NEW}")

    def test_title_at_the_limit_is_reserved(self):
        limit = self.title_limit()
        self.r.write(self.a, self.NEW, task("TST-8", "x" * limit))
        res = self.claim(self.a, self.NEW)
        self.assertEqual(res.code, 0, res.sentence)

    def test_tasks_directory_the_contract_does_not_allow_is_refused(self):
        stray = "notatki/tasks/zbłąkane.md"
        self.r.write(self.a, stray, task("TST-8"))
        tip = self.origin_head()
        res = self.claim(self.a, stray)
        self.assertEqual(res.code, 2, res.sentence)
        self.assertIn("nie dopuszcza", res.sentence)
        self.assertEqual(self.origin_head(), tip)

    def test_tree_with_anything_but_the_new_task_is_refused(self):
        """The last gate looks at the tree that would be committed, not at the intention: any
        path the tree changes beyond adding the reserved task file stops the run unpushed."""
        real_build = self.R.build_tree
        for name, extra_path in (("plik spoza tasks/", "a.txt"),
                                 ("drugie, niezgłoszone zadanie", "projekty/ALFA/tasks/podrzucone.md")):
            with self.subTest(name):
                def sneaky(root, base, entries, _extra=extra_path):
                    blob = self.R.hash_text(root, _extra, task("TST-30") if _extra.endswith(".md") else "x\n")
                    return real_build(root, base, {**entries, _extra: ("100644", blob)})

                self.R.build_tree = sneaky
                try:
                    self.r.write(self.a, self.NEW, task("TST-8"))
                    tip, head = self.origin_head(), self.head(self.a)
                    res = self.claim(self.a, self.NEW)
                finally:
                    self.R.build_tree = real_build
                self.assertEqual(res.code, 2, res.sentence)
                self.assertIn(extra_path, res.sentence)
                self.assertEqual((self.origin_head(), self.head(self.a)), (tip, head))

    def test_message_check_refusal_stops_before_push_and_sees_only_reservation_files(self):
        check = self.tmp / "refuse.py"
        seen = self.tmp / "seen.txt"
        check.write_text(REFUSE, encoding="utf-8")
        os.environ["TASK_RESERVE_MESSAGE_CHECK"] = str(check)
        os.environ["SEEN_FILE"] = str(seen)
        self.r.write(self.a, "a.txt", "praca innej sesji\n")
        self.r.git(self.a, "add", "a.txt")
        self.r.write(self.a, self.NEW, task("TST-8"))
        tip = self.origin_head()
        res = self.claim(self.a, self.NEW)
        self.assertEqual(res.code, 2, res.sentence)
        self.assertIn("brak dopisku dla właściciela", res.sentence + "\n".join(res.lines))
        self.assertEqual(seen.read_text(encoding="utf-8").split(), [self.NEW])
        self.assertEqual(self.origin_head(), tip)
        self.assertEqual(self.r.git(self.a, "diff", "--cached", "--name-only"), "a.txt")

    def test_tasks_of_two_scopes_are_refused(self):
        other = "context/tasks/firmowe.md"
        self.r.write(self.a, self.NEW, task("TST-8"))
        self.r.write(self.a, other, task("TST-9"))
        res = self.claim(self.a, self.NEW, other)
        self.assertEqual(res.code, 2, res.sentence)
        self.assertIn("scope", res.sentence)

    def test_registry_task_takes_the_registry_scope(self):
        other = "context/tasks/firmowe.md"
        self.r.write(self.a, other, task("TST-8", "Firmowe"))
        res = self.claim(self.a, other)
        self.assertEqual(res.code, 0, res.sentence)
        self.assertEqual(self.r.git(self.r.origin, "log", "-1", "--format=%s", "master"),
                         "docs(tasks): założone zadanie TST-8 „Firmowe”")

    def test_registry_closed_to_new_tasks_refuses_a_registry_task(self):
        self.r.write(self.a, "tools/tasks/schema.yaml", SCHEMA + "registry_takes_tasks: false\n")
        other = "context/tasks/firmowe.md"
        self.r.write(self.a, other, task("TST-8", "Firmowe"))
        tip = self.origin_head()
        res = self.claim(self.a, other)
        self.assertEqual(res.code, 2, res.sentence)
        self.assertIn("nie przyjmuje nowych zadań", res.sentence)
        self.assertEqual(self.origin_head(), tip)

    def test_a_field_validator_that_will_not_load_refuses_the_claim(self):
        """A validator of the contract that is missing is the contract's fault: no reservation
        goes ahead on it, and nothing reaches the origin."""
        self.r.write(self.a, "tools/tasks/schema.yaml", SCHEMA.replace(
            "required_fields: [id, title, owner, status, priority, created]\n",
            "required_fields: [id, title, owner, status, priority, created]\n"
            "field_validators:\n  remind: {module: tools/acme/remind.py, function: remind_errors, "
            "settings: reminders}\nreminders: {lead_days: 3}\n"))
        self.r.write(self.a, self.NEW, task("TST-8"))
        tip = self.origin_head()
        res = self.claim(self.a, self.NEW)
        self.assertEqual(res.code, 2, res.sentence)
        self.assertIn("tools/acme/remind.py", res.sentence)
        self.assertEqual(self.origin_head(), tip)

    def test_registry_closed_to_new_tasks_still_counts_and_takes_entity_tasks(self):
        """Closing the registry stops new tasks there; its tasks and its archive still hold their
        numbers, so the next number stays past them and an entity's task is reserved as before."""
        self.r.write(self.a, "tools/tasks/schema.yaml", SCHEMA + "registry_takes_tasks: false\n")
        self.r.write(self.a, "context/tasks/_archive/stare.md", task("TST-40"))
        p = self.cli(self.a, "next", "--no-fetch")
        self.assertEqual(p.stdout.strip(), "TST-41", p.stderr)
        self.r.write(self.a, self.NEW, task("TST-41"))
        res = self.claim(self.a, self.NEW)
        self.assertEqual(res.code, 0, res.sentence)
        self.assertIn(self.NEW, self.r.origin_files())

    def test_dry_run_changes_nothing(self):
        self.r.push_other(self.b, "projekty/BETA/tasks/ich-osme.md", task("TST-8"))
        self.r.write(self.a, self.NEW, task("TST-8"))
        tip, head = self.origin_head(), self.head(self.a)
        res = self.claim(self.a, self.NEW, dry_run=True)
        self.assertEqual(res.code, 0, res.sentence)
        self.assertIn("TST-9", res.sentence)
        self.assertEqual((self.origin_head(), self.head(self.a)), (tip, head))
        self.assertIn("id: TST-8", self.r.read(self.a, self.NEW))

    def test_detached_head_reserves_and_leaves_the_local_commit_to_the_agent(self):
        self.r.git(self.a, "checkout", "-q", "--detach")
        self.r.write(self.a, self.NEW, task("TST-8"))
        head = self.head(self.a)
        res = self.claim(self.a, self.NEW)
        self.assertEqual(res.code, 1, res.sentence)
        self.assertIn(self.NEW, self.r.origin_files())
        self.assertEqual(self.head(self.a), head)

    def test_second_claim_of_the_same_file_is_refused_without_a_commit(self):
        self.r.write(self.a, self.NEW, task("TST-8"))
        first = self.claim(self.a, self.NEW)
        self.assertEqual(first.code, 0, first.sentence)
        tip = self.origin_head()
        second = self.claim(self.a, self.NEW)
        self.assertEqual(second.code, 2, second.sentence)
        self.assertEqual(self.origin_head(), tip)

    def test_path_on_origin_but_not_here_is_refused_whatever_its_content(self):
        for name, theirs in (("inna treść", task("TST-8", "Zadanie drugiej stacji")),
                             ("ta sama treść", task("TST-9", "Nasze zadanie"))):
            with self.subTest(name):
                path = f"projekty/ALFA/tasks/{'inna' if 'inna' in name else 'ta-sama'}.md"
                self.r.push_other(self.b, path, theirs)
                self.r.write(self.a, path, task("TST-9", "Nasze zadanie"))
                tip = self.origin_head()
                res = self.claim(self.a, path)
                self.assertEqual(res.code, 2, res.sentence)
                self.assertIn(path, res.sentence)
                self.assertEqual(self.origin_head(), tip)

    def test_crlf_checkout_reserves_the_normalised_file(self):
        self.r.git(self.a, "config", "core.autocrlf", "true")
        self.r.write(self.a, self.NEW, task("TST-8").replace("\n", "\r\n"))
        res = self.claim(self.a, self.NEW)
        self.assertEqual(res.code, 0, res.sentence)
        self.assertNotIn("\r", self.r.origin_show(self.NEW))
        self.assertEqual(self.r.git(self.a, "status", "--porcelain"), "")


class CloudTest(Base):
    def test_cloud_session_branch_in_a_single_branch_clone(self):
        self.r.git(self.r.origin, "branch", "claude/sesja", "master")
        cloud = self.r.clone("cloud", "--single-branch", "--branch", "claude/sesja")
        self.r.write(cloud, "praca-sesji.md", "praca sesji w chmurze\n")
        self.r.commit(cloud, "praca sesji")
        self.r.push_other(self.b, "projekty/BETA/tasks/ich-osme.md", task("TST-8"))
        new = "projekty/ALFA/tasks/z-chmury.md"
        self.r.write(cloud, new, task("TST-8", "Z chmury"))
        res = self.claim(cloud, new)
        self.assertEqual(res.code, 0, res.sentence)
        self.assertEqual(res.tasks[0].id, "TST-9")
        self.assertIn(new, self.r.origin_files("master"))
        self.assertEqual(self.r.git(cloud, "rev-parse", "--abbrev-ref", "HEAD"), "claude/sesja")
        self.assertEqual(self.r.git(cloud, "status", "--porcelain"), "")
        self.r.git(cloud, "fetch", "-q", "origin", "+refs/heads/master:refs/remotes/origin/master")
        self.r.git(cloud, "merge", "-q", "--no-edit", "origin/master")
        self.r.git(cloud, "push", "-q", "origin", "HEAD:master")
        files = self.r.origin_files("master")
        self.assertEqual(files.count(new), 1)
        self.assertIn("praca-sesji.md", files)
        self.assertEqual(sorted(self.r.origin_ids()), ["TST-1", "TST-3", "TST-7", "TST-8", "TST-9"])


class SyncTest(Base):
    def test_mechanical_sync_after_a_reservation_ends_ok(self):
        """The whole road on a station: our own unpushed commit, a reservation that leaves its
        patch on the branch, then a run of the mechanical synchronisation configured as this
        repository configures it — collision forecast included. Since 11.10 the run merges origin
        with our commits instead of rebasing them (D477), so there is no commit-number plan: our
        commit and the local copy of the reservation reach origin under their own hashes, beneath
        one merge commit."""
        sys.path.insert(0, str(REPO / "tools" / "sync-mechanical"))
        import sync as S  # noqa: PLC0415

        self.r.write(self.a, "a.txt", "alpha 2\n")
        ours = self.r.commit(self.a, "nasz commit")
        self.r.push_other(self.b, "projekty/BETA/tasks/ich-osme.md", task("TST-8"))
        new = "projekty/ALFA/tasks/nowe.md"
        self.r.write(self.a, new, task("TST-8"))
        res = self.claim(self.a, new)
        self.assertEqual((res.code, res.tasks[0].id), (0, "TST-9"), res.sentence)
        old = self.head(self.a)

        cfg = S.load_config(S.DEFAULT_CONFIG)
        configured = cfg["tools"]
        task_ids = next(spec for spec in configured["collisions"] if Path(spec[0]).name == "task_ids.py")
        cfg["activity"].update({"transcripts": False, "files": False})
        cfg["generated"] = {"keep_on_merge": [], "regen": [], "scopes": []}
        cfg["tools"] = {"resolve": str(REPO / "tools" / "sync-git" / "resolve.py"),
                        "collisions": [[str(TASK_IDS), *task_ids[1:]]]}
        cfg["events"] = {"append": [str(self.tmp / "record.py")], "entity": "."}
        result = S.execute(self.a, cfg)
        self.assertEqual(result["result"], "ok", result)
        self.assertEqual(self.head(self.a), self.origin_head())
        self.assertEqual(self.r.origin_files().count(new), 1)
        tip = self.r.git(self.r.origin, "rev-list", "--parents", "-n", "1", "master").split()
        self.assertEqual(tip[1], old)
        self.assertEqual(self.r.git(self.r.origin, "log", "-1", "--format=%s", "master"), S.merge_subject(2, 2))
        self.assertIn(ours, self.r.git(self.r.origin, "rev-list", "master").splitlines())
        self.assertEqual(sorted(self.r.origin_ids()), ["TST-1", "TST-3", "TST-7", "TST-8", "TST-9"])


class MainBranchTest(Base):
    """The main branch has one home for every tool: with no `branch` key beside the tool and no
    TASK_RESERVE_BRANCH, the reservation goes to the branch DEPLOYMENT_MAIN_BRANCH names — a name
    that is neither the reader's default nor this repository's own value."""
    BRANCH = "trunk"

    def test_without_branch_key_and_tool_variable_the_main_branch_is_the_deployment_one(self):
        deployment = self.R._foundation("deployment", "deployment")
        self.assertNotIn("branch", deployment.read(self.R.TOOL_DIR / "deployment.yaml"))
        self.assertNotIn("TASK_RESERVE_BRANCH", os.environ)
        self.assertEqual(os.environ["DEPLOYMENT_MAIN_BRANCH"], "trunk")
        self.assertEqual(self.settings().branch, "trunk")
        self.assertEqual(self.R.load_settings({**os.environ, "TASK_RESERVE_BRANCH": "inna"}).branch, "inna",
                         "the tool's own variable still wins for the reservation")
        new = "projekty/ALFA/tasks/nowe.md"
        self.r.write(self.a, new, task("TST-8"))
        p = self.cli(self.a, "claim", new)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn(new, self.r.origin_files("trunk"))
        self.assertIn(f"[trunk {self.origin_head()[:7]}]", p.stdout)


class CliTest(Base):
    def test_with_option_does_not_exist(self):
        new = "projekty/ALFA/tasks/nowe.md"
        self.r.write(self.a, new, task("TST-8"))
        self.r.write(self.a, "a.txt", "podrzucona treść\n")
        tip, head = self.origin_head(), self.head(self.a)
        p = self.cli(self.a, "claim", new, "--with", "a.txt")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("--with", p.stderr)
        self.assertEqual((self.origin_head(), self.head(self.a)), (tip, head))
        self.assertEqual(self.r.origin_show("a.txt"), "alpha")

    def test_claim_json_names_the_final_id(self):
        self.r.push_other(self.b, "projekty/BETA/tasks/ich-osme.md", task("TST-8"))
        new = "projekty/ALFA/tasks/nowe.md"
        self.r.write(self.a, new, task("TST-8"))
        p = self.cli(self.a, "claim", new, "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        data = json.loads(p.stdout)
        self.assertEqual(data["result"], "ok")
        self.assertEqual(data["tasks"], [{"path": new, "id": "TST-9", "was": "TST-8"}])

    def test_claim_plain_output_ends_with_one_sentence(self):
        new = "projekty/ALFA/tasks/nowe.md"
        self.r.write(self.a, new, task("TST-8"))
        p = self.cli(self.a, "claim", new, "-m", "docs(ALFA): nowe zadanie {id}")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        last = p.stdout.strip().splitlines()[-1]
        self.assertTrue(last.startswith("Zarezerwowano TST-8"), last)
        self.assertIn("[master ", p.stdout)


ENTITY_RANDOM_SCHEMA = SCHEMA.replace("entity_roots: [projekty]\n", """\
entity_roots: [projekty]
id_scheme: entity-random
company: firma
departments:
  roots: [dzialy]
""")


class EntityRandomTest(Base):
    """`id_scheme: entity-random` (D943): `next` draws under the prefix of --entity, `claim`
    renumbers a taken number by a new draw in the same prefix; the old `TST-n` still counts."""

    NEW = "firma/tasks/nowe.md"

    def setUp(self) -> None:
        super().setUp()
        self.r.git(self.b, "pull", "-q", "--ff-only", "origin", self.r.branch)
        self.r.write(self.b, "tools/tasks/schema.yaml", ENTITY_RANDOM_SCHEMA)
        self.r.write(self.b, "firma/company.yaml", "prefix: org\n")
        self.r.write(self.b, "firma/status.md", "# Firma\n")
        self.r.write(self.b, "dzialy/SPRZEDAZ/box.yaml", "name: SPRZEDAZ\nprefix: acme\n")
        self.r.commit(self.b, "entity-random")
        self.r.git(self.b, "push", "-q", "origin", f"HEAD:{self.r.branch}")
        self.r.git(self.a, "pull", "-q", "--ff-only", "origin", self.r.branch)

    def test_next_draws_under_the_entitys_prefix(self):
        p = self.cli(self.a, "next", "--entity", "company")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertRegex(p.stdout.strip(), r"^org-[1-9]\d{3}$")
        p = self.cli(self.a, "next", "--entity", "dzialy/SPRZEDAZ", "--no-fetch")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertRegex(p.stdout.strip(), r"^acme-[1-9]\d{3}$")

    def test_next_without_an_entity_is_refused_with_the_hint(self):
        p = self.cli(self.a, "next", "--no-fetch")
        self.assertEqual(p.returncode, 2)
        self.assertIn("--entity", p.stderr)

    def test_an_entity_without_a_prefix_is_refused_naming_the_file(self):
        self.r.write(self.a, "firma/company.yaml", "processes: []\n")
        p = self.cli(self.a, "next", "--entity", "company", "--no-fetch")
        self.assertEqual(p.returncode, 2)
        self.assertIn("firma/company.yaml", p.stderr)

    def test_a_number_taken_on_the_origin_is_drawn_again_in_the_same_prefix(self):
        self.r.push_other(self.b, "dzialy/SPRZEDAZ/tasks/ich.md", task("org-4821"))
        self.r.write(self.a, self.NEW, task("org-4821", "Nowe"))
        res = self.claim(self.a, self.NEW)
        self.assertEqual(res.code, 0, res.sentence)
        new = res.tasks[0].id
        self.assertRegex(new, r"^org-\d{4}$")
        self.assertNotEqual(new, "org-4821")
        self.assertIn(f"id: {new}\n", self.r.read(self.a, self.NEW))
        self.assertEqual(sorted(i for i in self.r.origin_ids() if i.startswith("org-")), sorted(["org-4821", new]))

    def test_a_free_drawn_number_is_reserved_as_it_stands(self):
        self.r.write(self.a, self.NEW, task("org-1307", "Nowe"))
        res = self.claim(self.a, self.NEW)
        self.assertEqual(res.code, 0, res.sentence)
        self.assertEqual(res.tasks[0].id, "org-1307")
        self.assertIn("org-1307", self.r.origin_ids())

    def test_the_old_shape_still_counts_and_renumbers_in_its_series(self):
        self.r.write(self.a, "projekty/ALFA/tasks/stare.md", task("TST-3"))
        res = self.claim(self.a, "projekty/ALFA/tasks/stare.md")
        self.assertEqual(res.code, 0, res.sentence)
        self.assertEqual(res.tasks[0].id, "TST-8")


if __name__ == "__main__":
    unittest.main()
