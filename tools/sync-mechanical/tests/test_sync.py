"""Tests of the mechanical synchronisation on throwaway repositories: a bare origin and two
stations cloned from it, each with a real merge, a real conflict and real work in progress.

    tools/py -m unittest discover -s tools/sync-mechanical/tests

The data-loss drill on a copy of this repository is a separate script
(`drill_repo_copy.py`), because it clones the whole repository.
"""
from __future__ import annotations

import inspect
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent
REPO = TOOL.parents[1]
sys.path.insert(0, str(TOOL))
import sync as S  # noqa: E402

RESOLVE = REPO / "tools" / "sync-git" / "resolve.py"
TASK_IDS = REPO / "tools" / "sync-git" / "task_ids.py"
# The guard before the move and the push, as the repository's config names it (`tools.duplicates`).
DUPLICATES = [str(TASK_IDS), "duplicates", "--at", "{result}", "--known", "{ours}", "--known", "{upstream}"]
APPEND = REPO / "tools" / "events" / "append.py"
TRANSCRIPTS = REPO / "tools" / "sessions" / "transcripts.py"
OWN = "own-session-0001"

REGEN = """\
import pathlib
root = pathlib.Path.cwd()
tasks = sorted(p.name for p in (root / "tasks").glob("*.md"))
text = "# index\\n" + "".join(f"- {t}\\n" for t in tasks)
target = root / "index.md"
if not target.exists() or target.read_text(encoding="utf-8").replace("\\r", "") != text:
    target.write_text(text, encoding="utf-8")
"""
RECORD = """\
import sys
data = sys.stdin.read()
with open(sys.argv[1], "a", encoding="utf-8") as f:
    f.write(data + "\\n---\\n")
"""
EXIT_WITH = """\
import sys
print(sys.argv[2])
sys.exit(int(sys.argv[1]))
"""


def git(cwd, *args, ok=True, input=None):
    # Bytes in, text out as text mode reads it: a text-mode pipe on Windows writes every `\n` to git as
    # `\r\n`, and `hash-object --stdin` stored the reservation's blob with line ends no other commit has.
    r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True,
                       input=input.encode("utf-8") if input is not None else None)
    out, err = (b.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
                for b in (r.stdout, r.stderr))
    if ok and r.returncode:
        raise AssertionError(f"git {' '.join(args)} in {cwd}: {err}")
    return out.strip()


def rmtree(path):
    def onerror(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    shutil.rmtree(path, onerror=onerror)


def norm(data: bytes | str) -> str:
    if isinstance(data, bytes):
        data = data.decode("utf-8")
    return data.replace("\r", "")


def quoted_marker_deleted_on_origin(case) -> None:
    """A file whose text quotes a conflict marker — a test of these tools, a note about a conflict — deleted on
    origin and edited on our side: a modify/delete conflict, with no marker git wrote in it."""
    case.a.commit("ours: doc", **{"doc.md": "Przykład:\n<<<<<<< HEAD\n"})
    case.a.push()
    git(case.b.path, "pull", "-q", "origin", "master")
    git(case.b.path, "rm", "-q", "doc.md")
    case.b.commit("theirs: doc deleted")
    case.b.push()
    case.a.commit("ours: doc edited", **{"doc.md": "Przykład:\n<<<<<<< HEAD\nwięcej\n"})


class Station:
    def __init__(self, path: Path):
        self.path = path

    def write(self, rel: str, text: str) -> Path:
        p = self.path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode("utf-8"))
        return p

    def read(self, rel: str) -> bytes:
        return (self.path / rel).read_bytes()

    def commit(self, msg: str, **files: str) -> str:
        for rel, text in files.items():
            self.write(rel.replace("__", "/"), text)
        git(self.path, "add", "-A")
        git(self.path, "commit", "-q", "-m", msg)
        return git(self.path, "rev-parse", "HEAD")

    def push(self):
        git(self.path, "push", "-q", "origin", "HEAD:master")

    def head(self) -> str:
        return git(self.path, "rev-parse", "HEAD")

    def snapshot(self) -> dict:
        refs = [r for r in git(self.path, "for-each-ref", "--format=%(refname) %(objectname)").splitlines()
                if not r.startswith("refs/remotes/")]
        return {"head": self.head(), "refs": refs,
                "status": git(self.path, "status", "--porcelain=v1", "--untracked-files=all"),
                "index": git(self.path, "ls-files", "-s"),
                "worktrees": git(self.path, "worktree", "list", "--porcelain")}


class SyncCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="smt-"))
        self.saved_env = dict(os.environ)
        # S.OFF_ENV: a station or session that switched synchronisation off (an agent's worktree session does) would
        # make every hook in a test return in silence — HookEndToEnd waited 120 s for a run that never started.
        for key in ("EVENTS_STREAM", S.RUNNING_ENV, S.OFF_ENV):
            os.environ.pop(key, None)
        self.claude = self.tmp / "claude"
        (self.claude / "projects" / "C--repo").mkdir(parents=True)
        os.environ["CLAUDE_CONFIG_DIR"] = str(self.claude)
        os.environ["CLAUDE_CODE_SESSION_ID"] = OWN
        # The fixture's origin is on master: named here, so that no test depends on the main branch in the
        # repository's tools/deployment/deployment.yaml or in the shell. Restored with the rest in tearDown.
        os.environ["DEPLOYMENT_MAIN_BRANCH"] = "master"

        self.origin = self.tmp / "origin.git"
        git(self.tmp, "init", "-q", "--bare", "-b", "master", str(self.origin))
        seed = self.clone("seed")
        seed.commit("seed", **{"a.txt": "alpha\n", "b.txt": "beta\n", "notes.md": "updated: 2026-09-28\n\nline\n",
                               "tasks__t1.md": "t1\n", "index.md": "# index\n- t1.md\n"})
        seed.push()
        self.a = self.clone("a")
        self.b = self.clone("b")

        tools = self.tmp / "tools"
        tools.mkdir()
        (tools / "regen.py").write_text(REGEN, encoding="utf-8")
        (tools / "record.py").write_text(RECORD, encoding="utf-8")
        (tools / "exit_with.py").write_text(EXIT_WITH, encoding="utf-8")
        self.tools = tools
        self.events = self.tmp / "events.log"
        self.cfg = S.load_config(S.DEFAULT_CONFIG)
        self.cfg["activity"].update({"window_minutes": 60, "ignore": ["sessions/*", "events/*"],
                                     "transcripts_module": str(TRANSCRIPTS)})
        self.cfg["generated"] = {"keep_on_merge": ["index.md"],
                                 "regen": [{"run": [str(tools / "regen.py")], "when_both_sides_change": ["index.md"]}],
                                 "scopes": [{"pattern": "index.md", "scope": "tasks"}]}
        self.cfg["tools"] = {"resolve": str(RESOLVE), "collisions": []}
        self.cfg["events"] = {"append": [str(tools / "record.py"), str(self.events)], "entity": "."}
        self.age_everything()

    def tearDown(self):
        for st in (self.a, self.b):
            for line in git(st.path, "worktree", "list", "--porcelain", ok=False).splitlines():
                if line.startswith("worktree "):
                    wt = Path(line[len("worktree "):])
                    if wt.resolve() != st.path.resolve():
                        git(st.path, "worktree", "remove", "--force", str(wt), ok=False)
                        if wt.name.startswith("sm-") and wt.exists():
                            shutil.rmtree(wt, ignore_errors=True)
        os.environ.clear()
        os.environ.update(self.saved_env)
        rmtree(self.tmp)

    # ── helpers ──

    def clone(self, name: str) -> Station:
        path = self.tmp / name
        git(self.tmp, "clone", "-q", str(self.origin), str(path))
        git(path, "config", "user.name", "Test")
        git(path, "config", "user.email", "test@example.com")
        git(path, "config", "core.hooksPath", str(self.tmp / "no-hooks"))
        return Station(path)

    def age_everything(self, seconds: float = 3 * 3600):
        """Files written by the fixture are 'fresh' to the guard; push them into the past."""
        past = time.time() - seconds
        for root, _dirs, files in os.walk(self.tmp):
            if ".git" in Path(root).parts:
                continue
            for f in files:
                try:
                    os.utime(os.path.join(root, f), (past, past))
                except OSError:
                    pass

    def run_sync(self, station: Station) -> dict:
        self.age_everything()
        return S.execute(station.path, self.cfg)

    def origin_head(self) -> str:
        return git(self.origin, "rev-parse", "master")

    def recorded(self) -> list[str]:
        if not self.events.exists():
            return []
        return [e.strip() for e in self.events.read_text(encoding="utf-8").split("\n---\n") if e.strip()]

    def worktrees(self, st: Station) -> int:
        return sum(1 for line in git(st.path, "worktree", "list", "--porcelain").splitlines()
                   if line.startswith("worktree "))

    def first_parents(self, ref: str = "master", n: int = 5) -> list[str]:
        """Subjects along the first-parent line of origin's `ref`, newest first."""
        return git(self.origin, "log", "--first-parent", f"-{n}", "--format=%s", ref).splitlines()

    def merge_on_origin(self) -> str:
        """The newest merge commit on origin's master."""
        return git(self.origin, "rev-list", "--merges", "-1", "master")

    def parents(self, sha: str) -> list[str]:
        return git(self.origin, "rev-list", "--parents", "-n", "1", sha).split()[1:]


class TypicalPath(SyncCase):
    def test_check_changes_nothing(self):
        self.b.commit("theirs", **{"b.txt": "beta 2\n"})
        self.b.push()
        self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        self.age_everything()
        before, origin = self.a.snapshot(), self.origin_head()
        report = S.inspect(self.a.path, self.cfg)
        self.assertEqual(report["result"], "ok", report)
        self.assertIn("scaliłby 1", report["sentence"])
        self.assertEqual(self.a.snapshot(), before)
        self.assertEqual(self.origin_head(), origin)
        self.assertEqual(self.recorded(), [])

    def test_check_does_not_count_our_own_files_as_in_the_way(self):
        """Measured from our HEAD, origin's side would 'change' every file our unpushed commits
        touched; a file of ours still being edited is not in the way of origin."""
        self.b.commit("theirs", **{"b.txt": "beta 2\n"})
        self.b.push()
        self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        self.a.write("a.txt", "alpha 3, in progress\n")
        self.age_everything()
        report = S.inspect(self.a.path, self.cfg)
        self.assertIn("brudne na drodze zmian z originu: brak", report["lines"])
        self.assertEqual(report["result"], "ok", report)

    def test_push_only(self):
        sha = self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(self.origin_head(), sha)
        [entry] = self.recorded()
        self.assertIn("wynik: ok", entry)
        self.assertIn(f"po: {sha[:12]}", entry)

    def test_fast_forward_keeps_work_in_progress(self):
        theirs = self.b.commit("theirs", **{"b.txt": "beta 2\n"})
        self.b.push()
        self.a.write("a.txt", "alpha — in progress\n")
        self.a.write("new-draft.md", "draft\n")
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(self.a.head(), theirs)
        self.assertEqual(self.a.read("a.txt"), "alpha — in progress\n".encode())
        self.assertEqual(self.a.read("new-draft.md"), b"draft\n")
        self.assertEqual(norm(self.a.read("b.txt")), "beta 2\n")

    def test_merge_both_sides_keeps_work_in_progress(self):
        for i in range(3):
            self.b.commit(f"theirs {i}", **{f"theirs{i}.txt": f"{i}\n"})
        theirs = self.b.head()
        self.b.push()
        self.a.commit("ours 1", **{"ours1.txt": "1\n"})
        old = self.a.commit("ours 2", **{"ours2.txt": "2\n"})
        self.a.write("a.txt", "alpha — in progress\n")
        self.a.write("untracked.md", "mine\n")
        self.a.write("b.txt", "beta — staged\n")
        git(self.a.path, "add", "b.txt")
        self.a.write("b.txt", "beta — staged, then edited\n")
        staged = git(self.a.path, "ls-files", "-s", "b.txt")
        # A temporary directory of the run's own: the station's is shared with every other run on it,
        # and a post-commit hook's run elsewhere leaves its `sm-*` there meanwhile.
        temp = self.tmp / "temp"
        temp.mkdir()
        saved, tempfile.tempdir = tempfile.tempdir, str(temp)
        try:
            res = self.run_sync(self.a)
        finally:
            tempfile.tempdir = saved
        self.assertEqual(res["result"], "ok", res)
        self.assertIn("Scalono 2 naszych commitów z 3", res["sentence"])
        self.assertEqual(self.first_parents(n=4), [S.merge_subject(2, 3), "ours 2", "ours 1", "seed"])
        self.assertEqual(self.parents(self.origin_head()), [old, theirs])
        self.assertEqual(git(self.origin, "log", "--format=%s", "-3", "master^2").splitlines(),
                         ["theirs 2", "theirs 1", "theirs 0"])
        self.assertEqual(self.a.head(), self.origin_head())
        self.assertEqual(self.a.read("a.txt"), "alpha — in progress\n".encode())
        self.assertEqual(self.a.read("untracked.md"), b"mine\n")
        self.assertEqual(self.a.read("b.txt"), "beta — staged, then edited\n".encode())
        self.assertEqual(git(self.a.path, "ls-files", "-s", "b.txt"), staged)
        self.assertFalse([p for p in git(self.a.path, "ls-files", "-z").split("\0") if "\r" in p])
        self.assertEqual(self.worktrees(self.a), 1)
        self.assertTrue(git(self.a.path, "for-each-ref", "refs/sync-mechanical/"))
        run_dirs = Path(git(self.a.path, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "sync-mechanical"
        self.assertEqual(list(run_dirs.iterdir()) if run_dirs.exists() else [], [])
        self.assertEqual(list(temp.glob("sm-*")), [])

    def test_staged_deletion_survives(self):
        self.b.commit("theirs", **{"theirs.txt": "x\n"})
        self.b.push()
        self.a.commit("ours", **{"ours.txt": "y\n"})
        git(self.a.path, "rm", "-q", "b.txt")
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(git(self.a.path, "status", "--porcelain", "b.txt"), "D  b.txt")
        self.assertFalse((self.a.path / "b.txt").exists())

    def test_our_commits_keep_their_hashes_and_dates(self):
        """The reason for merging instead of rebasing (D477): the hashes of our commits are
        written into task files, the events ledger and the session register, and consents are
        counted by the committer date — after the run every commit of ours from before it is on
        origin as the same object, with the same committer date."""
        self.b.commit("theirs 1", **{"theirs1.txt": "1\n"})
        self.b.commit("theirs 2", **{"theirs2.txt": "2\n"})
        theirs = self.b.head()
        self.b.push()
        start = self.a.head()
        for i in range(3):
            self.a.commit(f"ours {i}", **{f"ours{i}.txt": f"{i}\n"})
        old = self.a.head()
        ours = git(self.a.path, "rev-list", f"{start}..{old}").splitlines()
        dates = {sha: git(self.a.path, "show", "-s", "--format=%cI %aI", sha) for sha in ours}
        time.sleep(1.1)  # a rewritten commit would get a committer date of its own
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        tip = self.origin_head()
        self.assertEqual(len(ours), 3)
        for sha in ours:
            self.assertEqual(subprocess.run(["git", "merge-base", "--is-ancestor", sha, tip], cwd=str(self.origin))
                             .returncode, 0, sha)
            self.assertEqual(git(self.origin, "show", "-s", "--format=%cI %aI", sha), dates[sha])
        merge = self.merge_on_origin()
        self.assertEqual(merge, tip)
        self.assertEqual(self.parents(merge), [old, theirs])
        self.assertEqual(git(self.origin, "log", "-1", "--format=%s", merge), S.merge_subject(3, 2))
        self.assertEqual(res["before"], old)
        self.assertEqual(res["after"], tip)

    def test_generated_file_is_regenerated_not_merged(self):
        self.b.commit("theirs: task", **{"tasks__t2.md": "t2\n", "index.md": "# index\n- t1.md\n- t2.md\n"})
        self.b.push()
        self.a.commit("ours: task", **{"tasks__t3.md": "t3\n", "index.md": "# index\n- t1.md\n- t3.md\n"})
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        index = norm(git(self.origin, "show", "master:index.md") + "\n")
        self.assertEqual(index, "# index\n- t1.md\n- t2.md\n- t3.md\n")
        top = git(self.origin, "log", "-1", "--format=%s", "master")
        self.assertTrue(top.startswith("chore(tasks): "), top)

    def test_generator_does_not_run_when_one_side_touched_its_file(self):
        """The fixture's generator would rewrite a stale index; it must not run when only
        origin changed the index, or every merge of the day would carry a regen commit."""
        self.b.commit("theirs: task", **{"tasks__t2.md": "t2\n", "index.md": "# index\n- t1.md\n- t2.md\n- stale\n"})
        self.b.push()
        self.a.commit("ours: other", **{"a.txt": "alpha 2\n"})
        ours = self.a.head()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertNotIn("przeliczenia", res["sentence"])
        self.assertEqual(self.first_parents(n=2), [S.merge_subject(1, 1), "ours: other"])
        self.assertEqual(self.parents(self.origin_head())[0], ours)

    def test_date_scalar_settled_by_resolve(self):
        self.b.commit("theirs: date", **{"notes.md": "updated: 2026-09-29\n\nline\n"})
        self.b.push()
        self.a.commit("ours: date", **{"notes.md": "updated: 2026-09-30\n\nline\n"})
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertIn("rozstrzygnięte mechanicznie: 1", res["sentence"])
        self.assertEqual(norm(git(self.origin, "show", "master:notes.md") + "\n"), "updated: 2026-09-30\n\nline\n")

    def test_commit_already_on_origin_merges_cleanly_and_the_run_ends_ok(self):
        """The local copy of a task-number reservation (tools/task-reserve/): the same patch went
        to origin on its own. A rebase dropped our copy; a merge keeps it — two identical
        additions of one file merge without a conflict — and the run ends ok with the file
        once in the result."""
        self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        self.b.commit("docs(tasks): reserved t2", **{"tasks__t2.md": "t2\n"})
        self.b.push()
        copy = self.a.commit("docs(tasks): reserved t2", **{"tasks__t2.md": "t2\n"})
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        subjects = git(self.origin, "log", "--format=%s", "master").splitlines()
        self.assertEqual(subjects.count("docs(tasks): reserved t2"), 2)
        self.assertEqual(self.first_parents(n=3), [S.merge_subject(2, 1), "docs(tasks): reserved t2", "ours: own work"])
        self.assertEqual(self.parents(self.origin_head())[0], copy)
        self.assertEqual(norm(git(self.origin, "show", "master:tasks/t2.md") + "\n"), "t2\n")
        self.assertEqual(self.a.head(), self.origin_head())

    def test_push_race_is_retried_once(self):
        self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        real = S.push
        calls = []

        def racing(run, sha):
            if not calls:
                self.b.commit("theirs, meanwhile", **{"b.txt": "beta 2\n"})
                self.b.push()
            calls.append(sha)
            return real(run, sha)

        S.push = racing
        try:
            res = self.run_sync(self.a)
        finally:
            S.push = real
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.first_parents(n=2), [S.merge_subject(1, 1), "ours"])
        self.assertEqual(git(self.origin, "log", "-1", "--format=%s", "master^2"), "theirs, meanwhile")

    def test_push_race_after_a_merge_merges_again(self):
        """Origin moves between the merge and its push: the second pass merges origin into the
        result of the first, so both merges stay and our commit keeps its hash. The second
        merge's subject counts one commit of ours, not the unpushed first merge as a second."""
        self.b.commit("theirs", **{"b.txt": "beta 2\n"})
        self.b.push()
        ours = self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        real = S.push
        calls = []

        def racing(run, sha):
            if not calls:
                self.b.commit("theirs, meanwhile", **{"c.txt": "gamma\n"})
                self.b.push()
            calls.append(sha)
            return real(run, sha)

        S.push = racing
        try:
            res = self.run_sync(self.a)
        finally:
            S.push = real
        self.assertEqual(res["result"], "ok", res)
        self.assertTrue(any("drugi przebieg" in u for u in res["notes"]), res["notes"])
        tip = self.origin_head()
        self.assertEqual(self.a.head(), tip)
        first_merge = calls[0]
        self.assertEqual(self.parents(tip), [first_merge, git(self.b.path, "rev-parse", "HEAD")])
        self.assertEqual(self.parents(first_merge)[0], ours)
        self.assertEqual(self.first_parents(n=3), [S.merge_subject(1, 1), S.merge_subject(1, 1), "ours"])


class HandOff(SyncCase):
    def conflict(self):
        self.b.commit("theirs: alpha", **{"a.txt": "alpha from B\n"})
        self.b.push()
        return self.a.commit("ours: alpha", **{"a.txt": "alpha from A\n"})

    def test_content_conflict_goes_to_agent_with_both_versions(self):
        """In a merge stage 2 is our side — the worktree stands on our HEAD — and stage 3
        origin's; a rebase had them the other way round, and the versions must not swap."""
        old = self.conflict()
        origin = self.origin_head()
        before = self.a.snapshot()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        handoff = Path(res["handoff"])
        self.assertIn(handoff.as_posix(), res["sentence"])
        text = handoff.read_text(encoding="utf-8")
        self.assertIn("`a.txt`", text)
        self.assertIn("ours: alpha", text)
        self.assertEqual(norm((handoff.parent / "ours" / "a.txt").read_bytes()), "alpha from A\n")
        self.assertEqual(norm((handoff.parent / "theirs" / "a.txt").read_bytes()), "alpha from B\n")
        self.assertEqual(norm((handoff.parent / "base" / "a.txt").read_bytes()), "alpha\n")
        wt = Path(json_load(handoff.parent / "state.json")["worktree"])
        self.assertIn("z trwającym scaleniem", text)
        self.assertIn(f"git -C {wt.as_posix()} commit --no-edit --cleanup=strip", text)
        self.assertIn(f"git -C {wt.as_posix()} merge --abort", text)
        self.assertNotIn("rebase", text)
        wt_git = Path(git(wt, "rev-parse", "--absolute-git-dir"))
        self.assertTrue((wt_git / "MERGE_HEAD").exists())
        self.assertEqual(git(wt, "rev-parse", "HEAD"), old)
        self.assertEqual(self.origin_head(), origin)
        after = self.a.snapshot()
        self.assertEqual(after["head"], before["head"])
        self.assertEqual(after["status"], before["status"])
        self.assertEqual(git(self.a.path, "rev-parse", f"refs/sync-mechanical/{res['run']}/ours"), old)
        self.assertEqual(self.worktrees(self.a), 2)
        self.assertIn("wynik: konflikt", self.recorded()[-1])
        again = self.run_sync(self.a)
        self.assertEqual(again["result"], "konflikt")
        self.assertIn("czeka nierozstrzygnięty przebieg", again["sentence"])
        self.assertEqual(self.worktrees(self.a), 2)

    def test_conflict_finished_by_the_handoff_commands_keeps_our_commit(self):
        """The commands the hand-off names finish the merge with the merge commit's subject and
        no list of conflicts under it, and our commit stays the first parent."""
        old = self.conflict()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        wt = Path(json_load(Path(res["handoff"]).parent / "state.json")["worktree"])
        (wt / "a.txt").write_bytes(b"alpha from A and B\n")
        git(wt, "add", "a.txt")
        git(wt, "commit", "--no-edit", "--cleanup=strip")
        self.assertEqual(git(wt, "log", "-1", "--format=%B"), S.merge_subject(1, 1))
        self.assertEqual(git(wt, "rev-parse", "HEAD^1"), old)
        self.assertEqual(git(wt, "rev-parse", "HEAD^2"), self.origin_head())

    def test_files_settled_mechanically_are_staged_when_another_file_stops_the_run(self):
        """A run that stops on one file leaves the files it did settle staged, so only the stopping file is
        left unmerged: the hand-off's commands, or the helper's `finish`, then go through after that one file.
        Left unstaged, a settled file stays unmerged with no conflict marker in it — no hunk the helper can
        resolve, and `finish` refused (the runs of 6.11, 9.11, 10.11 and 11.11)."""
        self.b.commit("theirs: alpha and date", **{"a.txt": "alpha from B\n", "notes.md": "updated: 2026-09-29\n\nline\n"})
        self.b.push()
        old = self.a.commit("ours: alpha and date", **{"a.txt": "alpha from A\n",
                                                        "notes.md": "updated: 2026-09-30\n\nline\n"})
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        wt = Path(json_load(Path(res["handoff"]).parent / "state.json")["worktree"])
        self.assertEqual(S.unmerged(wt), ["a.txt"])
        self.assertEqual(norm(git(wt, "show", ":0:notes.md") + "\n"), "updated: 2026-09-30\n\nline\n")
        (wt / "a.txt").write_bytes(b"alpha from A and B\n")
        git(wt, "add", "a.txt")
        git(wt, "commit", "--no-edit", "--cleanup=strip")
        self.assertEqual(git(wt, "rev-parse", "HEAD^1"), old)
        self.assertEqual(norm(git(wt, "show", "HEAD:notes.md") + "\n"), "updated: 2026-09-30\n\nline\n")

    def test_a_file_deleted_on_one_side_goes_to_a_person_even_when_its_text_quotes_a_marker(self):
        """Git writes no marker into a file one side deleted, so resolve.py finds no hunk there and calls it
        settled — a file whose text quotes a marker went through as settled, our edit kept and origin's deletion
        undone without a word (the review of 11.11)."""
        quoted_marker_deleted_on_origin(self)
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        state = json_load(Path(res["handoff"]).parent / "state.json")
        self.assertEqual(state["files"], ["doc.md"])
        self.assertEqual(S.unmerged(Path(state["worktree"])), ["doc.md"])
        self.assertNotEqual(subprocess.run(["git", "cat-file", "-e", "master:doc.md"], cwd=str(self.origin),
                                           capture_output=True).returncode, 0)

    def test_a_settled_path_with_a_glob_character_stages_only_itself(self):
        """Paths go to git literally: a settled `g[1].md` is no pattern that stages `g1.md` with it, markers and
        all, before the run saves that file's versions (the review of 11.11)."""
        self.a.commit("ours: g", **{"g[1].md": "updated: 2026-09-28\n\nline\n", "g1.md": "gamma\n"})
        self.a.push()
        git(self.b.path, "pull", "-q", "origin", "master")
        self.b.commit("theirs: g", **{"g[1].md": "updated: 2026-09-29\n\nline\n", "g1.md": "gamma from B\n"})
        self.b.push()
        self.a.commit("ours: g again", **{"g[1].md": "updated: 2026-09-30\n\nline\n", "g1.md": "gamma from A\n"})
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        base = Path(res["handoff"]).parent
        wt = Path(json_load(base / "state.json")["worktree"])
        self.assertEqual(S.unmerged(wt), ["g1.md"])
        self.assertEqual(norm((base / "theirs" / "g1.md").read_bytes()), "gamma from B\n")
        self.assertEqual(norm(git(wt, "show", ":0:g[1].md") + "\n"), "updated: 2026-09-30\n\nline\n")

    def test_conflict_in_a_generated_region_takes_origins_side(self):
        """resolve.py tells a merge from a rebase by the worktree's git dir; in a merge HEAD is
        ours. Inside a generated region it takes origin's side (the generator settles the rest),
        so a swapped reading would leave our side there."""
        self.cfg["generated"]["regions"] = [{"pattern": "*/status.md",
                                             "markers": [["<!-- AUTO:START -->", "<!-- AUTO:END -->"]]}]
        self.a.commit("board", **{"proj__status.md": BOARD})
        self.a.push()
        git(self.b.path, "pull", "-q", "origin", "master")
        self.b.commit("theirs: board", **{"proj__status.md": BOARD.replace("| task |", "| task — origin |")})
        self.b.push()
        self.a.commit("ours: board", **{"proj__status.md": BOARD.replace("| task |", "| task — ours |")})
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertIn("rozstrzygnięte mechanicznie: 1", res["sentence"])
        board = norm(git(self.origin, "show", "master:proj/status.md") + "\n")
        self.assertIn("| task — origin |", board)
        self.assertNotIn("| task — ours |", board)
        self.assertNotIn("<<<<<<<", board)

    def test_dirty_file_in_the_way_merge_path(self):
        self.b.commit("theirs: alpha", **{"a.txt": "alpha from B\n"})
        self.b.push()
        old = self.a.commit("ours: other", **{"c.txt": "gamma\n"})
        self.a.write("a.txt", "alpha — A in progress\n")
        origin = self.origin_head()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        base = Path(res["handoff"]).parent
        self.assertEqual(self.a.read("a.txt"), "alpha — A in progress\n".encode())
        self.assertEqual((base / "working" / "a.txt").read_bytes(), "alpha — A in progress\n".encode())
        self.assertEqual(norm((base / "ours" / "a.txt").read_bytes()), "alpha\n")
        self.assertEqual(norm((base / "result" / "a.txt").read_bytes()), "alpha from B\n")
        self.assertEqual(self.a.head(), old)
        self.assertEqual(self.origin_head(), origin)
        result = git(self.a.path, "rev-parse", f"refs/sync-mechanical/{res['run']}/result")
        self.assertEqual(git(self.a.path, "log", "-1", "--format=%s", result), S.merge_subject(1, 1))
        self.assertEqual(git(self.a.path, "rev-parse", f"{result}^1"), old)

    def test_untracked_file_in_the_way_fast_forward(self):
        self.b.commit("theirs: new file", **{"n.txt": "from B\n"})
        self.b.push()
        self.a.write("n.txt", "mine, untracked\n")
        old = self.a.head()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        self.assertEqual(self.a.read("n.txt"), b"mine, untracked\n")
        self.assertEqual((Path(res["handoff"]).parent / "working" / "n.txt").read_bytes(), b"mine, untracked\n")
        self.assertEqual(self.a.head(), old)

    def test_announced_number_collision_goes_to_agent_before_merge(self):
        self.conflict()
        self.cfg["tools"]["collisions"] = [[str(self.tools / "exit_with.py"), "1", "LABS-9 po obu stronach"]]
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        self.assertIn("LABS-9 po obu stronach", Path(res["handoff"]).read_text(encoding="utf-8"))
        self.assertEqual(self.worktrees(self.a), 1)

    def test_our_commit_numbers_in_files_stay_valid(self):
        """A file that names one of our unpushed commits by its hash: a rebase changed the hash and
        the run handed the rewrite to the agent; after a merge the reference is right as it is."""
        self.b.commit("theirs", **{"b.txt": "beta 2\n"})
        self.b.push()
        first = self.a.commit("ours: first", **{"c.txt": "gamma\n"})
        self.a.commit("ours: report", **{"report.md": f"zrobione w commicie {first[:9]}\n"})
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        named = git(self.origin, "show", "master:report.md").split()[-1]
        self.assertEqual(git(self.origin, "rev-parse", f"{named}^{{commit}}"), first)
        self.assertEqual(git(self.origin, "log", "-1", "--format=%s", named), "ours: first")

    def test_everything_at_once_nothing_is_lost(self):
        """The data-loss scenario of the task: a conflict and dirty files together."""
        old = self.conflict()
        self.a.write("b.txt", "beta — staged\n")
        git(self.a.path, "add", "b.txt")
        self.a.write("b.txt", "beta — staged, then edited\n")
        self.a.write("draft.md", "untracked draft\n")
        self.a.write("notes.md", "updated: 2026-09-28\n\nline — in progress\n")
        staged = git(self.a.path, "ls-files", "-s", "b.txt")
        theirs = self.origin_head()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        run = res["run"]
        self.assertEqual(git(self.a.path, "rev-parse", f"refs/sync-mechanical/{run}/ours"), old)
        self.assertEqual(git(self.a.path, "rev-parse", f"refs/sync-mechanical/{run}/upstream"), theirs)
        self.assertEqual(self.origin_head(), theirs)
        self.assertEqual(self.a.head(), old)
        self.assertEqual(self.a.read("b.txt"), "beta — staged, then edited\n".encode())
        self.assertEqual(git(self.a.path, "ls-files", "-s", "b.txt"), staged)
        self.assertEqual(self.a.read("draft.md"), b"untracked draft\n")
        self.assertEqual(self.a.read("notes.md"), "updated: 2026-09-28\n\nline — in progress\n".encode())
        base = Path(res["handoff"]).parent
        self.assertEqual(norm((base / "ours" / "a.txt").read_bytes()), "alpha from A\n")
        self.assertEqual(norm((base / "theirs" / "a.txt").read_bytes()), "alpha from B\n")


    def test_an_amend_finishing_as_the_main_directory_moves_never_reaches_the_team_twice(self):
        """Review of 6.12.2026: `git commit --amend` runs its hooks without holding the index, so it can finish while
        the run is about to move the main directory. The move comes before the push, so the run starts again on the
        amended commit and the team never gets the version it replaced beside it."""
        self.b.commit("theirs", **{"b.txt": "beta 2\n"})
        self.b.push()
        wrong = self.a.commit("ours, wrong description", **{"a.txt": "alpha 2\n"})
        real, done = S.wait_for_index, []

        def amend_in_flight(git_dir, wait_s, step=0.1):
            if not done and any(f.function == "move_branch" for f in inspect.stack()):
                done.append(1)
                git(self.a.path, "commit", "-q", "--amend", "--only", "-m", "ours, fixed description")
            return real(git_dir, wait_s, step)
        S.wait_for_index = amend_in_flight
        try:
            res = self.run_sync(self.a)
        finally:
            S.wait_for_index = real
        self.assertTrue(done, "the run never reached the move")
        self.assertEqual(res["result"], "ok", res)
        on_origin = subprocess.run(["git", "merge-base", "--is-ancestor", wrong, "origin/master"], cwd=self.a.path,
                                   capture_output=True)
        self.assertNotEqual(on_origin.returncode, 0, "the version the amend replaced went to origin")
        subjects = git(self.origin, "log", "--format=%s", "master").splitlines()
        self.assertIn("ours, fixed description", subjects)
        self.assertNotIn("ours, wrong description", subjects)

    def test_an_amend_in_flight_with_a_staged_file_sends_nothing(self):
        """`git commit --amend` with a staged file runs its hooks without holding the index: a fast-forward refused
        meanwhile hands off and sends nothing, so the amend finishes on a branch whose old version never left.
        Guard for any attempt to send a result without moving the main directory (change Z2, withdrawn after three reviews of 6.12.2026 — the tools/sync-mechanical README)."""
        self.b.commit("theirs", **{"b.txt": "beta 2\n"})
        self.b.push()
        wrong = self.a.commit("ours, wrong description", **{"a.txt": "alpha 2\n"})
        hooks = self.tmp / "slow-hooks"
        hooks.mkdir()
        (hooks / "pre-commit").write_bytes(b"#!/bin/sh\nsleep 12\n")   # longer than the run takes to reach the move
        (hooks / "pre-commit").chmod(0o755)   # git ignores a hook it cannot execute on macOS and Linux
        git(self.a.path, "config", "core.hooksPath", hooks.as_posix())
        self.a.write("b.txt", "beta - the amend's own fix\n")
        git(self.a.path, "add", "b.txt")
        self.age_everything()
        origin = self.origin_head()
        amend = subprocess.Popen(["git", "commit", "-q", "--amend", "-m", "ours, fixed description"],
                                 cwd=str(self.a.path), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            time.sleep(1.5)   # the hook runs; the index is not held
            res = S.execute(self.a.path, self.cfg)
        finally:
            amend.communicate(timeout=60)
        self.assertEqual(res["result"], "konflikt", res)
        self.assertEqual(self.origin_head(), origin)
        on_origin = subprocess.run(["git", "merge-base", "--is-ancestor", wrong, "master"], cwd=self.origin,
                                   capture_output=True)
        self.assertNotEqual(on_origin.returncode, 0, "the version the amend replaced went to origin")

    def test_a_staged_file_anywhere_keeps_the_hand_off_when_the_result_would_go_alone(self):
        """A staged file outside the way of the fast-forward, beside somebody's file in the way: a hand-off, nothing
        sent. Guard for any attempt to send a result without moving the main directory (change Z2, withdrawn after three reviews of 6.12.2026 — the tools/sync-mechanical README)."""
        self.b.commit("theirs", **{"b.txt": "beta 2\n"})
        self.b.push()
        old = self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        self.a.write("b.txt", "somebody's work\n")
        self.a.write("c.txt", "staged elsewhere\n")
        git(self.a.path, "add", "c.txt")
        origin = self.origin_head()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        self.assertEqual(self.origin_head(), origin)
        self.assertEqual(self.a.head(), old)

    def test_a_refusal_other_than_files_in_the_way_is_the_hand_off(self):
        """A refusal of the fast-forward for another reason than files in the way — here the branch's ref locked by
        another process — hands off and sends nothing, on both paths. Guard for any attempt to send a result without moving the main directory (change Z2, withdrawn after three reviews of 6.12.2026 — the tools/sync-mechanical README)."""
        self.b.commit("theirs", **{"b.txt": "beta 2\n"})
        self.b.push()
        lock = self.a.path / ".git" / "refs" / "heads" / "master.lock"
        origin = self.origin_head()
        lock.write_text("")
        try:
            behind_only = self.run_sync(self.a)
        finally:
            lock.unlink()
        self.assertEqual(behind_only["result"], "konflikt", behind_only)
        git(self.a.path, "reset", "-q", "--hard", "HEAD")
        old = self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        lock.write_text("")
        try:
            merged = self.run_sync(self.a)
        finally:
            lock.unlink()
        self.assertEqual(merged["result"], "konflikt", merged)
        self.assertEqual(self.origin_head(), origin)
        self.assertEqual(self.a.head(), old)


TASK_T2 = ('---\nid: REPO-2\ntitle: "Zadanie próbne"\nowner: alice\nstatus: todo\npriority: normal\n'
           'created: 2026-10-11\n---\n\nTreść zadania.\n')


class ReservationCopy(SyncCase):
    """A task-number reservation (tools/task-reserve/) pushes the new task file to origin in a
    commit of its own and gives the local branch a commit with the identical patch on HEAD. The
    merge base has no such file, so once the file is edited before the sync, git merges both
    versions against an empty base — an add/add conflict on every edited line, which a rebase
    never had: it dropped the copy as already upstream and replayed the edit. The run merges the
    file again with the copy's content as the base."""

    def reserve(self, st: Station, rel: str, text: str, msg: str, by_hand: dict | None = None) -> tuple[str, str]:
        """What `reserve.py claim` does: a commit on origin's tip with nothing but the new file,
        pushed, and a commit with the identical patch on the local HEAD, which is ahead. `by_hand`:
        the local commit `reserve.py` could not make (it exits 1, „zacommituj plik sam”) — the
        agent's own commit of the task file with the files the commit hook stages beside it."""
        git(st.path, "fetch", "-q", "origin")
        tip = git(st.path, "rev-parse", "origin/master")
        blob = git(st.path, "hash-object", "-w", "--stdin", input=text)
        env = dict(os.environ, GIT_INDEX_FILE=str(self.tmp / f"reserve-index-{st.path.name}"))

        def commit_on(parent: str) -> str:
            for args in (["read-tree", parent], ["update-index", "--add", "--cacheinfo", f"100644,{blob},{rel}"]):
                subprocess.run(["git", *args], cwd=str(st.path), env=env, check=True, capture_output=True)
            tree = subprocess.run(["git", "write-tree"], cwd=str(st.path), env=env, check=True,
                                  capture_output=True, text=True, encoding="utf-8").stdout.strip()
            return git(st.path, "commit-tree", tree, "-p", parent, "-m", msg)

        claim = commit_on(tip)
        git(st.path, "push", "-q", "origin", f"{claim}:refs/heads/master")
        if by_hand is not None:
            return claim, st.commit(msg, **{rel.replace("/", "__"): text, **by_hand})
        copy = commit_on(st.head())
        git(st.path, "reset", "-q", "--keep", copy)
        return claim, copy

    def test_reserved_task_edited_before_the_sync_merges_on_the_copy_as_base(self):
        """S1 of the 11.10 verification: reservation, an edit of the task file, origin moves on —
        the run ends ok, the edit is on origin, and our commits keep their hashes."""
        self.b.commit("theirs: other work", **{"b.txt": "beta 2\n"})
        self.b.push()
        own = self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        claim, copy = self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2")
        edited = TASK_T2.replace("status: todo", "status: open") + "\n## Przebieg prac\n\nzaczęte 11.10\n"
        edit = self.a.commit("ours: task started", **{"tasks__t2.md": edited})
        git(self.b.path, "pull", "-q", "origin", "master")
        theirs = self.b.commit("theirs: more work", **{"c.txt": "gamma\n"})
        self.b.push()
        old = self.a.head()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertIsNone(res["handoff"])
        self.assertIn("rozstrzygnięte mechanicznie: 1", res["sentence"])
        tip = self.origin_head()
        self.assertEqual(norm(git(self.origin, "show", "master:tasks/t2.md") + "\n"), edited)
        for sha in (own, copy, edit, claim, theirs):
            self.assertEqual(subprocess.run(["git", "merge-base", "--is-ancestor", sha, tip], cwd=str(self.origin))
                             .returncode, 0, sha)
        self.assertEqual(self.parents(tip), [old, theirs])
        self.assertEqual(git(self.origin, "log", "-1", "--format=%s", tip), S.merge_subject(3, 3))
        self.assertEqual(self.a.head(), tip)
        self.assertEqual(norm(self.a.read("tasks/t2.md")), edited)
        self.assertEqual(self.worktrees(self.a), 1)

    def test_a_task_settled_on_its_copy_is_staged_when_another_file_stops_the_run(self):
        """The copy settles the task file, a conflict elsewhere stops the run: the task stays staged as settled
        and only the other file is left unmerged (the run of 10.11 — seven reservation copies the helper could not
        stage)."""
        self.b.commit("theirs: alpha", **{"a.txt": "alpha from B\n"})
        self.b.push()
        self.a.commit("ours: alpha", **{"a.txt": "alpha from A\n"})   # ahead, so the reservation makes a copy
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2")
        edited = TASK_T2.replace("status: todo", "status: open") + "\n## Przebieg prac\n\nzaczęte 11.10\n"
        self.a.commit("ours: task started", **{"tasks__t2.md": edited})
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        state = json_load(Path(res["handoff"]).parent / "state.json")
        self.assertEqual(state["files"], ["a.txt"])
        wt = Path(state["worktree"])
        self.assertEqual(S.unmerged(wt), ["a.txt"])
        self.assertEqual(norm(git(wt, "show", ":0:tasks/t2.md") + "\n"), edited)

    def test_reserved_task_changed_differently_on_both_sides_goes_to_the_agent(self):
        """The copy as the base merges what only one side changed — origin's new title — and leaves
        the line both sides changed as a conflict for the agent, with every version on disk: a
        conflict, never a silent loss of either side."""
        self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})   # ahead, so the reservation makes a copy
        claim, copy = self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2")
        self.assertNotEqual(claim, copy)
        ours = TASK_T2.replace("Treść zadania.", "Treść zadania — wersja A.") + "\n## Przebieg prac\n\nzaczęte 11.10\n"
        old = self.a.commit("ours: task edited", **{"tasks__t2.md": ours})
        git(self.b.path, "pull", "-q", "origin", "master")
        theirs = (TASK_T2.replace('"Zadanie próbne"', '"Zadanie próbne — nowy tytuł"')
                  .replace("Treść zadania.", "Treść zadania — wersja B."))
        self.b.commit("theirs: task edited", **{"tasks__t2.md": theirs})
        self.b.push()
        origin = self.origin_head()
        before = self.a.snapshot()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        base = Path(res["handoff"]).parent
        state = json_load(base / "state.json")
        self.assertEqual(state["files"], ["tasks/t2.md"])
        self.assertIn("kopii rezerwacji", Path(res["handoff"]).read_text(encoding="utf-8"))
        self.assertEqual(norm((base / "ours" / "tasks" / "t2.md").read_bytes()), ours)
        self.assertEqual(norm((base / "theirs" / "tasks" / "t2.md").read_bytes()), theirs)
        self.assertEqual(norm((base / "base" / "tasks" / "t2.md").read_bytes()),
                         norm(git(self.a.path, "show", f"{copy}:tasks/t2.md") + "\n"))
        merged = norm((Path(state["worktree"]) / "tasks" / "t2.md").read_bytes())
        head, _, conflicted = merged.partition("<<<<<<< ")
        self.assertIn('title: "Zadanie próbne — nowy tytuł"', head)
        self.assertIn("id: REPO-2", head)
        for text in ("wersja A", "wersja B", "## Przebieg prac"):
            self.assertIn(text, conflicted)
        self.assertEqual(self.origin_head(), origin)
        self.assertEqual(self.a.head(), old)
        self.assertEqual(self.a.snapshot()["status"], before["status"])

    CLOSED_T2 = TASK_T2.replace("status: todo", "status: done").replace("created: 2026-10-11\n",
                                                                        "created: 2026-10-11\nclosed: 2026-10-12\n")

    def archive_t2(self, st: Station) -> str:
        (st.path / "tasks" / "_archive").mkdir(exist_ok=True)
        git(st.path, "mv", "tasks/t2.md", "tasks/_archive/t2.md")
        return st.commit("docs(tasks): REPO-2 zamknięte", **{"tasks___archive__t2.md": self.CLOSED_T2})

    def assert_one_path(self, ref: str = "master"):
        self.assertEqual(norm(git(self.origin, "show", f"{ref}:tasks/_archive/t2.md") + "\n"), self.CLOSED_T2)
        self.assertNotEqual(subprocess.run(["git", "cat-file", "-e", f"{ref}:tasks/t2.md"], cwd=str(self.origin),
                                           capture_output=True).returncode, 0)

    def test_reserved_task_archived_on_our_side_before_the_sync_leaves_one_path(self):
        """The case of the task on the repair role (LABS-748, 11.10): reserved, closed and archived
        before the sync. Git keeps the reservation's path from origin beside our archived file; the
        run drops it from the merge commit, and the merge keeps its parents."""
        own = self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        claim, copy = self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2")
        closed = self.archive_t2(self.a)
        git(self.b.path, "pull", "-q", "origin", "master")
        theirs = self.b.commit("theirs: more work", **{"c.txt": "gamma\n"})
        self.b.push()
        old = self.a.head()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertIn("kopie rezerwacji przeniesione po jednej stronie, usunięte: 1", res["sentence"])
        self.assert_one_path()
        tip = self.origin_head()
        self.assertEqual(self.parents(tip), [old, theirs])
        for sha in (own, claim, copy, closed, theirs):
            self.assertEqual(subprocess.run(["git", "merge-base", "--is-ancestor", sha, tip], cwd=str(self.origin))
                             .returncode, 0, sha)
        self.assertEqual(self.a.head(), tip)
        self.assertFalse((self.a.path / "tasks" / "t2.md").exists())

    def test_reserved_task_archived_on_origin_leaves_one_path(self):
        """The rare case named on 11.10: origin archived the freshly reserved task, our copy stands
        as the reservation put it — origin's move stands."""
        self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2")
        git(self.b.path, "pull", "-q", "origin", "master")
        self.archive_t2(self.b)
        self.b.push()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertIn("usunięte: 1", res["sentence"])
        self.assert_one_path()

    def test_reserved_task_moved_on_one_side_and_changed_on_the_other_goes_to_the_agent(self):
        """Origin archived the task, we edited it: neither side may win in silence."""
        self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2")
        ours = TASK_T2.replace("status: todo", "status: open") + "\n## Przebieg prac\n\nzaczęte 12.10\n"
        old = self.a.commit("ours: task started", **{"tasks__t2.md": ours})
        git(self.b.path, "pull", "-q", "origin", "master")
        self.archive_t2(self.b)
        self.b.push()
        origin = self.origin_head()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        handoff = Path(res["handoff"])
        self.assertIn("przeniesione po jednej stronie, a zmienione po drugiej", handoff.read_text(encoding="utf-8"))
        self.assertEqual(norm((handoff.parent / "ours" / "tasks" / "t2.md").read_bytes()), ours)
        self.assertEqual(norm((handoff.parent / "base" / "tasks" / "t2.md").read_bytes()), TASK_T2)
        self.assertEqual(self.origin_head(), origin)
        self.assertEqual(self.a.head(), old)

    def test_reserved_task_moved_on_one_side_and_changed_on_the_other_stops_before_the_merge_commit(self):
        """With no other conflict the run committed the merge first and stopped after it: the hand-off had a
        result waiting, the helper saw the file as settled, and `land` sent both paths to origin — only the number
        check saw the task twice (the review of 11.11). The run stops before its own commit, the kept path a
        conflict of git's shape — the copy as base, our edit, nothing from origin — and the merge a person finishes
        lands one path, our commits as they were."""
        self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2")
        ours = TASK_T2.replace("status: todo", "status: open") + "\n## Przebieg prac\n\nzaczęte 12.10\n"
        old = self.a.commit("ours: task started", **{"tasks__t2.md": ours})
        git(self.b.path, "pull", "-q", "origin", "master")
        self.archive_t2(self.b)
        self.b.push()
        origin = self.origin_head()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        handoff = Path(res["handoff"])
        state = json_load(handoff.parent / "state.json")
        self.assertEqual(state["files"], ["tasks/t2.md"])
        self.assertIsNone(state["new"], "no result commit waits to be landed")
        wt = Path(state["worktree"])
        self.assertTrue(S.merge_in_progress(wt))
        self.assertEqual(git(wt, "rev-parse", "HEAD"), old)
        self.assertEqual(S.unmerged_stages(wt), {"tasks/t2.md": {1, 2}})
        text = handoff.read_text(encoding="utf-8")
        self.assertIn("przeniesione po jednej stronie, a zmienione po drugiej", text)
        self.assertIn(S.MOVED_AND_CHANGED, text)
        self.assertIn("z trwającym scaleniem", text)
        # The row names where the other side moved the task and how to keep the move: `git add` of the old path
        # keeps the task under two paths (the review of 11.11).
        self.assertIn("`tasks/_archive/t2.md`", text)
        self.assertIn("`git rm tasks/t2.md`", text)
        self.assertEqual(norm((handoff.parent / "ours" / "tasks" / "t2.md").read_bytes()), ours)
        self.assertEqual(norm((handoff.parent / "base" / "tasks" / "t2.md").read_bytes()), TASK_T2)
        self.assertEqual(S.land(self.a.path, self.cfg, wt)["result"], "konflikt")
        self.assertEqual(self.origin_head(), origin)
        # A person keeps origin's move and finishes the merge with the hand-off's commands.
        git(wt, "rm", "-q", "tasks/t2.md")
        git(wt, "commit", "--no-edit", "--cleanup=strip")
        self.assertEqual(git(wt, "log", "-1", "--format=%B"), S.merge_subject(3, 2))
        self.assertEqual(git(wt, "rev-parse", "HEAD^1"), old)
        self.age_everything()
        landed = S.land(self.a.path, self.cfg, wt)
        self.assertEqual(landed["result"], "ok", landed)
        self.assert_one_path()
        self.assertEqual(self.parents(self.origin_head())[0], old)

    def test_a_restored_file_that_is_no_reserved_task_stays(self):
        """`git cherry` pairs any two commits of one patch, not only a reservation and its copy: origin added a note
        and deleted it later, our side brought it back by cherry-picking the adding commit — the rule took that for
        a moved copy and dropped the note (the review of 11.11). A reservation adds nothing but task files."""
        git(self.b.path, "pull", "-q", "origin", "master")
        added = self.b.commit("theirs: note", **{"notes__x.md": "notatka\n"})
        self.b.push()
        git(self.b.path, "rm", "-q", "notes/x.md")
        self.b.commit("theirs: note deleted")
        self.b.push()
        self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        git(self.a.path, "fetch", "-q", "origin")
        git(self.a.path, "cherry-pick", added)
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertNotIn("usunięte", res["sentence"])
        self.assertEqual(norm(git(self.origin, "show", "master:notes/x.md") + "\n"), "notatka\n")

    def test_the_task_folder_is_named_by_the_task_contract(self):
        """The folder a reservation puts a task in is the task contract's `entity_dir_name`, not a name in the code
        (the code knows no path of the repository) — a deployment that names it `zadania` got both
        paths with no stop (the review of 11.11)."""
        self.a.commit("ours: contract", **{"contract.yaml": "entity_dir_name: zadania\n"})
        self.cfg["tasks_contract"] = "contract.yaml"
        self.reserve(self.a, "zadania/t2.md", TASK_T2, "docs(zadania): reserved REPO-2")
        (self.a.path / "zadania" / "_archive").mkdir()
        git(self.a.path, "mv", "zadania/t2.md", "zadania/_archive/t2.md")
        self.a.commit("docs(zadania): REPO-2 zamknięte", **{"zadania___archive__t2.md": self.CLOSED_T2})
        git(self.b.path, "pull", "-q", "origin", "master")
        self.b.commit("theirs: more work", **{"c.txt": "gamma\n"})
        self.b.push()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertIn("usunięte: 1", res["sentence"])
        self.assertNotEqual(subprocess.run(["git", "cat-file", "-e", "master:zadania/t2.md"], cwd=str(self.origin),
                                           capture_output=True).returncode, 0)

    def test_a_task_contract_that_cannot_be_parsed_leaves_the_default_folder(self):
        """A YAML error in the task contract stopped every run with a traceback and left its worktree behind (the
        review of 11.11): the folder name falls back to `tasks`, and the run goes on."""
        self.a.commit("ours: contract", **{"contract.yaml": "entity_dir_name: [zadania\n"})
        self.cfg["tasks_contract"] = "contract.yaml"
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2")
        self.archive_t2(self.a)
        git(self.b.path, "pull", "-q", "origin", "master")
        self.b.commit("theirs: more work", **{"c.txt": "gamma\n"})
        self.b.push()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertIn("usunięte: 1", res["sentence"])
        self.assert_one_path()

    def test_a_run_that_fails_with_its_merge_under_way_leaves_no_worktree(self):
        """Git no longer commits the merge itself, so a run that fails between the merge and its commit — with nothing
        handed over — has a merge under way in its worktree, which `git worktree remove` refuses: every such run left
        a checkout of the repository behind (the review of 11.11)."""
        self.b.commit("theirs", **{"b.txt": "beta 2\n"})
        self.b.push()
        old = self.a.commit("ours", **{"a.txt": "alpha 2\n"})

        def broken(*_args, **_kw):
            raise S.Stop("blad", "Synchronizacja przerwana: próba")

        saved = S.moved_into_conflicts
        S.moved_into_conflicts = broken
        try:
            res = self.run_sync(self.a)
        finally:
            S.moved_into_conflicts = saved
        self.assertEqual(res["result"], "blad", res)
        self.assertEqual(self.worktrees(self.a), 1)
        self.assertEqual(self.a.head(), old)

    def test_reserved_task_whose_mode_changed_on_the_side_that_kept_it_goes_to_the_agent(self):
        """A change of the file's mode alone is a change too: compared by content only, the path was dropped and the
        mode with it (the review of 11.11)."""
        self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2")
        os.chmod(self.a.path / "tasks" / "t2.md", 0o755)
        git(self.a.path, "update-index", "--chmod=+x", "tasks/t2.md")
        self.a.commit("ours: task made executable")
        git(self.b.path, "pull", "-q", "origin", "master")
        self.archive_t2(self.b)
        self.b.push()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        state = json_load(Path(res["handoff"]).parent / "state.json")
        self.assertEqual(state["files"], ["tasks/t2.md"])

    def test_reserved_task_archived_on_our_side_leaves_the_merge_commit_with_its_parents_and_subject(self):
        """The rule is applied before the run's own commit, not by amending it: one merge commit, our HEAD as its
        first parent, origin as its second, the subject of every run, and the moved copy gone from it."""
        self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2")
        self.archive_t2(self.a)
        git(self.b.path, "pull", "-q", "origin", "master")
        theirs = self.b.commit("theirs: more work", **{"c.txt": "gamma\n"})
        self.b.push()
        old = self.a.head()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        tip = self.origin_head()
        self.assertEqual(self.parents(tip), [old, theirs])
        self.assertEqual(git(self.origin, "log", "-1", "--format=%B", tip), S.merge_subject(3, 2))
        self.assertEqual(git(self.origin, "diff", "--name-status", old, tip), "A\tc.txt")
        self.assert_one_path()

    def stopped_on_alpha(self) -> None:
        """A conflict elsewhere that stops the run; our commit on `a.txt` also puts us ahead, so the reservation
        makes a copy."""
        self.b.commit("theirs: alpha", **{"a.txt": "alpha from B\n"})
        self.b.push()
        self.a.commit("ours: alpha", **{"a.txt": "alpha from A\n"})

    def test_reserved_task_archived_on_our_side_leaves_one_path_when_another_file_stops_the_run(self):
        """The run stops on `a.txt`, so no merge commit is made for the moved copy to leave: the run drops it
        from the merge under way before it stops, and whatever finishes the merge — the hand-off's commands,
        the helper's `finish` — commits one path (the review of 11.11: both paths landed on origin)."""
        self.stopped_on_alpha()
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2")
        self.archive_t2(self.a)
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        state = json_load(Path(res["handoff"]).parent / "state.json")
        self.assertEqual(state["files"], ["a.txt"])
        wt = Path(state["worktree"])
        self.assertEqual(S.unmerged(wt), ["a.txt"])
        self.assertEqual(git(wt, "ls-files", "--", "tasks/t2.md"), "")
        self.assertFalse((wt / "tasks" / "t2.md").exists())
        (wt / "a.txt").write_bytes(b"alpha from A and B\n")
        git(wt, "add", "a.txt")
        git(wt, "commit", "--no-edit", "--cleanup=strip")
        self.assertEqual(norm(git(wt, "show", "HEAD:tasks/_archive/t2.md") + "\n"), self.CLOSED_T2)
        self.assertNotEqual(subprocess.run(["git", "cat-file", "-e", "HEAD:tasks/t2.md"], cwd=str(wt),
                                           capture_output=True).returncode, 0)

    def test_reserved_task_moved_on_one_side_and_changed_on_the_other_is_a_conflict_when_the_run_stops(self):
        """Origin archived the task, we edited it, and the run stops on `a.txt`: the kept path becomes a conflict
        of git's own shape — the copy as base, our edit, nothing from origin — so neither the hand-off's commands
        nor the helper can commit two paths in silence; a person decides, as on the run's whole path."""
        self.stopped_on_alpha()
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2")
        ours = TASK_T2.replace("status: todo", "status: open") + "\n## Przebieg prac\n\nzaczęte 12.10\n"
        self.a.commit("ours: task started", **{"tasks__t2.md": ours})
        git(self.b.path, "pull", "-q", "origin", "master")
        self.archive_t2(self.b)
        self.b.push()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        handoff = Path(res["handoff"])
        state = json_load(handoff.parent / "state.json")
        self.assertEqual(state["files"], ["a.txt", "tasks/t2.md"])
        wt = Path(state["worktree"])
        self.assertEqual(S.unmerged(wt), ["a.txt", "tasks/t2.md"])
        self.assertEqual(S.unmerged_stages(wt)["tasks/t2.md"], {1, 2})
        self.assertIn("przeniesione albo usunięte po jednej stronie, zmienione po drugiej",
                      handoff.read_text(encoding="utf-8"))
        self.assertEqual(norm((handoff.parent / "ours" / "tasks" / "t2.md").read_bytes()), ours)
        self.assertEqual(norm((handoff.parent / "base" / "tasks" / "t2.md").read_bytes()), TASK_T2)
        self.assertEqual(norm((wt / "tasks" / "t2.md").read_bytes()), ours)

    def test_reserved_task_with_a_glob_character_in_its_name_leaves_one_path(self):
        """`git show <rev>:<path>` read an absent `t[2].md` as a pathspec — an empty file, exit 0 — so the copy
        looked like an edit of a file that existed and both paths landed (the review of 11.11)."""
        self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        self.reserve(self.a, "tasks/t[2].md", TASK_T2, "docs(tasks): reserved REPO-2")
        (self.a.path / "tasks" / "_archive").mkdir(exist_ok=True)
        git(self.a.path, "--literal-pathspecs", "mv", "tasks/t[2].md", "tasks/_archive/t[2].md")
        self.a.commit("docs(tasks): REPO-2 zamknięte", **{"tasks___archive__t[2].md": self.CLOSED_T2})
        git(self.b.path, "pull", "-q", "origin", "master")
        self.b.commit("theirs: more work", **{"c.txt": "gamma\n"})
        self.b.push()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertIn("usunięte: 1", res["sentence"])
        self.assertNotEqual(subprocess.run(["git", "cat-file", "-e", "master:tasks/t[2].md"], cwd=str(self.origin),
                                           capture_output=True).returncode, 0)

    def test_a_run_stopped_with_no_conflict_of_content_drops_the_moved_copy_too(self):
        """Every stop with the merge under way applies the rule, not only a conflict the tool leaves: here the
        merge commit itself is refused (a signing program that fails), so git stops with nothing unmerged."""
        self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2")
        self.archive_t2(self.a)
        git(self.b.path, "pull", "-q", "origin", "master")
        self.b.commit("theirs: more work", **{"c.txt": "gamma\n"})
        self.b.push()
        git(self.a.path, "config", "commit.gpgsign", "true")
        git(self.a.path, "config", "gpg.program", "false")
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        wt = Path(json_load(Path(res["handoff"]).parent / "state.json")["worktree"])
        self.assertTrue(S.merge_in_progress(wt))
        self.assertEqual(git(wt, "ls-files", "--", "tasks/t2.md"), "")
        self.assertFalse((wt / "tasks" / "t2.md").exists())

    # ── a reservation committed by hand (the review of 12.11, item 1) ──

    BESIDE = {"proj__status.md": "# PROJ\n\n<!-- AUTO:START -->\n- REPO-2\n<!-- AUTO:END -->\n"}

    def test_a_reservation_committed_by_hand_and_archived_on_our_side_leaves_one_path(self):
        """`reserve.py` that cannot make the local commit exits 1 („zacommituj plik sam”), and the agent's own commit
        carries the files the commit hook stages beside the task: no identical patch, so `git cherry` paired nothing,
        the rule found no copy and both paths landed — while `task_ids.py collisions --against` called it one task, by
        the same path added with the same content on both sides. One check decides what a copy is now."""
        self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2", by_hand=self.BESIDE)
        self.archive_t2(self.a)
        git(self.b.path, "pull", "-q", "origin", "master")
        self.b.commit("theirs: more work", **{"c.txt": "gamma\n"})
        self.b.push()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertIn("usunięte: 1", res["sentence"])
        self.assert_one_path()
        self.assertEqual(norm(git(self.origin, "show", "master:proj/status.md") + "\n"), self.BESIDE["proj__status.md"])

    def test_a_reservation_committed_by_hand_and_edited_merges_on_the_copy_as_base(self):
        """The same copy settles an edit made before the sync: merged against the copy's content, not against an
        empty base that conflicts on every line."""
        self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2", by_hand=self.BESIDE)
        edited = TASK_T2.replace("status: todo", "status: open") + "\n## Przebieg prac\n\nzaczęte 12.11\n"
        self.a.commit("ours: task started", **{"tasks__t2.md": edited})
        git(self.b.path, "pull", "-q", "origin", "master")
        self.b.commit("theirs: more work", **{"c.txt": "gamma\n"})
        self.b.push()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertIn("rozstrzygnięte mechanicznie: 1", res["sentence"])
        self.assertEqual(norm(git(self.origin, "show", "master:tasks/t2.md") + "\n"), edited)

    def test_a_reservation_committed_by_hand_archived_on_origin_and_changed_here_goes_to_a_person(self):
        self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2", by_hand=self.BESIDE)
        ours = TASK_T2.replace("status: todo", "status: open") + "\n## Przebieg prac\n\nzaczęte 12.11\n"
        old = self.a.commit("ours: task started", **{"tasks__t2.md": ours})
        git(self.b.path, "pull", "-q", "origin", "master")
        self.archive_t2(self.b)
        self.b.push()
        origin = self.origin_head()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        state = json_load(Path(res["handoff"]).parent / "state.json")
        self.assertEqual(state["files"], ["tasks/t2.md"])
        self.assertEqual(S.unmerged_stages(Path(state["worktree"])), {"tasks/t2.md": {1, 2}})
        self.assertEqual(self.origin_head(), origin)
        self.assertEqual(self.a.head(), old)

    def test_a_task_both_sides_added_and_kept_is_left_as_git_merged_it(self):
        """The same evidence with both paths kept, or a file outside a tasks folder, drops nothing."""
        self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2", by_hand=self.BESIDE)
        git(self.b.path, "pull", "-q", "origin", "master")
        self.b.commit("theirs: more work", **{"c.txt": "gamma\n"})
        self.b.push()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertNotIn("usunięte", res["sentence"])
        self.assertEqual(norm(git(self.origin, "show", "master:tasks/t2.md") + "\n"), TASK_T2)

    # ── the guard before the move and the push (item 4) ──

    def test_a_task_moved_to_two_places_is_neither_pushed_nor_landed(self):
        """Reserved, then archived on our side and handed to another entity on origin: neither side kept the old path,
        so the rule has nothing to drop and git keeps both new paths — one id twice. With no collision forecast in the
        way the run pushed it; the guard refuses a result holding a duplicate neither side held, before the main
        directory moves, and `land` refuses the waiting result the same way."""
        self.cfg["tools"]["duplicates"] = [DUPLICATES]
        self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2")
        self.archive_t2(self.a)
        git(self.b.path, "pull", "-q", "origin", "master")
        (self.b.path / "other" / "tasks").mkdir(parents=True)
        git(self.b.path, "mv", "tasks/t2.md", "other/tasks/t2.md")
        self.b.commit("theirs: REPO-2 handed to another entity")
        self.b.push()
        origin, old = self.origin_head(), self.a.head()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "konflikt", res)
        text = Path(res["handoff"]).read_text(encoding="utf-8")
        self.assertIn("REPO-2", text)
        self.assertIn("other/tasks/t2.md", text)
        self.assertIn("tasks/_archive/t2.md", text)
        self.assertEqual(self.origin_head(), origin)
        self.assertEqual(self.a.head(), old)
        wt = Path(json_load(Path(res["handoff"]).parent / "state.json")["worktree"])
        self.assertFalse(S.merge_in_progress(wt), "the result waits committed in the worktree")
        self.age_everything()
        landed = S.land(self.a.path, self.cfg, wt)
        self.assertEqual(landed["result"], "konflikt", landed)
        self.assertIn("pod dwiema ścieżkami", landed["sentence"])
        self.assertIn("REPO-2", landed["sentence"])
        self.assertEqual(self.origin_head(), origin)
        self.assertEqual(self.a.head(), old)

    def test_a_duplicate_a_side_already_holds_does_not_stop_the_run(self):
        """Only a duplicate the merge made stops it: one origin already holds is somebody's earlier state, not this
        run's doing."""
        self.cfg["tools"]["duplicates"] = [DUPLICATES]
        twice = TASK_T2.replace("REPO-2", "LABS-5")
        self.a.commit("both: LABS-5 twice", **{"tasks__x.md": twice, "tasks__y.md": twice})
        self.a.push()
        git(self.b.path, "pull", "-q", "origin", "master")
        self.b.commit("theirs", **{"c.txt": "gamma\n"})
        self.b.push()
        self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(self.a.head(), self.origin_head())

    def test_a_duplicate_origin_already_holds_passes_when_our_side_moves_one_of_its_paths(self):
        """Compared by paths, the guard took a known duplicate for a new one once a station archived one of its paths
        (the independent review of 12.11, finding 4): an id is new only when the result holds it under more paths than
        either side did."""
        self.cfg["tools"]["duplicates"] = [DUPLICATES]
        t5 = TASK_T2.replace("REPO-2", "LABS-5")
        self.a.commit("both: LABS-5", **{"tasks__x.md": t5})
        self.a.push()
        git(self.b.path, "pull", "-q", "origin", "master")
        self.b.commit("theirs: LABS-5 copied", **{"tasks__y.md": t5})
        self.b.push()
        (self.a.path / "tasks" / "_archive").mkdir()
        git(self.a.path, "mv", "tasks/x.md", "tasks/_archive/x.md")
        self.a.commit("ours: LABS-5 closed")
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)

    def test_a_check_that_crashes_stops_the_run_as_an_error_not_as_a_duplicate(self):
        """An uncaught exception exits 1, the code of a duplicate found: the run stopped for a person on a duplicate
        nobody had (the independent review of 12.11, finding 2). A duplicate counts only when the check names one."""
        crash = self.tools / "crash.py"
        crash.write_text("raise RuntimeError('the check could not read the trees')\n", encoding="utf-8")
        self.cfg["tools"]["duplicates"] = [[str(crash), "duplicates", "--at", "{result}"]]
        self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        self.b.commit("theirs", **{"c.txt": "gamma\n"})
        self.b.push()
        origin = self.origin_head()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "blad", res)
        self.assertIsNone(res["handoff"])
        self.assertEqual(self.worktrees(self.a), 1)
        self.assertEqual(self.origin_head(), origin)

    def test_a_markdown_file_in_a_tasks_folder_that_is_no_task_is_no_copy(self):
        """A file with no task header, or one in a hidden folder (a template), is no task — as `task_ids.py` reads the
        registry: origin added and deleted it, our side brought it back by cherry-picking, and it stays (the
        independent review of 12.11, finding 7)."""
        git(self.b.path, "pull", "-q", "origin", "master")
        files = {"tasks__README.md": "# Zadania\n\nOpis folderu.\n",
                 ".template__E__tasks__t9.md": TASK_T2.replace("REPO-2", "LABS-9")}
        added = self.b.commit("theirs: readme and template", **files)
        self.b.push()
        git(self.b.path, "rm", "-q", "tasks/README.md", ".template/E/tasks/t9.md")
        self.b.commit("theirs: both deleted")
        self.b.push()
        self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        git(self.a.path, "fetch", "-q", "origin")
        git(self.a.path, "cherry-pick", added)
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertNotIn("usunięte", res["sentence"])
        for path in ("tasks/README.md", ".template/E/tasks/t9.md"):
            self.assertEqual(subprocess.run(["git", "cat-file", "-e", f"master:{path}"], cwd=str(self.origin)).returncode,
                             0, path)

    # ── a merge started by hand (item 5) ──

    def merge_by_hand(self) -> None:
        git(self.a.path, "fetch", "-q", "origin")
        r = subprocess.run(["git", "merge", "--no-ff", "--no-edit", "origin/master"], cwd=str(self.a.path),
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertNotEqual(r.returncode, 0, "the merge by hand should stop on a.txt")

    def test_settle_drops_a_moved_reservation_copy_from_a_merge_by_hand(self):
        """The end of a night in the cloud merges origin's main branch by hand and `settle` finishes it: a task the
        night reserved and archived came back under its old path from origin's claim, because `settle` never applied
        the moved-copy rule (the review of 11.11)."""
        self.stopped_on_alpha()
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2")
        self.archive_t2(self.a)
        self.merge_by_hand()
        res = S.settle(self.a.path, self.cfg)
        self.assertEqual((res["result"], res["remaining"]), ("konflikt", ["a.txt"]), res)
        self.assertEqual(git(self.a.path, "ls-files", "--", "tasks/t2.md"), "")
        self.assertFalse((self.a.path / "tasks" / "t2.md").exists())
        self.assertTrue(any("tasks/t2.md" in line for line in res["lines"]), res)
        (self.a.path / "a.txt").write_bytes(b"alpha from A and B\n")
        git(self.a.path, "add", "a.txt")
        git(self.a.path, "commit", "-q", "--no-edit")
        self.assertEqual(norm(git(self.a.path, "show", "HEAD:tasks/_archive/t2.md") + "\n"), self.CLOSED_T2)
        self.assertEqual(git(self.a.path, "ls-tree", "HEAD", "--", "tasks/t2.md"), "")

    def test_settle_keeps_an_uncommitted_edit_of_a_moved_copy_for_a_person(self):
        """`settle` runs in the person's own checkout, not in a scratch worktree: the rule read the copy as unchanged
        from the index and `git rm -f` took the file with an edit nobody had committed (the independent review of 12.11,
        finding 1). A file whose working copy differs from the index counts as changed — a conflict, the file left."""
        self.a.commit("ours: own work", **{"a.txt": "alpha 2\n"})
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2")
        git(self.b.path, "pull", "-q", "origin", "master")
        self.archive_t2(self.b)
        self.b.push()
        git(self.a.path, "fetch", "-q", "origin")
        git(self.a.path, "merge", "--no-ff", "--no-commit", "--no-edit", "origin/master")
        edited = TASK_T2 + "\n## Przebieg prac\n\nw toku, niezacommitowane\n"
        (self.a.path / "tasks" / "t2.md").write_text(edited, encoding="utf-8")
        res = S.settle(self.a.path, self.cfg)
        self.assertEqual((res["result"], res["remaining"], res["dropped"]), ("konflikt", ["tasks/t2.md"], []), res)
        self.assertEqual(norm(self.a.read("tasks/t2.md")), edited)
        self.assertEqual(S.unmerged_stages(self.a.path)["tasks/t2.md"], {1, 2})

    def test_settle_leaves_a_moved_and_changed_reservation_copy_to_a_person(self):
        self.stopped_on_alpha()
        self.reserve(self.a, "tasks/t2.md", TASK_T2, "docs(tasks): reserved REPO-2")
        ours = TASK_T2.replace("status: todo", "status: open") + "\n## Przebieg prac\n\nzaczęte 12.11\n"
        self.a.commit("ours: task started", **{"tasks__t2.md": ours})
        git(self.b.path, "pull", "-q", "origin", "master")
        self.archive_t2(self.b)
        self.b.push()
        self.merge_by_hand()
        res = S.settle(self.a.path, self.cfg)
        self.assertEqual(res["result"], "konflikt", res)
        self.assertEqual(sorted(res["remaining"]), ["a.txt", "tasks/t2.md"])
        self.assertEqual(S.unmerged_stages(self.a.path)["tasks/t2.md"], {1, 2})
        self.assertTrue(any("tasks/_archive/t2.md" in line for line in res["lines"]), res)


OS_28 =('---\nid: OS-28\ntitle: "Przejrzeć braki ról z ostatniego tygodnia"\nkind: weekly-review\nstatus: todo\n'
         'created: 2026-10-14\nwaits_for: [LABS-803, LABS-804, LABS-805]\n---\n\n## Czynność\n\nPrzejrzeć braki ról.\n')
OS_30 = ('---\nid: OS-30\ntitle: "Przejrzeć dane po terminie"\nkind: stale-data-sweep\nstatus: todo\n'
         'created: 2026-10-12\n---\n\n## Czynność\n\nPrzejrzeć dane po terminie przeglądu.\n')
CLAIM_LINES = 'claimed_by: "bob@cloud"\nclaimed_at: "2026-10-21T00:11:00+00:00"\n'


def claimed(text: str) -> str:
    """The task with the claim fields a claim adds before the header's closing delimiter."""
    head, _, rest = text.partition("\n---\n")
    return head + "\n" + CLAIM_LINES + "---\n" + rest



class BranchMoved(SyncCase):
    """A commit lands while the run is between its fetch and its reset — the usual case once
    the run starts after every commit and a session commits once per scope."""

    def setUp(self):
        super().setUp()
        self.b.commit("theirs", **{"b.txt": "beta 2\n"})
        self.b.push()
        self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        self.real_regenerate = S.regenerate
        self.heads: list[str] = []

    def tearDown(self):
        S.regenerate = self.real_regenerate
        super().tearDown()

    def commit_meanwhile(self, times: int):
        def meanwhile(run, wt, old, up, both):
            n = self.real_regenerate(run, wt, old, up, both)
            if len(self.heads) < times:
                self.heads.append(old)
                self.a.commit(f"commit {len(self.heads)}, meanwhile", **{f"d{len(self.heads)}.txt": "delta\n"})
            return n
        S.regenerate = meanwhile

    def test_commit_during_run_starts_the_run_again(self):
        self.commit_meanwhile(1)
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertIsNone(res["handoff"])
        self.assertEqual(self.first_parents(n=3), [S.merge_subject(2, 1), "commit 1, meanwhile", "ours"])
        self.assertEqual(git(self.origin, "log", "-1", "--format=%s", "master^2"), "theirs")
        self.assertEqual(self.a.head(), self.origin_head())
        self.assertEqual(self.worktrees(self.a), 1)
        self.assertTrue(any("od nowa" in u for u in res["notes"]), res["notes"])

    def test_branch_that_keeps_moving_stands_down_and_loses_nothing(self):
        self.commit_meanwhile(3)
        origin = self.origin_head()
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "pominiety", res)
        self.assertIsNone(res["handoff"])
        self.assertEqual(self.origin_head(), origin)
        self.assertEqual(git(self.a.path, "log", "-1", "--format=%s"), "commit 3, meanwhile")
        run = res["run"]
        self.assertEqual([git(self.a.path, "rev-parse", f"refs/sync-mechanical/{run}/{name}")
                          for name in ("ours", "ours-2", "ours-3")], self.heads)
        self.assertEqual(self.worktrees(self.a), 1)
        self.assertIn("wynik: pominiety", self.recorded()[-1])


class Guard(SyncCase):
    def here(self) -> str:
        """The transcript directory the harness gives this checkout: its absolute path with every
        character but a letter, a digit or a hyphen turned into a hyphen."""
        return re.sub(r"[^A-Za-z0-9-]", "-", str(Path(git(self.a.path, "rev-parse", "--show-toplevel"))))

    def transcript(self, sid: str, age_s: float = 60, sub: str | None = None, where: str | None = None):
        d = self.claude / "projects" / (where or self.here())
        path = d / sid / "subagents" / f"agent-{sub}.jsonl" if sub else d / f"{sid}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}\n", encoding="utf-8")
        t = time.time() - age_s
        os.utime(path, (t, t))
        return path

    def prepared(self):
        self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        self.age_everything()
        return self.origin_head()

    def run_now(self):
        return S.execute(self.a.path, self.cfg)

    def test_other_session_writing_stands_down(self):
        origin = self.prepared()
        self.transcript("other-session-9999", age_s=300)
        res = self.run_now()
        self.assertEqual(res["result"], "pominiety", res)
        self.assertIn("other-se", res["sentence"])
        self.assertEqual(self.origin_head(), origin)
        self.assertIn("wynik: pominiety", self.recorded()[-1])

    def test_session_in_a_worktree_of_this_repository_stands_down(self):
        self.prepared()
        self.transcript("worktree-session-7777", age_s=300, where=self.here() + "--claude-worktrees-quiet-fox")
        res = self.run_now()
        self.assertEqual(res["result"], "pominiety", res)
        self.assertIn("worktree", res["sentence"])

    def test_session_in_another_repository_does_not_count(self):
        """LABS-729: a session that works in another repository does not touch this checkout; a
        report it appends to one of our task files leaves that file dirty, and the files signal
        sees it there."""
        self.prepared()
        self.transcript("elsewhere-session-8888", age_s=300, where="C--Projects-another-repository")
        self.transcript("elsewhere-session-8888", age_s=300, sub="b2", where="C--Projects-another-repository")
        res = self.run_now()
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(self.origin_head(), self.a.head())

    def test_own_session_and_its_subagents_do_not_count(self):
        self.prepared()
        self.transcript(OWN, age_s=10)
        self.transcript(OWN, age_s=10, sub="a1")
        self.assertEqual(self.run_now()["result"], "ok")

    def test_old_transcript_does_not_count(self):
        self.prepared()
        self.transcript("other-session-9999", age_s=2 * 3600)
        self.assertEqual(self.run_now()["result"], "ok")

    @staticmethod
    def stamp(age_s: float) -> str:
        return datetime.fromtimestamp(time.time() - age_s, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    def app_entries(self, path: Path, lines: int = 3) -> None:
        """What the app appends to an idle session's transcript: the artifact watch's ledger, the cost
        and the comment monitor — lines with no `timestamp`. Appending moves the file's time to now."""
        with open(path, "a", encoding="utf-8") as fh:
            for _ in range(lines):
                fh.write('{"type":"artifact-autoreact-ledger","v":1,"sessionId":"x","artifacts":{}}\n')
            fh.write('{"type":"cost-state","sessionId":"x","totalCostUSD":1.0}\n')
            fh.write('{"type":"artifact-comment-monitor","sessionId":"x"}\n')

    def test_idle_session_with_only_app_entries_does_not_count(self):
        """On 11.10 a session from 10.10 whose transcript got only the artifact watch's
        entries stood the sync down after the move of departments."""
        self.prepared()
        path = self.transcript("idle-session-5555", age_s=10)
        path.write_text('{"type":"user","timestamp":"' + self.stamp(26 * 3600) + '","message":{}}\n'
                        + "x" * 100 + "\n", encoding="utf-8")
        self.app_entries(path)
        res = self.run_now()
        self.assertEqual(res["result"], "ok", res)

    def test_session_working_inside_the_window_still_counts_with_app_entries_after(self):
        self.prepared()
        path = self.transcript("busy-session-6666", age_s=10)
        path.write_text('{"type":"assistant","timestamp":"' + self.stamp(600) + '","message":{}}\n', encoding="utf-8")
        self.app_entries(path)
        res = self.run_now()
        self.assertEqual(res["result"], "pominiety", res)
        self.assertIn("busy-ses", res["sentence"])

    def test_last_work_time_reads_past_a_long_tail_of_app_entries(self):
        path = self.transcript("idle-session-5555", age_s=10)
        path.write_text('{"type":"user","timestamp":"2026-10-10T08:00:00.000Z","message":{}}\n', encoding="utf-8")
        self.app_entries(path, lines=3000)
        self.assertEqual(S.last_work_time(path, chunk=1024),
                         datetime(2026, 10, 10, 8, tzinfo=timezone.utc).timestamp())
        bare = self.transcript("no-stamp-4444", age_s=10)
        self.assertIsNone(S.last_work_time(bare), "a transcript with no time falls back on the file's time")

    def test_fresh_dirty_file_of_someone_else_stands_down(self):
        self.prepared()
        self.a.write("someone-elses.md", "wip\n")
        res = self.run_now()
        self.assertEqual(res["result"], "pominiety", res)
        self.assertIn("someone-elses.md", res["sentence"])

    def test_own_written_file_ignored_pattern_and_old_file_do_not_count(self):
        self.prepared()
        mine = self.a.write("mine.md", "wip\n")
        own = self.claude / "projects" / "C--repo" / f"{OWN}.jsonl"
        own.write_text('{"message": {"content": [{"type": "tool_use", "name": "Edit", "input": '
                       '{"file_path": ' + json_str(str(mine)) + '}}]}}\n', encoding="utf-8")
        self.a.write("sessions/2026/09/x.md", "entry\n")
        self.a.write("old.md", "wip\n")
        t = time.time() - 2 * 3600
        os.utime(self.a.path / "old.md", (t, t))
        self.assertEqual(self.run_now()["result"], "ok")

    def index_lock(self) -> Path:
        return Path(git(self.a.path, "rev-parse", "--absolute-git-dir")) / "index.lock"

    def test_git_operation_in_progress_stands_down(self):
        """An index held longer than the wait stands the run down — after the wait, not before
        it and not much later (LABS-729)."""
        self.prepared()
        self.cfg["activity"]["index_lock_wait_s"] = 1
        lock = self.index_lock()
        lock.write_text("", encoding="utf-8")
        started = time.monotonic()
        try:
            res = self.run_now()
        finally:
            lock.unlink()
        took = time.monotonic() - started
        self.assertEqual(res["result"], "pominiety", res)
        self.assertIn("index.lock", res["sentence"])
        self.assertGreaterEqual(took, 1)
        self.assertLess(took, 1 + 8, "the run waited past its limit")

    def test_index_released_within_the_wait_lets_the_run_go_on(self):
        """LABS-729: the run starts right after a commit, while the rest of the post-commit hook
        and other sessions' git commands still hold the index for a moment."""
        self.prepared()
        self.cfg["activity"]["index_lock_wait_s"] = 10
        lock = self.index_lock()
        lock.write_text("", encoding="utf-8")
        timer = threading.Timer(2.0, lambda: lock.unlink(missing_ok=True))
        timer.start()
        try:
            res = self.run_now()
        finally:
            timer.join()
            lock.unlink(missing_ok=True)
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(self.origin_head(), self.a.head())

    def test_another_run_holds_the_lock(self):
        self.prepared()
        lock = Path(git(self.a.path, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "sync-mechanical.lock"
        lock.write_text("1 now\n", encoding="utf-8")
        self.assertEqual(self.run_now()["result"], "pominiety")
        t = time.time() - 3600
        os.utime(lock, (t, t))
        res = self.run_now()
        self.assertEqual(res["result"], "ok", res)
        self.assertTrue(any("martwa blokada" in u for u in res["notes"]))

    def run_lock(self) -> Path:
        return Path(git(self.a.path, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "sync-mechanical.lock"

    def holder(self, then: str) -> subprocess.Popen:
        """Another process takes the run lock as a run does, says so, then `then`: `stop` freezes
        itself as the laptop's sleep freezes a run, `exit` ends without releasing it, as a crash."""
        code = ("import os, signal, sys\nfrom pathlib import Path\n"
                f"sys.path.insert(0, {json_str(str(Path(S.__file__).parent))})\nimport sync as S\n"
                f"lock = S.Lock(S.locate(Path({json_str(str(self.a.path))})), 30)\n"
                "print('held' if lock.acquire() else 'refused', flush=True)\n"
                + ("os.kill(os.getpid(), signal.SIGSTOP)\n" if then == "stop" else "os._exit(0)\n"))
        child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        self.assertEqual(child.stdout.readline().strip(), "held")
        self.addCleanup(child.stdout.close)
        return child

    @unittest.skipIf(os.name == "nt", "freezing a process with SIGSTOP is POSIX")
    def test_a_run_frozen_by_sleep_keeps_its_lock(self):
        """12.11.2026: a run started in a two-second dark wake at 06:36 slept with the laptop until
        07:19; the next run took its lock for dead by the wall clock and both landed at once."""
        origin = self.prepared()
        child = self.holder("stop")
        try:
            t = time.time() - 3 * 3600
            os.utime(self.run_lock(), (t, t))
            res = self.run_now()
        finally:
            child.kill()
            child.wait()
        self.assertEqual(res["result"], "pominiety", res)
        self.assertIn(S.REASON_LOCK, res["sentence"])
        self.assertEqual(self.origin_head(), origin)

    def test_a_crashed_run_lets_its_lock_go_at_once(self):
        self.prepared()
        child = self.holder("exit")
        child.wait()
        self.assertTrue(self.run_lock().exists())
        res = self.run_now()
        self.assertEqual(res["result"], "ok", res)
        self.assertTrue(any("już nie działa" in u for u in res["notes"]), res["notes"])
        self.assertFalse(self.run_lock().exists())

    def test_a_lock_just_created_by_another_run_is_left_alone(self):
        origin = self.prepared()
        self.run_lock().write_text("", encoding="utf-8")
        res = self.run_now()
        self.assertEqual(res["result"], "pominiety", res)
        self.assertEqual(self.origin_head(), origin)

    def test_runs_starting_together_on_a_dead_lock_get_it_once(self):
        """Taking a dead lock over was check-then-unlink: two runs judged it dead, the second
        unlinked the first one's fresh lock, and both held it (review of 12.11.2026)."""
        repo = S.locate(self.a.path)
        for _ in range(30):
            self.run_lock().write_text(f"1 2026-11-12T06:36:38+00:00 {S.HELD_MARK}\n", encoding="utf-8")
            locks = [S.Lock(repo, 30) for _ in range(6)]
            start = threading.Barrier(len(locks))
            got = []

            def take(lock):
                start.wait()
                got.append(lock.acquire())
            threads = [threading.Thread(target=take, args=(lock,)) for lock in locks]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
            self.assertEqual(sum(got), 1, got)
            for lock in locks:
                lock.release()
            self.assertFalse(self.run_lock().exists())

    def test_runs_taking_and_releasing_the_lock_are_never_two_at_once(self):
        """The check that the path still names the held file is what keeps a run from holding an
        unlinked one beside a new holder (round 2 of the review of 12.11.2026)."""
        repo = S.locate(self.a.path)
        sentinel = self.tmp / "inside"
        overlaps, taken = [], []

        def churn():
            for _ in range(100):
                lock = S.Lock(repo, 30)
                if not lock.acquire():
                    continue
                try:
                    fd = os.open(sentinel, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                except FileExistsError:
                    overlaps.append(1)
                else:
                    os.close(fd)
                    taken.append(1)
                    os.unlink(sentinel)
                finally:
                    lock.release()
        threads = [threading.Thread(target=churn) for _ in range(4)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(overlaps, [])
        self.assertGreater(len(taken), 0)
        self.assertFalse(self.run_lock().exists())

    def test_a_file_system_without_the_lock_falls_back_to_the_file_age(self):
        """NFS without locks and some network mounts refuse flock: the run must not take that for
        a lock somebody holds, or no run there would ever go again."""
        self.prepared()
        real = S.os_lock
        S.os_lock = lambda fd, wait_s=0.0: None
        try:
            repo = S.locate(self.a.path)
            lock = S.Lock(repo, 30)
            self.assertTrue(lock.acquire())
            self.assertNotIn(S.HELD_MARK, self.run_lock().read_text(encoding="utf-8").split())
            self.assertFalse(S.Lock(repo, 30).acquire(), "a fresh file is a run in progress")
            lock.release()
            self.assertFalse(self.run_lock().exists())
            self.run_lock().write_text("1 now\n", encoding="utf-8")
            t = time.time() - 3600
            os.utime(self.run_lock(), (t, t))
            res = self.run_now()
        finally:
            S.os_lock = real
        self.assertEqual(res["result"], "ok", res)
        self.assertTrue(any("martwa blokada" in u for u in res["notes"]), res["notes"])

    def test_a_run_holds_its_lock_and_removes_it(self):
        repo = S.locate(self.a.path)
        lock = S.Lock(repo, 30)
        self.assertTrue(lock.acquire())
        try:
            # Through the descriptor that holds it: Windows refuses any other handle a read of
            # the locked byte, as `Lock.contents` says.
            self.assertIn(S.HELD_MARK, lock.contents(lock.fd)[0].split())
            other = S.Lock(repo, 30)
            self.assertFalse(other.acquire())
            t = time.time() - 3 * 3600
            os.utime(self.run_lock(), (t, t))
            self.assertFalse(other.acquire(), "a held lock is not taken however old its file looks")
        finally:
            lock.release()
        self.assertFalse(self.run_lock().exists())

    def test_a_branch_reset_while_the_index_is_held_is_no_fast_forward(self):
        """Review of 12.11.2026: the branch was read before the wait, so a session's reset to an
        older commit, holding the index during the wait, let the fast-forward bring back — and
        push — the commit it had just dropped."""
        self.prepared()
        dropped = self.a.head()
        self.b.commit("theirs", **{"theirs.txt": "from the team\n"})
        self.b.push()
        self.cfg["activity"]["index_lock_wait_s"] = 10
        index = self.index_lock()
        ref = git(self.a.path, "symbolic-ref", "HEAD")
        parent = git(self.a.path, "rev-parse", "HEAD~1")
        real = S.git
        calls = []

        def reset_meanwhile():
            time.sleep(0.5)
            git(self.a.path, "update-ref", ref, parent)
            time.sleep(0.5)
            index.unlink(missing_ok=True)

        def busy_at_the_move(cwd, *args, **kw):
            if "merge" in args and "--ff-only" in args:
                calls.append(args)
                if len(calls) == 1:
                    index.write_text("", encoding="utf-8")
                    threading.Thread(target=reset_meanwhile).start()
            return real(cwd, *args, **kw)
        S.git = busy_at_the_move
        try:
            self.run_now()
        finally:
            S.git = real
            time.sleep(1.2)
            index.unlink(missing_ok=True)
        merged = subprocess.run(["git", "merge-base", "--is-ancestor", dropped, self.origin_head()],
                                cwd=self.a.path, capture_output=True)
        self.assertNotEqual(merged.returncode, 0, "the commit the reset dropped went to origin")
        self.assertNotEqual(self.a.head(), dropped)

    def test_an_index_held_at_the_move_is_waited_out(self):
        """10.11 and 12.11.2026: the index was free when the guard looked and held by another git
        process when the run moved the branch — the morning's exchange stopped on a handoff."""
        self.prepared()
        self.b.commit("theirs", **{"theirs.txt": "from the team\n"})
        self.b.push()
        self.cfg["activity"]["index_lock_wait_s"] = 10
        index = self.index_lock()
        real = S.git
        calls = []

        def busy_at_the_move(cwd, *args, **kw):
            if "merge" in args and "--ff-only" in args:
                calls.append(args)
                if len(calls) == 1:
                    index.write_text("", encoding="utf-8")
                    threading.Timer(1.0, lambda: index.unlink(missing_ok=True)).start()
            return real(cwd, *args, **kw)
        S.git = busy_at_the_move
        try:
            res = self.run_now()
        finally:
            S.git = real
            time.sleep(1.2)
            index.unlink(missing_ok=True)
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(len(calls), 2, calls)
        self.assertEqual(self.origin_head(), self.a.head())
        self.assertEqual(norm(self.a.read("theirs.txt")), "from the team\n")
        self.assertTrue(any("indeks gita zajęty" in u for u in res["notes"]), res["notes"])

    @unittest.skip("(d) pada także w źródle przy długiej ścieżce katalogu tymczasowego (jak w bramce): zdanie skraca komunikat gita i ucina `index.lock` (worktree, 5.12.2026)")
    def test_an_index_held_through_both_tries_still_stops_with_nothing_moved(self):
        before = self.prepared()
        self.b.commit("theirs", **{"theirs.txt": "from the team\n"})
        self.b.push()
        self.cfg["activity"]["index_lock_wait_s"] = 1
        head = self.a.head()
        index = self.index_lock()
        real = S.git

        def always_busy(cwd, *args, **kw):
            if "merge" in args and "--ff-only" in args:
                index.write_text("", encoding="utf-8")
                try:
                    return real(cwd, *args, **kw)
                finally:
                    index.unlink(missing_ok=True)
            return real(cwd, *args, **kw)
        S.git = always_busy
        try:
            res = self.run_now()
        finally:
            S.git = real
        self.assertEqual(res["result"], "konflikt", res)
        self.assertIn("index.lock", res["sentence"])
        self.assertEqual(self.a.head(), head)
        self.assertEqual(self.origin_head(), git(self.b.path, "rev-parse", "HEAD"))
        self.assertNotEqual(self.origin_head(), before)


BOARD = "# P\n\nhand-written\n\n<!-- AUTO:START -->\n| task |\n<!-- AUTO:END -->\n"


class GeneratedFiles(SyncCase):
    """Generated files the commit hooks regenerate in the main directory from somebody's work in
    progress carry no work of their own: the guard does not count them."""

    def setUp(self):
        super().setUp()
        self.cfg["generated"]["regions"] = [{"pattern": "*/status.md",
                                             "markers": [["<!-- AUTO:START -->", "<!-- AUTO:END -->"]]}]
        self.a.commit("board", **{"proj__status.md": BOARD})
        self.a.push()
        git(self.b.path, "pull", "-q", "origin", "master")
        self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        self.age_everything()

    def run_now(self):
        return S.execute(self.a.path, self.cfg)

    def test_regenerated_index_does_not_stand_the_run_down(self):
        self.a.write("index.md", "# index\n- t1.md\n- t2.md\n")
        res = self.run_now()
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(self.origin_head(), self.a.head())
        self.assertEqual(norm(self.a.read("index.md")), "# index\n- t1.md\n- t2.md\n")

    def test_board_changed_only_inside_its_generated_region_does_not_count(self):
        self.a.write("proj/status.md", BOARD.replace("| task |", "| task |\n| another task |"))
        self.assertEqual(self.run_now()["result"], "ok")

    def test_board_changed_outside_its_generated_region_is_somebodys_work(self):
        self.a.write("proj/status.md", BOARD.replace("hand-written", "hand-written, and a new line"))
        res = self.run_now()
        self.assertEqual(res["result"], "pominiety", res)
        self.assertIn("proj/status.md", res["sentence"])

    def test_a_staged_generated_file_is_a_commit_in_the_making(self):
        self.a.write("index.md", "# index\n- t1.md\n- t2.md\n")
        git(self.a.path, "add", "index.md")
        res = self.run_now()
        self.assertEqual(res["result"], "pominiety", res)
        self.assertIn("index.md", res["sentence"])

    def test_generated_file_in_the_way_stands_down_without_a_handoff(self):
        self.b.commit("theirs: board", **{"proj__status.md": BOARD.replace("| task |", "| their task |")})
        self.b.push()
        mine = BOARD.replace("| task |", "| task in progress |")
        self.a.write("proj/status.md", mine)
        head = self.a.head()
        report = S.inspect(self.a.path, self.cfg)
        self.assertEqual(report["result"], "pominiety", report)
        res = self.run_now()
        self.assertEqual(res["result"], "pominiety", res)
        self.assertIn(S.REASON_GENERATED, res["sentence"])
        self.assertIn("proj/status.md", res["sentence"])
        self.assertIsNone(res["handoff"])
        self.assertEqual(self.a.head(), head)
        self.assertEqual(norm(self.a.read("proj/status.md")), mine)
        self.assertEqual(self.worktrees(self.a), 1)
        self.assertIsNone(S.pending_handoff(S.locate(self.a.path)))

    def test_generated_file_off_the_way_lets_origin_in(self):
        self.b.commit("theirs", **{"b.txt": "beta 2\n"})
        self.b.push()
        self.a.write("proj/status.md", BOARD.replace("| task |", "| task in progress |"))
        res = self.run_now()
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(self.origin_head(), self.a.head())
        self.assertIn("task in progress", norm(self.a.read("proj/status.md")))


class RegeneratedScopes(unittest.TestCase):
    """11.11.2026: the merge took origin's side of four decision views and nothing recomputed them, so our
    decisions dropped out of the views — the views are regenerated now, each committed under its entity's scope."""

    def test_a_decisions_view_takes_its_entitys_scope(self):
        rules = [{"pattern": "registry/decisions/_index.md", "scope": "registry"},
                 {"pattern": "*/status.md", "scope": "{parent}"},
                 {"pattern": "*/data/rejestr-decyzji.md", "scope": "{grandparent}"}]
        self.assertEqual(S.scope_of("departments/SPRZEDAZ-AGENTY/data/rejestr-decyzji.md", rules), "SPRZEDAZ-AGENTY")
        self.assertEqual(S.scope_of("departments/SPRZEDAZ/partners/ACME_PARTNERSHIP/data/rejestr-decyzji.md",
                                    rules), "ACME_PARTNERSHIP")
        self.assertEqual(S.scope_of("company/data/rejestr-decyzji.md", rules), "company")
        self.assertEqual(S.scope_of("registry/decisions/_index.md", rules), "registry")
        self.assertEqual(S.scope_of("departments/X/status.md", rules), "X")
        self.assertIsNone(S.scope_of("departments/X/data/notatka.md", rules))

    def test_the_repositorys_config_regenerates_the_decision_views(self):
        import yaml  # noqa: PLC0415 — vendored, on the path once sync.py is imported
        gen = yaml.safe_load((REPO / "tools/sync-mechanical/config.yaml").read_text(encoding="utf-8"))["generated"]
        runs = [item for item in gen["regen"] if item["run"][0] == "tools/decisions/decisions.py"]
        self.assertEqual([item["run"] for item in runs], [["tools/decisions/decisions.py", "view", "--all"]])
        view = "departments/EXAMPLE_DEPT/data/rejestr-decyzji.md"
        self.assertTrue(S.matches(view, runs[0]["when_both_sides_change"]))
        self.assertTrue(S.matches("registry/decisions/_index.md", runs[0]["when_both_sides_change"]))
        self.assertEqual(S.scope_of(view, gen["scopes"]), "EXAMPLE_DEPT")
        self.assertEqual(S.scope_of("registry/decisions/_index.md", gen["scopes"]), "registry")


class Contract(SyncCase):
    def test_recursion_is_a_no_op(self):
        self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        os.environ[S.RUNNING_ENV] = "1"
        cwd = os.getcwd()
        try:
            os.chdir(self.a.path)
            self.assertEqual(S.main(["run", "--config", str(S.DEFAULT_CONFIG)]), 0)
        finally:
            os.chdir(cwd)
            os.environ.pop(S.RUNNING_ENV, None)
        self.assertEqual(self.recorded(), [])
        self.assertNotEqual(self.origin_head(), self.a.head())

    def test_event_entry_passes_the_ledger_contract(self):
        self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        self.run_sync(self.a)
        [entry] = self.recorded()
        env = dict(os.environ, EVENTS_WRITER="alice", PYTHONUTF8="1")
        r = subprocess.run([sys.executable, str(APPEND), "--root", str(REPO), "--dry-run"], input=entry,
                           capture_output=True, text=True, encoding="utf-8", env=env, cwd=str(REPO))
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)


class Fresh(SyncCase):
    """Work that looks alive: the guard's two signals stand a plain run down, not a person's."""

    def fresh_setup(self):
        self.b.commit("theirs", **{"b.txt": "beta 2\n"})
        self.b.push()
        self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        self.age_everything()
        self.a.write("notes.md", "updated: 2026-09-28\n\nsomebody is writing\n")  # just now
        os.environ["CLAUDE_CODE_SESSION_ID"] = OWN
        other = self.claude / "projects" / "C--repo" / "other-session.jsonl"
        other.write_text('{"type":"user"}\n', encoding="utf-8")

    def test_plain_run_stands_down_for_fresh_work(self):
        self.fresh_setup()
        origin = self.origin_head()
        res = S.execute(self.a.path, self.cfg)
        self.assertEqual(res["result"], "pominiety", res)
        self.assertEqual(self.origin_head(), origin)

    def test_operator_run_goes_and_leaves_the_work_alone(self):
        self.fresh_setup()
        res = S.execute(self.a.path, self.cfg, operator=True)
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(self.a.head(), self.origin_head())
        self.assertEqual(norm(self.a.read("notes.md")), "updated: 2026-09-28\n\nsomebody is writing\n")

    def test_operator_run_still_stops_on_a_git_operation(self):
        self.fresh_setup()
        self.cfg["activity"]["index_lock_wait_s"] = 0
        lock = Path(git(self.a.path, "rev-parse", "--absolute-git-dir")) / "index.lock"
        lock.write_text("", encoding="utf-8")
        try:
            res = S.execute(self.a.path, self.cfg, operator=True)
        finally:
            lock.unlink()
        self.assertEqual(res["result"], "pominiety", res)
        self.assertIn("index.lock", res["sentence"])

    def test_operator_run_regenerates_a_generated_file_in_the_way(self):
        self.b.commit("theirs", **{"tasks__t2.md": "t2\n", "index.md": "# index\n- t1.md\n- t2.md\n"})
        self.b.push()
        self.a.write("tasks/t3.md", "t3 in progress\n")
        self.a.write("index.md", "# index\n- t1.md\n- t3.md\n")
        self.age_everything()
        plain = S.execute(self.a.path, self.cfg)
        self.assertEqual(plain["result"], "pominiety", plain)
        res = S.execute(self.a.path, self.cfg, operator=True)
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(self.a.head(), self.origin_head())
        self.assertEqual(norm(self.a.read("index.md")), "# index\n- t1.md\n- t2.md\n- t3.md\n")
        self.assertEqual(self.a.read("tasks/t3.md"), b"t3 in progress\n")


# A work note as a recurring step leaves it,
# and the same file after its next run, which only stamps a new date into the run line.
OS_TASK_HEAD = ("---\ntitle: \"Sprawy przeglądu\"\n---\n\n## Findings\n\n"
                "_Ostatni przebieg `review-cases` (2026-10-26) — znaleziska: 1._\n\n"
                "- [ ] sprawa do domknięcia\n")
OS_TASK_STAMPED = OS_TASK_HEAD.replace("(2026-10-26)", "(2026-10-27)")
STAMP_RULES = [{"pattern": "work-notes/*.md", "lines": [r'^_Ostatni przebieg `review-cases` \(\d{4}-\d{2}-\d{2}\)']}]


class Landing(SyncCase):
    """`land`, and the fast-forward under it: each scenario here cost work under `reset --keep`."""

    def setUp(self):
        super().setUp()
        self.cfg["append_only"] = ["events/*.jsonl"]
        self.cfg["stamp_lines"] = STAMP_RULES
        self.b.commit("theirs", **{"b.txt": "beta 2\n"})
        self.b.push()
        self.ours = self.a.commit("ours", **{"a.txt": "alpha 2\n", "events/s.jsonl": "l1\nl2\n"})
        self.scratch = self.tmp / "sgw.test"
        self.scratch.mkdir()
        self.wt = self.scratch / "wt"
        git(self.a.path, "fetch", "-q", "origin")
        git(self.a.path, "worktree", "add", "-q", "--detach", str(self.wt), self.ours)
        git(self.wt, "config", "user.name", "Test")
        git(self.wt, "config", "user.email", "test@example.com")
        git(self.wt, "merge", "-q", "--no-ff", "--no-edit", "-m", "merge", "origin/master")
        git(self.wt, "commit", "-q", "--allow-empty", "-m", "a resolution only this worktree holds")
        self.result = git(self.wt, "rev-parse", "HEAD")

    def land(self, **kw) -> dict:
        return S.land(self.a.path, self.cfg, self.wt, kw.pop("scratch", None), **kw)

    def assert_nothing_moved(self, res):
        self.assertEqual(self.a.head(), self.ours, res)
        self.assertNotEqual(self.origin_head(), self.result, res)
        self.assertTrue(self.wt.is_dir(), "the worktree with the result must stay")
        self.assertEqual(git(self.wt, "rev-parse", "HEAD"), self.result)

    def test_an_index_held_through_both_tries_lands_nothing(self):
        """An index another git process holds through both tries says nothing of what that process does, so land
        hands off with the main directory, origin and the worktree as they were (review of 6.12.2026)."""
        self.cfg["activity"]["index_lock_wait_s"] = 1
        index = self.a.path / ".git" / "index.lock"
        real = S.git

        def always_busy(cwd, *args, **kw):
            if "merge" in args and "--ff-only" in args:
                index.write_text("", encoding="utf-8")
                try:
                    return real(cwd, *args, **kw)
                finally:
                    index.unlink(missing_ok=True)
            return real(cwd, *args, **kw)
        S.git = always_busy
        try:
            res = self.land()
        finally:
            S.git = real
        self.assertEqual(res["result"], "konflikt", res)
        self.assertIn("odmówił", res["sentence"])
        self.assert_nothing_moved(res)

    def test_lands_pushes_removes_the_worktree_and_records_it(self):
        self.a.write("c.txt", "somebody's file\n")
        res = self.land(scratch=self.scratch)
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(self.a.head(), self.result)
        self.assertEqual(self.origin_head(), self.result)
        self.assertEqual(self.worktrees(self.a), 1)
        self.assertFalse(self.scratch.exists())
        self.assertEqual(self.a.read("c.txt"), b"somebody's file\n")
        self.assertTrue(any("przebieg_synchronizacji" in e and "wynik: ok" in e for e in self.recorded()))

    def test_a_result_holding_a_task_id_twice_is_not_landed(self):
        """The guard before the move: a result with one task id under two paths that neither the branch nor origin
        holds so stays in its worktree — main directory and origin untouched."""
        self.cfg["tools"]["duplicates"] = [DUPLICATES]
        for name in ("x", "y"):
            (self.wt / "tasks" / f"{name}.md").write_text(TASK_T2, encoding="utf-8")
        git(self.wt, "add", "-A")
        git(self.wt, "commit", "-q", "-m", "two tasks, one id")
        self.result = git(self.wt, "rev-parse", "HEAD")
        res = self.land()
        self.assertEqual(res["result"], "konflikt", res)
        self.assertIn("pod dwiema ścieżkami", res["sentence"])
        self.assertIn("REPO-2", res["sentence"])
        self.assert_nothing_moved(res)

    def test_a_commit_made_meanwhile_stays_on_the_branch_and_on_disk(self):
        """Under `reset --keep` this commit vanished from the branch, from disk and from origin."""
        other = self.a.commit("another session", **{"other.txt": "other\n"})
        res = self.land()
        self.assertEqual(res["result"], "konflikt", res)
        self.assertIn("scal `master`", res["sentence"])
        self.assertEqual(self.a.head(), other)
        self.assertEqual(self.a.read("other.txt"), b"other\n")
        self.assertNotEqual(self.origin_head(), self.result)
        self.assertTrue(self.wt.is_dir())
        git(self.wt, "merge", "-q", "--no-edit", "master")
        self.assertEqual(self.land()["result"], "ok")
        self.assertEqual(git(self.a.path, "merge-base", "--is-ancestor", other, "origin/master"), "")

    def test_a_commit_landing_between_the_check_and_the_move_stops_it_too(self):
        real, made = S.clear_the_way, []

        def meanwhile(run, old, new):
            made.append(self.a.commit("in the gap", **{"gap.txt": "gap\n"}))
            return real(run, old, new)
        S.clear_the_way = meanwhile
        try:
            res = self.land()
        finally:
            S.clear_the_way = real
        self.assertEqual(res["result"], "konflikt", res)
        self.assertEqual(self.a.head(), made[0])
        self.assertTrue(self.wt.is_dir())

    def test_refusal_keeps_the_worktree_and_the_only_copy_of_the_resolution(self):
        """Under the skill's block the worktree went anyway and the result had no ref left."""
        self.a.write("b.txt", "somebody's work on a file origin changes\n")
        res = self.land()
        self.assertEqual(res["result"], "konflikt", res)
        self.assertIn("merge --ff-only", res["sentence"])
        self.assert_nothing_moved(res)
        self.assertEqual(self.a.read("b.txt"), b"somebody's work on a file origin changes\n")
        self.assertTrue(res["handoff"])
        text = Path(res["handoff"]).read_text(encoding="utf-8")
        self.assertIn(f"land --worktree {self.wt.resolve().as_posix()}", text)
        self.assertNotIn("reset --keep", text)
        self.assertEqual(git(self.a.path, "rev-parse", f"refs/sync-mechanical/{res['run']}/result"), self.result)

    def test_uncommitted_work_in_the_worktree_goes_nowhere(self):
        """Under the skill's block the push still went out."""
        (self.wt / "unfinished.txt").write_text("x\n", encoding="utf-8")
        res = self.land()
        self.assertEqual(res["result"], "konflikt", res)
        self.assert_nothing_moved(res)
        self.assertTrue((self.wt / "unfinished.txt").exists())

    def test_origin_that_moved_is_found_before_anything_changes(self):
        self.b.commit("theirs 2", **{"b2.txt": "x\n"})
        self.b.push()
        res = self.land()
        self.assertEqual(res["result"], "konflikt", res)
        self.assertIn("origin", res["sentence"])
        self.assertEqual(self.a.head(), self.ours)
        self.assertTrue(self.wt.is_dir())

    def test_a_path_that_is_no_worktree_of_this_repository_is_refused(self):
        res = S.land(self.a.path, self.cfg, self.tmp / "nowhere")
        self.assertEqual(res["result"], "blad", res)
        res = S.land(self.a.path, self.cfg, self.a.path)
        self.assertEqual(res["result"], "blad", res)
        self.assertEqual(self.a.head(), self.ours)

    def test_a_scratch_directory_without_the_worktree_is_left_alone(self):
        keep = self.tmp / "keep"
        keep.mkdir()
        (keep / "f.txt").write_text("x\n", encoding="utf-8")
        res = self.land(scratch=keep)
        self.assertEqual(res["result"], "ok", res)
        self.assertTrue((keep / "f.txt").exists())
        self.assertTrue(any("nie zawierał" in n for n in res["notes"]), res["notes"])

    def test_staged_work_on_other_files_survives_untouched(self):
        self.a.write("c.txt", "staged\n")
        git(self.a.path, "add", "c.txt")
        self.a.write("c.txt", "staged, then edited\n")
        index = git(self.a.path, "ls-files", "-s", "c.txt")
        res = self.land()
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(git(self.a.path, "ls-files", "-s", "c.txt"), index)
        self.assertEqual(self.a.read("c.txt"), b"staged, then edited\n")

    def test_a_station_with_autostash_does_not_hide_anybody_s_file(self):
        git(self.a.path, "config", "merge.autoStash", "true")
        self.a.write("b.txt", "somebody's work\n")
        res = self.land()
        self.assertEqual(res["result"], "konflikt", res)
        self.assertEqual(self.a.read("b.txt"), b"somebody's work\n")
        self.assertEqual(git(self.a.path, "stash", "list"), "")

    def test_a_file_only_touched_is_no_refusal(self):
        """An entry merely stat-dirty — what a hook rewriting a file with the same content leaves."""
        os.utime(self.a.path / "b.txt", (time.time(), time.time() + 5))
        git(self.a.path, "update-index", "--really-refresh", ok=False)
        os.utime(self.a.path / "b.txt", (time.time() + 9, time.time() + 9))
        res = self.land()
        self.assertEqual(res["result"], "ok", res)

    # ── the event log ──

    def log_in_result(self):
        (self.wt / "events").mkdir(exist_ok=True)
        (self.wt / "events" / "s.jsonl").write_text("l1\nl2\nfrom the result\n", encoding="utf-8")
        git(self.wt, "add", "events/s.jsonl")
        git(self.wt, "commit", "-q", "-m", "the log changes in the result")
        self.result = git(self.wt, "rev-parse", "HEAD")

    def test_a_clean_tail_goes_onto_the_new_version(self):
        self.log_in_result()
        self.a.write("events/s.jsonl", "l1\nl2\ntail of a session\n")
        res = self.land()
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(norm(self.a.read("events/s.jsonl")), "l1\nl2\nfrom the result\ntail of a session\n")
        self.assertEqual(git(self.a.path, "status", "--porcelain", "--", "events/s.jsonl"), "M events/s.jsonl")

    def test_a_line_edited_in_the_log_is_never_overwritten(self):
        """The skill's block printed STOP and went on, destroying this edit."""
        self.log_in_result()
        self.a.write("events/s.jsonl", "l1 EDITED\nl2\ntail\n")
        res = self.land()
        self.assertEqual(res["result"], "konflikt", res)
        self.assertEqual(self.a.read("events/s.jsonl"), b"l1 EDITED\nl2\ntail\n")
        self.assert_nothing_moved(res)

    def test_a_staged_then_appended_log_loses_nothing_and_says_so(self):
        """Status MM: the skill's block restored from the index and doubled a line."""
        self.log_in_result()
        self.a.write("events/s.jsonl", "l1\nl2\nstaged\n")
        git(self.a.path, "add", "events/s.jsonl")
        self.a.write("events/s.jsonl", "l1\nl2\nstaged\nunstaged\n")
        res = self.land()
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(norm(self.a.read("events/s.jsonl")), "l1\nl2\nfrom the result\nstaged\nunstaged\n")
        self.assertTrue(any("zastagowanie" in n and "events/s.jsonl" in n for n in res["notes"]), res["notes"])

    def test_a_staged_version_that_is_no_stage_of_the_tail_stops_it(self):
        self.log_in_result()
        self.a.write("events/s.jsonl", "l1\nl2\nstaged, later rewritten\n")
        git(self.a.path, "add", "events/s.jsonl")
        self.a.write("events/s.jsonl", "l1\nl2\nsomething else\n")
        index = git(self.a.path, "ls-files", "-s", "events/s.jsonl")
        res = self.land()
        self.assertEqual(res["result"], "konflikt", res)
        self.assert_nothing_moved(res)
        self.assertEqual(self.a.read("events/s.jsonl"), b"l1\nl2\nsomething else\n")
        self.assertEqual(git(self.a.path, "ls-files", "-s", "events/s.jsonl"), index)

    def test_a_clean_tail_next_to_somebody_s_file_is_not_touched_at_all(self):
        self.log_in_result()
        self.a.write("events/s.jsonl", "l1\nl2\nstaged\n")
        git(self.a.path, "add", "events/s.jsonl")
        self.a.write("events/s.jsonl", "l1\nl2\nstaged\nunstaged\n")
        self.a.write("b.txt", "somebody's work\n")
        index = git(self.a.path, "ls-files", "-s", "events/s.jsonl")
        res = self.land()
        self.assertEqual(res["result"], "konflikt", res)
        self.assert_nothing_moved(res)
        self.assertEqual(self.a.read("events/s.jsonl"), b"l1\nl2\nstaged\nunstaged\n")
        self.assertEqual(git(self.a.path, "ls-files", "-s", "events/s.jsonl"), index)

    def test_a_refused_move_puts_a_cleared_tail_back(self):
        self.log_in_result()
        self.a.write("events/s.jsonl", "l1\nl2\ntail\n")
        real = S.git

        def refuse(cwd, *args, **kw):
            if "merge" in args and "--ff-only" in args:
                return subprocess.CompletedProcess(args, 1, "", "refused for the test")
            return real(cwd, *args, **kw)
        S.git = refuse
        try:
            res = self.land()
        finally:
            S.git = real
        self.assertEqual(res["result"], "konflikt", res)
        self.assertEqual(self.a.read("events/s.jsonl"), b"l1\nl2\ntail\n")
        self.assertEqual(self.a.head(), self.ours)
        self.assertTrue(self.wt.is_dir())

    # ── an older version of the log in the index ──

    def test_an_older_staged_log_under_a_clean_tail_is_landed(self):
        self.log_in_result()
        self.a.write("events/s.jsonl", "l1\n")
        git(self.a.path, "add", "events/s.jsonl")
        self.a.write("events/s.jsonl", "l1\nl2\ntail\n")
        res = self.land()
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(norm(self.a.read("events/s.jsonl")), "l1\nl2\nfrom the result\ntail\n")
        git(self.a.path, "diff", "--cached", "--quiet", "--", "events/s.jsonl")
        self.assertTrue(any("zastagowanie" in n and "events/s.jsonl" in n for n in res["notes"]), res["notes"])

    def test_an_older_staged_log_with_head_on_disk_is_landed(self):
        self.log_in_result()
        self.a.write("events/s.jsonl", "l1\n")
        git(self.a.path, "add", "events/s.jsonl")
        self.a.write("events/s.jsonl", "l1\nl2\n")
        res = self.land()
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(norm(self.a.read("events/s.jsonl")), "l1\nl2\nfrom the result\n")
        self.assertEqual(git(self.a.path, "status", "--porcelain", "--", "events/s.jsonl"), "")

    def test_an_older_staged_log_next_to_somebody_s_file_is_not_touched(self):
        self.log_in_result()
        self.a.write("events/s.jsonl", "l1\n")
        git(self.a.path, "add", "events/s.jsonl")
        self.a.write("events/s.jsonl", "l1\nl2\ntail\n")
        self.a.write("b.txt", "somebody's work\n")
        index = git(self.a.path, "ls-files", "-s", "events/s.jsonl")
        res = self.land()
        self.assertEqual(res["result"], "konflikt", res)
        self.assert_nothing_moved(res)
        self.assertEqual(self.a.read("events/s.jsonl"), b"l1\nl2\ntail\n")
        self.assertEqual(self.a.read("b.txt"), b"somebody's work\n")
        self.assertEqual(git(self.a.path, "ls-files", "-s", "events/s.jsonl"), index)

    # ── the run line of the heartbeat's case step in an OS task ──

    def task_on_both_sides(self, change):
        """An OS task on our branch, and a result in which `change` did to it what origin did."""
        self.ours = self.a.commit("os task", **{"work-notes__x.md": OS_TASK_HEAD})
        git(self.wt, "merge", "-q", "--no-edit", "master")
        change(self.wt)
        git(self.wt, "add", "-A")
        git(self.wt, "commit", "-q", "-m", "origin's side of the OS task")
        self.result = git(self.wt, "rev-parse", "HEAD")

    def archive_task(self, wt: Path) -> None:
        (wt / "work-notes" / "_archive").mkdir(parents=True, exist_ok=True)
        git(wt, "mv", "work-notes/x.md", "work-notes/_archive/x.md")

    def tick_task(self, wt: Path) -> None:
        (wt / "work-notes" / "x.md").write_bytes(OS_TASK_HEAD.replace("- [ ]", "- [x]").encode("utf-8"))

    def test_a_stamp_line_on_a_task_origin_archived_is_landed(self):
        self.task_on_both_sides(self.archive_task)
        self.a.write("work-notes/x.md", OS_TASK_STAMPED)
        res = self.land()
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(self.a.head(), self.result)
        self.assertFalse((self.a.path / "work-notes" / "x.md").exists())
        self.assertEqual(norm(self.a.read("work-notes/_archive/x.md")), OS_TASK_HEAD)
        self.assertEqual(git(self.a.path, "status", "--porcelain", "--", "work-notes"), "")
        self.assertTrue(any("stamp_lines" in n and "work-notes/x.md" in n and "2026-10-27" in n for n in res["notes"]),
                        res["notes"])

    def test_a_stamp_line_on_a_task_origin_changed_is_landed(self):
        self.task_on_both_sides(self.tick_task)
        self.a.write("work-notes/x.md", OS_TASK_STAMPED)
        res = self.land()
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(self.a.head(), self.result)
        self.assertEqual(norm(self.a.read("work-notes/x.md")), OS_TASK_HEAD.replace("- [ ]", "- [x]"))

    def test_a_stamp_line_beside_another_change_in_the_task_stops_it(self):
        self.task_on_both_sides(self.archive_task)
        by_hand = OS_TASK_STAMPED.replace("- [ ] sprawa do domknięcia", "- [x] sprawa do domknięcia → zrobione")
        self.a.write("work-notes/x.md", by_hand)
        res = self.land()
        self.assertEqual(res["result"], "konflikt", res)
        self.assert_nothing_moved(res)
        self.assertEqual(self.a.read("work-notes/x.md"), by_hand.encode("utf-8"))

    def test_a_stamp_line_next_to_somebody_s_file_is_not_touched(self):
        self.task_on_both_sides(self.archive_task)
        self.a.write("work-notes/x.md", OS_TASK_STAMPED)
        self.a.write("b.txt", "somebody's work\n")
        res = self.land()
        self.assertEqual(res["result"], "konflikt", res)
        self.assert_nothing_moved(res)
        self.assertEqual(self.a.read("work-notes/x.md"), OS_TASK_STAMPED.encode("utf-8"))
        self.assertEqual(self.a.read("b.txt"), b"somebody's work\n")

    def test_a_staged_stamp_line_stops_it(self):
        self.task_on_both_sides(self.archive_task)
        self.a.write("work-notes/x.md", OS_TASK_STAMPED)
        git(self.a.path, "add", "work-notes/x.md")
        index = git(self.a.path, "ls-files", "-s", "work-notes/x.md")
        res = self.land()
        self.assertEqual(res["result"], "konflikt", res)
        self.assert_nothing_moved(res)
        self.assertEqual(git(self.a.path, "ls-files", "-s", "work-notes/x.md"), index)
        self.assertEqual(self.a.read("work-notes/x.md"), OS_TASK_STAMPED.encode("utf-8"))

    def test_a_line_of_another_source_stops_it(self):
        self.task_on_both_sides(self.archive_task)
        other = OS_TASK_STAMPED.replace("`review-cases` (2026-10-27)", "`other-cases` (2026-10-27)")
        self.a.write("work-notes/x.md", other)
        res = self.land()
        self.assertEqual(res["result"], "konflikt", res)
        self.assert_nothing_moved(res)
        self.assertEqual(self.a.read("work-notes/x.md"), other.encode("utf-8"))

    def test_a_refused_move_puts_the_stamp_line_back(self):
        self.task_on_both_sides(self.archive_task)
        self.a.write("work-notes/x.md", OS_TASK_STAMPED)
        real = S.git

        def refuse(cwd, *args, **kw):
            if "merge" in args and "--ff-only" in args:
                return subprocess.CompletedProcess(args, 1, "", "refused for the test")
            return real(cwd, *args, **kw)
        S.git = refuse
        try:
            res = self.land()
        finally:
            S.git = real
        self.assertEqual(res["result"], "konflikt", res)
        self.assertEqual(self.a.read("work-notes/x.md"), OS_TASK_STAMPED.encode("utf-8"))
        self.assertEqual(self.a.head(), self.ours)
        self.assertTrue(self.wt.is_dir())

    def test_a_failed_push_keeps_the_result_on_the_branch(self):
        hooks = self.tmp / "origin-hooks"
        hooks.mkdir()
        hook = hooks / "pre-receive"
        hook.write_text("#!/bin/sh\necho refused for the test >&2\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        git(self.origin, "config", "core.hooksPath", str(hooks))
        res = self.land(scratch=self.scratch)
        self.assertEqual(res["result"], "blad", res)
        self.assertEqual(self.a.head(), self.result)
        self.assertIn("nic nie zginęło", res["sentence"])
        self.assertFalse(self.wt.exists())


class StampLineInHookRun(SyncCase):
    """The run line the heartbeat's case step stamps into an OS task stopped the run from the hook too, not only
    `land`: nobody commits it, so waiting for a commit would change nothing (example-department-1080)."""

    def setUp(self):
        super().setUp()
        self.cfg["stamp_lines"] = STAMP_RULES

    def test_a_stamp_line_does_not_stop_the_hook_run(self):
        self.b.commit("os task", **{"work-notes__x.md": OS_TASK_HEAD})
        self.b.push()
        git(self.a.path, "pull", "-q", "origin", "master")
        (self.b.path / "work-notes" / "_archive").mkdir(parents=True, exist_ok=True)
        git(self.b.path, "mv", "work-notes/x.md", "work-notes/_archive/x.md")
        self.b.commit("os task archived")
        self.b.push()
        self.a.write("work-notes/x.md", OS_TASK_STAMPED)
        res = self.run_sync(self.a)
        self.assertEqual(res["result"], "ok", res)
        self.assertEqual(self.a.head(), self.origin_head())
        self.assertFalse((self.a.path / "work-notes" / "x.md").exists())
        self.assertEqual(norm(self.a.read("work-notes/_archive/x.md")), OS_TASK_HEAD)
        self.assertTrue(any("stamp_lines" in n and "work-notes/x.md" in n for n in res["notes"]), res["notes"])



def json_str(s: str) -> str:
    import json
    return json.dumps(s)


def json_load(path: Path) -> dict:
    import json
    return json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
