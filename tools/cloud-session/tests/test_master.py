"""Tests of tools/cloud-session/master.py against throwaway repositories.

Each case builds a bare origin, the session's clone and a second clone that pushes to the
main branch (`master` unless a case names another), then runs the script as the hook would: a
process with the hook input on stdin. The environment names that branch through
DEPLOYMENT_MAIN_BRANCH, so the script never takes it from the repository's own
`tools/deployment/deployment.yaml`.

    tools/py -m unittest discover -s tools/cloud-session/tests
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "master.py"
NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}
GIT_REPO_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                 "GIT_COMMON_DIR", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_PREFIX")
BRANCH_VARS = ("CLOUD_SESSION_BRANCH", "DEPLOYMENT_MAIN_BRANCH")


class Repos:
    """A bare origin with its main branch, the session's clone on its own branch, and another clone."""

    def __init__(self, base: Path, branch: str = "master"):
        self.base = base
        self.branch = branch
        self.gitconfig = base / "gitconfig"
        self.gitconfig.write_text("[user]\n\tname = Test\n\temail = test@example.test\n"
                                  f"[init]\n\tdefaultBranch = {branch}\n", encoding="utf-8")
        self.origin = base / "origin.git"
        self.session = base / "session"
        self.other = base / "other"
        self.git(base, "init", "--bare", "-b", branch, str(self.origin))
        self.git(base, "clone", "-q", str(self.origin), str(self.other))
        self.write(self.other, "a.txt", "a\n")
        self.write(self.other, "shared.txt", "line 1\n")
        self.commit(self.other, "first")
        self.git(self.other, "push", "-q", "origin", f"HEAD:{branch}")
        self.git(base, "clone", "-q", str(self.origin), str(self.session))
        self.git(self.session, "checkout", "-q", "-b", "claude/session")

    def env(self) -> dict:
        env = {k: v for k, v in os.environ.items() if k not in GIT_REPO_VARS and k not in BRANCH_VARS}
        env.update(GIT_CONFIG_GLOBAL=str(self.gitconfig), GIT_CONFIG_NOSYSTEM="1",
                   LC_ALL="C", GIT_TERMINAL_PROMPT="0", DEPLOYMENT_MAIN_BRANCH=self.branch)
        return env

    def git(self, cwd: Path, *args: str) -> str:
        r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
                           env=self.env(), **NO_WINDOW)
        if r.returncode != 0:
            raise AssertionError(f"git {' '.join(args)}: {r.stderr}")
        return r.stdout.strip()

    @staticmethod
    def write(repo: Path, name: str, text: str) -> None:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(self, repo: Path, message: str) -> str:
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", message)
        return self.head(repo)

    def head(self, repo: Path) -> str:
        return self.git(repo, "rev-parse", "HEAD")

    def push_to_master(self, name: str = "b.txt", text: str = "b\n") -> str:
        """The other clone pushes one commit to the main branch."""
        self.git(self.other, "pull", "-q", "--ff-only", "origin", self.branch)
        self.write(self.other, name, text)
        sha = self.commit(self.other, f"other: {name}")
        self.git(self.other, "push", "-q", "origin", f"HEAD:{self.branch}")
        return sha

    def run(self, command: str, hook_input: dict | None = None, cloud: bool = True,
            extra_env: dict | None = None) -> subprocess.CompletedProcess:
        env = self.env()
        env.pop("CLAUDE_CODE_REMOTE", None)
        if cloud:
            env["CLAUDE_CODE_REMOTE"] = "true"
        env.update(CLOUD_SESSION_FETCH_PAUSE="0", CLOUD_SESSION_FETCH_ATTEMPTS="2")
        env.update(extra_env or {})
        return subprocess.run([sys.executable, str(SCRIPT), command, "--root", str(self.session)],
                              input=json.dumps(hook_input or {}), capture_output=True, text=True,
                              encoding="utf-8", env=env, timeout=120, **NO_WINDOW)


class Base(unittest.TestCase):
    BRANCH = "master"   # the origin's main branch in the case

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="cloud-session-"))
        self.r = Repos(self.tmp, self.BRANCH)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def start(self, **kw) -> str:
        p = self.r.run("start", {"source": "resume", "session_id": "s-1"}, **kw)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def status(self) -> str:
        return self.r.git(self.r.session, "status", "--porcelain")

    def git_path(self, name: str) -> Path:
        return Path(self.r.git(self.r.session, "rev-parse", "--path-format=absolute", "--git-dir")) / name


class StartTest(Base):
    def test_station_does_nothing(self):
        self.r.push_to_master()
        before = self.r.head(self.r.session)
        p = self.r.run("start", {"source": "startup"}, cloud=False)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual(self.r.head(self.r.session), before)
        self.assertEqual(self.r.git(self.r.session, "rev-parse", "refs/remotes/origin/master"),
                         before, "on a station nothing is fetched either")

    def test_clean_tree_fast_forwards(self):
        upstream = self.r.push_to_master()
        out = self.start()
        self.assertIn("scaliłem origin/master", out)
        self.assertIn("1 commit ", out)
        self.assertIn("przesunięcie wskaźnika", out)
        self.assertEqual(self.r.head(self.r.session), upstream)
        self.assertEqual(self.r.git(self.r.session, "rev-parse", "--abbrev-ref", "HEAD"), "claude/session")

    def test_own_commits_get_a_merge_commit(self):
        self.r.write(self.r.session, "own.txt", "own\n")
        own = self.r.commit(self.r.session, "session: own")
        upstream = self.r.push_to_master()
        self.r.push_to_master("c.txt", "c\n")
        out = self.start()
        self.assertIn("2 commity", out)
        self.assertIn("commit scalenia", out)
        parents = self.r.git(self.r.session, "rev-list", "--parents", "-n", "1", "HEAD").split()[1:]
        self.assertEqual(parents[0], own)
        self.assertEqual(len(parents), 2)
        self.assertEqual(self.r.git(self.r.session, "merge-base", "--is-ancestor", upstream, "HEAD"), "")
        body = self.r.git(self.r.session, "log", "-1", "--format=%B")
        self.assertIn("tools/cloud-session/master.py start", body)

    def test_nothing_new(self):
        out = self.start()
        self.assertIn("ma już wszystko z origin/master", out)
        self.assertRegex(out, r"\[\d\d:\d\d UTC\]$", "the line carries its time, so a repeat is not dropped")

    def test_changed_tracked_file_blocks_the_merge(self):
        before = self.r.head(self.r.session)
        self.r.push_to_master()
        self.r.write(self.r.session, "a.txt", "changed\n")
        out = self.start()
        self.assertIn("nie scalam", out)
        self.assertIn("`a.txt`", out)
        self.assertEqual(self.r.head(self.r.session), before)
        self.assertEqual(self.status(), "M a.txt")

    def test_staged_change_blocks_the_merge(self):
        before = self.r.head(self.r.session)
        self.r.push_to_master()
        self.r.write(self.r.session, "new.txt", "staged\n")
        self.r.git(self.r.session, "add", "new.txt")
        out = self.start()
        self.assertIn("`new.txt`", out)
        self.assertEqual(self.r.head(self.r.session), before)

    def test_own_session_files_do_not_block(self):
        # the register entry of this session, committed once and rewritten by the hooks at resume
        self.r.write(self.r.session, "sessions/2026/10/s-1.md", "entry v1\n")
        self.r.write(self.r.session, "events/2026/10/s-1.jsonl", "{}\n")
        self.r.commit(self.r.session, "session: entry")
        upstream = self.r.push_to_master()
        self.r.write(self.r.session, "sessions/2026/10/s-1.md", "entry v2\n")
        self.r.write(self.r.session, "events/2026/10/s-1.jsonl", "{}\n{}\n")
        out = self.start()
        self.assertIn("scaliłem", out)
        self.assertIn("commit scalenia", out)
        self.assertEqual(self.r.git(self.r.session, "merge-base", "--is-ancestor", upstream, "HEAD"), "")
        self.assertEqual((self.r.session / "sessions/2026/10/s-1.md").read_text(encoding="utf-8"), "entry v2\n")

    def test_own_session_file_staged_is_unstaged_and_merged(self):
        # a commit with paths left the register entry in the index, then the hooks changed it on disk
        self.r.write(self.r.session, "sessions/2026/10/s-1.md", "entry v1\n")
        self.r.commit(self.r.session, "session: entry")
        upstream = self.r.push_to_master()
        self.r.write(self.r.session, "sessions/2026/10/s-1.md", "entry v2\n")
        self.r.git(self.r.session, "add", "sessions/2026/10/s-1.md")
        self.r.write(self.r.session, "sessions/2026/10/s-1.md", "entry v3\n")
        self.assertEqual(self.status(), "MM sessions/2026/10/s-1.md")
        out = self.start()
        self.assertIn("commit scalenia", out)
        self.assertIn("z indeksu zdjęty plik tej sesji (`sessions/2026/10/s-1.md`)", out)
        self.assertEqual(self.r.git(self.r.session, "merge-base", "--is-ancestor", upstream, "HEAD"), "")
        self.assertEqual((self.r.session / "sessions/2026/10/s-1.md").read_text(encoding="utf-8"), "entry v3\n")
        self.assertEqual(self.status(), "M sessions/2026/10/s-1.md")

    def test_another_sessions_file_still_blocks(self):
        self.r.write(self.r.session, "sessions/2026/10/other.md", "entry v1\n")
        own = self.r.commit(self.r.session, "session: other entry")
        self.r.push_to_master()
        self.r.write(self.r.session, "sessions/2026/10/other.md", "entry v2\n")
        out = self.start()
        self.assertIn("nie scalam", out)
        self.assertIn("`sessions/2026/10/other.md`", out)
        self.assertEqual(self.r.head(self.r.session), own)

    def test_untracked_file_does_not_block(self):
        upstream = self.r.push_to_master()
        self.r.write(self.r.session, "sessions/2026/10/leftover.md", "skeleton\n")
        out = self.start()
        self.assertIn("scaliłem", out)
        self.assertEqual(self.r.head(self.r.session), upstream)
        self.assertTrue((self.r.session / "sessions/2026/10/leftover.md").is_file())

    def test_untracked_file_in_the_way_is_named_and_kept(self):
        before = self.r.head(self.r.session)
        self.r.push_to_master("b.txt", "from master\n")
        self.r.write(self.r.session, "b.txt", "local untracked\n")
        out = self.start()
        self.assertIn("git odmówił scalenia", out)
        self.assertIn("b.txt", out)
        self.assertEqual(self.r.head(self.r.session), before)
        self.assertEqual((self.r.session / "b.txt").read_text(encoding="utf-8"), "local untracked\n")

    def test_conflict_is_aborted_and_named(self):
        self.r.write(self.r.session, "shared.txt", "session side\n")
        own = self.r.commit(self.r.session, "session: shared")
        self.r.push_to_master("shared.txt", "master side\n")
        out = self.start()
        self.assertIn("koliduje w 1 pliku", out)
        self.assertIn("`shared.txt`", out)
        self.assertIn("przerwałem", out)
        self.assertEqual(self.r.head(self.r.session), own)
        self.assertFalse(self.git_path("MERGE_HEAD").exists())
        self.assertEqual(self.status(), "")

    def test_no_network_says_stale_and_records(self):
        self.r.push_to_master()
        before = self.r.head(self.r.session)
        self.r.git(self.r.session, "remote", "set-url", "origin", str(self.tmp / "missing.git"))
        recorded = self.tmp / "recorded.json"
        self.r.write(self.r.session, "tools/events/append.py", textwrap.dedent(f"""\
            import sys
            from pathlib import Path
            Path({str(recorded)!r}).write_text(" ".join(sys.argv[1:]) + "\\n" + sys.stdin.read(), encoding="utf-8")
            """))
        out = self.start()
        self.assertIn("nie pobrałem origin/master", out)
        self.assertIn("2 próby", out)
        self.assertIn("może być nieaktualna", out)
        self.assertIn("Ślad zapisany w dzienniku zdarzeń", out)
        self.assertEqual(self.r.head(self.r.session), before)
        args, payload = recorded.read_text(encoding="utf-8").split("\n", 1)
        self.assertIn("--stream s-1", args)
        entry = json.loads(payload)
        self.assertEqual((entry["typ"], entry["wynik"], entry["system"]),
                         ("przebieg_synchronizacji", "blad", "git/origin"))
        self.assertLessEqual(len(entry["co"]), 300)

    def test_no_network_without_ledger_says_so(self):
        self.r.git(self.r.session, "remote", "set-url", "origin", str(self.tmp / "missing.git"))
        out = self.start()
        self.assertIn("może być nieaktualna", out)
        self.assertIn("Śladu w dzienniku zdarzeń nie zapisałem", out)

    def test_compact_is_silent(self):
        self.r.push_to_master()
        before = self.r.head(self.r.session)
        p = self.r.run("start", {"source": "compact"})
        self.assertEqual(p.stdout, "")
        self.assertEqual(self.r.head(self.r.session), before)

    def test_detached_head_is_left_alone(self):
        self.r.push_to_master()
        self.r.git(self.r.session, "checkout", "-q", "--detach")
        before = self.r.head(self.r.session)
        out = self.start()
        self.assertIn("HEAD jest odłączony", out)
        self.assertEqual(self.r.head(self.r.session), before)

    def test_operation_in_progress_is_left_alone(self):
        self.r.write(self.r.session, "shared.txt", "session side\n")
        self.r.commit(self.r.session, "session: shared")
        self.r.push_to_master("shared.txt", "master side\n")
        self.r.git(self.r.session, "fetch", "-q", "origin")
        subprocess.run(["git", "merge", "origin/master"], cwd=str(self.r.session), capture_output=True,
                       env=self.r.env(), **NO_WINDOW)
        self.assertTrue(self.git_path("MERGE_HEAD").exists())
        out = self.start()
        self.assertIn("trwa operacja gita (MERGE_HEAD)", out)
        self.assertTrue(self.git_path("MERGE_HEAD").exists(), "the agent's merge is not touched")


class MainBranchTest(Base):
    """The main branch has one home for every tool: with no `branch` key beside the script and no
    CLOUD_SESSION_BRANCH, the session keeps to the branch DEPLOYMENT_MAIN_BRANCH names — a name
    that is neither the reader's default nor this repository's own value."""
    BRANCH = "trunk"

    def test_without_branch_key_and_tool_variable_the_main_branch_is_the_deployment_one(self):
        sys.path.insert(0, str(SCRIPT.parent))
        import master  # noqa: PLC0415 — the module under test, for its settings alone
        with mock.patch.dict(os.environ, {"DEPLOYMENT_MAIN_BRANCH": "trunk", "CLOUD_SESSION_BRANCH": "inna"}):
            self.assertEqual(master.load_settings().branch, "inna",
                             "the tool's own variable still wins for the cloud session")
        import deployment  # noqa: PLC0415 — on the path once master's settings were read
        self.assertNotIn("branch", deployment.read(SCRIPT.parent / "deployment.yaml"))
        self.assertNotIn("CLOUD_SESSION_BRANCH", self.r.env())
        self.assertEqual(self.r.env()["DEPLOYMENT_MAIN_BRANCH"], "trunk")
        upstream = self.r.push_to_master()
        out = self.start()
        self.assertIn("scaliłem origin/trunk", out)
        self.assertEqual(self.r.head(self.r.session), upstream)
        self.r.write(self.r.session, "own.txt", "own\n")
        self.r.commit(self.r.session, "session: own")
        p = self.r.run("stop", {"session_id": "s-1"})
        reason = json.loads(p.stdout)["reason"]
        self.assertIn("1 commit spoza origin/trunk", reason)
        self.assertIn("`git branch -f trunk HEAD`", reason, "the reminder names the configured main branch")
        self.assertIn("`git push origin trunk`", reason)


class StopTest(Base):
    def stop(self, active: bool = False, cloud: bool = True) -> subprocess.CompletedProcess:
        p = self.r.run("stop", {"stop_hook_active": active, "session_id": "s-1"}, cloud=cloud)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p

    def test_station_does_nothing(self):
        self.r.write(self.r.session, "own.txt", "own\n")
        self.r.commit(self.r.session, "session: own")
        self.assertEqual(self.stop(cloud=False).stdout, "")

    def test_nothing_ahead_is_silent(self):
        self.assertEqual(self.stop().stdout, "")

    def test_commits_ahead_block_once_per_state(self):
        self.r.write(self.r.session, "own.txt", "own\n")
        self.r.commit(self.r.session, "session: own")
        first = json.loads(self.stop().stdout)
        self.assertEqual(first["decision"], "block")
        self.assertIn("1 commit spoza origin/master", first["reason"])
        self.assertIn("sesja-w-chmurze-scala-z-master-na-koniec", first["reason"])
        self.assertEqual(self.stop().stdout, "", "the same state of the branch is not reminded twice")
        self.r.write(self.r.session, "own2.txt", "own\n")
        self.r.commit(self.r.session, "session: own 2")
        again = json.loads(self.stop().stdout)
        self.assertIn("2 commity", again["reason"])

    def test_reminder_gives_the_main_branch_push_the_repository_allows(self):
        """The one form of the push the repository's permissions let through without the
        classifier is `git push origin <main branch>`, after the local main branch is set
        to the result with `git branch -f` — never `HEAD:<main branch>`."""
        self.r.write(self.r.session, "own.txt", "own\n")
        self.r.commit(self.r.session, "session: own")
        reason = json.loads(self.stop().stdout)["reason"]
        steps = ["`git fetch origin master`", "`git merge origin/master`",
                 "`git push -u origin claude/session`", "`git branch -f master HEAD`",
                 "`git push origin master`"]
        for step in steps:
            self.assertIn(step, reason)
        self.assertEqual([reason.index(step) for step in steps],
                         sorted(reason.index(step) for step in steps), "the steps come in this order")
        self.assertNotIn("HEAD:", reason, "a push of HEAD:<branch> is not what the permissions match")

    def test_active_stop_hook_passes(self):
        self.r.write(self.r.session, "own.txt", "own\n")
        self.r.commit(self.r.session, "session: own")
        self.assertEqual(self.stop(active=True).stdout, "")

    def test_merged_and_pushed_is_silent(self):
        """The reminder's own steps — the local main branch set to the result, then pushed — silence it."""
        self.r.write(self.r.session, "own.txt", "own\n")
        self.r.commit(self.r.session, "session: own")
        self.r.git(self.r.session, "branch", "-f", "master", "HEAD")
        self.r.git(self.r.session, "push", "-q", "origin", "master")
        self.assertEqual(self.stop().stdout, "")

    def test_merge_commit_alone_is_not_reminded(self):
        self.r.push_to_master()
        self.r.git(self.r.session, "fetch", "-q", "origin")
        self.r.git(self.r.session, "merge", "-q", "--no-ff", "--no-edit", "origin/master")
        self.assertEqual(self.stop().stdout, "")


if __name__ == "__main__":
    unittest.main()
