"""Tests of the session start hook: a fetch from origin that names what the session has not
seen and leaves the branch where it is — on throwaway repositories, never the real origin.

    tools/py -m unittest discover -s tools/sync-mechanical/tests
"""
from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from test_sync import HERE, SyncCase, git
import sync as S

sys.path.insert(0, str(HERE.parent))
import start  # noqa: E402


class SessionStart(SyncCase):
    def setUp(self):
        super().setUp()
        for key in ("CLAUDE_CODE_REMOTE", S.OFF_ENV):
            os.environ.pop(key, None)
        # The fetch itself is under test here; a fetch a moment ago is left alone only in the tests
        # of that skip, which set the threshold themselves.
        self.cfg["session_start"] = {"default_upstream": "origin/master", "fetch_timeout_s": 30, "fetch_fresh_s": 0,
                                     "list_max": 10, "subject_max": 100}

    def start(self, path: Path | None = None, source: str | None = "startup") -> str:
        return start.session_start(path or self.a.path, self.cfg, source=source)

    def start_counting_fetches(self, path: Path | None = None) -> tuple[str, int]:
        """The hook's text and how many times it called `git fetch`."""
        fetches = []
        real = start.git

        def spy(root, *args, **kwargs):
            if "fetch" in args:
                fetches.append(args)
            return real(root, *args, **kwargs)

        with mock.patch.object(start, "git", spy):
            text = self.start(path)
        return text, len(fetches)

    def fetch_head(self, path: Path | None = None) -> Path:
        return Path(git(path or self.a.path, "rev-parse", "--path-format=absolute", "--git-path", "FETCH_HEAD"))

    @staticmethod
    def age(path: Path, seconds: float) -> None:
        t = time.time() - seconds
        os.utime(path, (t, t))

    def tracking(self, path: Path | None = None) -> str:
        return git(path or self.a.path, "rev-parse", "refs/remotes/origin/master")

    def push_from_b(self, *subjects: str) -> None:
        for n, subject in enumerate(subjects):
            self.b.commit(subject, **{"b.txt": f"beta {subject} {n}\n"})
        self.b.push()

    def test_new_commits_are_named_and_the_branch_is_left_alone(self):
        self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        self.a.write("draft.md", "work in progress\n")
        self.a.write("b.txt", "beta, changed here\n")
        git(self.a.path, "add", "draft.md")
        before = self.a.snapshot()
        self.push_from_b("theirs one", "theirs two")
        text = self.start()
        lines = text.splitlines()
        self.assertIn("2 nowe commity na origin/master", lines[0])
        self.assertTrue(lines[1].endswith("theirs two") and lines[2].endswith("theirs one"), text)
        self.assertIn("Gałąź master nie ma 2 commitów z origin/master", lines[3])
        self.assertRegex(lines[-1], r"\[\d\d:\d\d UTC\]$")
        self.assertEqual(self.a.snapshot(), before)
        self.assertEqual(self.tracking(), self.origin_head())

    def test_a_second_start_names_nothing_new_but_what_the_branch_lacks(self):
        self.push_from_b("theirs")
        self.start()
        text = self.start()
        self.assertNotIn("nie widziała", text)
        self.assertIn("nie ma 1 commita z origin/master", text)

    def test_nothing_new_is_silence(self):
        self.assertEqual(self.start(), "")

    def test_the_list_has_a_limit_and_names_the_rest(self):
        self.push_from_b(*[f"theirs {n}" for n in range(12)])
        text = self.start()
        self.assertIn("12 nowych commitów", text)
        self.assertEqual(sum(1 for line in text.splitlines() if line.startswith("- ") and "kolejnych" not in line), 10)
        self.assertIn("i 2 kolejnych: `git log --oneline", text)

    def test_long_subjects_are_cut(self):
        self.cfg["session_start"]["subject_max"] = 20
        self.push_from_b("a subject much longer than twenty characters")
        line = self.start().splitlines()[1]
        self.assertTrue(line.endswith("…"), line)

    def test_cloud_session_compaction_and_the_switch_are_silent_and_fetch_nothing(self):
        self.push_from_b("theirs")
        before = self.tracking()
        os.environ["CLAUDE_CODE_REMOTE"] = "true"
        self.assertEqual(self.start(), "")
        os.environ.pop("CLAUDE_CODE_REMOTE")
        self.assertEqual(self.start(source="compact"), "")
        os.environ[S.OFF_ENV] = "1"
        self.assertEqual(self.start(), "")
        self.assertEqual(self.tracking(), before)

    def test_a_running_synchronisation_is_left_to_fetch_by_itself(self):
        self.push_from_b("theirs")
        before = self.tracking()
        lock = Path(git(self.a.path, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "sync-mechanical.lock"
        lock.write_text("1 now\n", encoding="utf-8")
        self.assertEqual(self.start(), "")
        self.assertEqual(self.tracking(), before)
        t = time.time() - 3600
        os.utime(lock, (t, t))
        self.assertIn("nie widziała", self.start(), "a dead lock does not stop the fetch")

    def lock_holder(self, then: str):
        code = ("import os, signal, sys\nfrom pathlib import Path\n"
                f"sys.path.insert(0, {str(Path(S.__file__).parent)!r})\nimport sync as S\n"
                f"lock = S.Lock(S.locate(Path({str(self.a.path)!r})), 30)\n"
                "print('held' if lock.acquire() else 'refused', flush=True)\n"
                + ("os.kill(os.getpid(), signal.SIGSTOP)\n" if then == "stop" else "os._exit(0)\n"))
        child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        self.assertEqual(child.stdout.readline().strip(), "held")
        self.addCleanup(child.stdout.close)
        return child

    @unittest.skipIf(os.name == "nt", "freezing a process with SIGSTOP is POSIX")
    def test_a_run_frozen_by_sleep_still_counts_as_running(self):
        """A run frozen with the laptop holds its lock however old the file looks, so the start
        fetch does not run beside it when it resumes (review of 12.11.2026)."""
        self.push_from_b("theirs")
        before = self.tracking()
        child = self.lock_holder("stop")
        try:
            lock = Path(git(self.a.path, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "sync-mechanical.lock"
            t = time.time() - 3 * 3600
            os.utime(lock, (t, t))
            self.assertEqual(self.start(), "")
            self.assertEqual(self.tracking(), before)
        finally:
            child.kill()
            child.wait()

    def test_a_crashed_run_does_not_stop_the_fetch(self):
        self.push_from_b("theirs")
        child = self.lock_holder("exit")
        child.wait()
        self.assertIn("nie widziała", self.start(), "a run that ended holds nothing")

    def test_a_failed_fetch_is_one_line(self):
        git(self.a.path, "remote", "set-url", "origin", str(self.tmp / "no-such-origin.git"))
        text = self.start()
        self.assertEqual(len(text.splitlines()), 1, text)
        self.assertIn("nie powiodło się", text)
        self.assertIn("gałąź nietknięta", text)

    def test_a_fetch_out_of_time_is_one_line(self):
        self.cfg["session_start"]["fetch_timeout_s"] = 0.001
        self.push_from_b("theirs")
        text = self.start()
        self.assertEqual(len(text.splitlines()), 1, text)
        self.assertIn("przekroczony czas", text)

    def test_a_branch_tracking_nothing_is_measured_against_the_default_upstream(self):
        git(self.a.path, "checkout", "-q", "-b", "session-branch")
        self.push_from_b("theirs")
        text = self.start()
        self.assertIn("1 nowy commit na origin/master", text)
        self.assertIn("Gałąź session-branch nie ma 1 commita", text)
        self.assertEqual(git(self.a.path, "symbolic-ref", "--short", "HEAD"), "session-branch")

    def test_without_the_key_the_default_upstream_is_origins_main_branch_and_the_key_wins(self):
        # The main branch is a name only DEPLOYMENT_MAIN_BRANCH holds, so it cannot come from deployment.yaml.
        del self.cfg["session_start"]["default_upstream"]
        self.b.commit("theirs", **{"b.txt": "beta theirs\n"})
        git(self.b.path, "push", "-q", "origin", "HEAD:refs/heads/trunk-under-test", "HEAD:refs/heads/master")
        os.environ["DEPLOYMENT_MAIN_BRANCH"] = "trunk-under-test"
        git(self.a.path, "checkout", "-q", "-b", "session-branch")
        text = self.start()
        self.assertIn("Gałąź session-branch nie ma 1 commita z origin/trunk-under-test", text)
        self.cfg["session_start"]["default_upstream"] = "origin/master"
        text = self.start()
        self.assertIn("Gałąź session-branch nie ma 1 commita z origin/master", text)
        self.assertNotIn("trunk-under-test", text)

    def test_a_linked_worktree_is_served_too(self):
        wt = self.tmp / "wt"
        git(self.a.path, "worktree", "add", "-q", "-b", "wt-branch", str(wt))
        self.push_from_b("theirs")
        self.assertIn("1 nowy commit", self.start(wt))

    def test_outside_a_repository_is_silence(self):
        outside = self.tmp / "plain"
        outside.mkdir()
        self.assertEqual(self.start(outside), "")

    # ── a fetch a moment ago is not repeated ──

    def test_a_fetch_a_moment_ago_is_not_repeated_and_the_line_says_how_old_the_reading_is(self):
        del self.cfg["session_start"]["fetch_fresh_s"]  # the default
        self.push_from_b("theirs one")
        text, fetches = self.start_counting_fetches()
        self.assertEqual(fetches, 1, "a fresh clone has neither FETCH_HEAD nor a reflog of the ref")
        self.assertIn("1 nowy commit", text)
        before = self.tracking()
        self.push_from_b("theirs two")
        text, fetches = self.start_counting_fetches()
        self.assertEqual(fetches, 0, text)
        self.assertEqual(self.tracking(), before)
        self.assertNotIn("nie widziała", text)
        self.assertRegex(text, r"^Gałąź master nie ma 1 commita z origin/master według stanu sprzed \d+ s "
                               r"\(bez nowego pobrania\) — ten hak jej nie rusza; .* \[\d\d:\d\d UTC\]$")

    def test_a_fetch_older_than_the_threshold_or_from_the_future_is_repeated(self):
        self.cfg["session_start"]["fetch_fresh_s"] = 120
        self.start()
        self.age(self.fetch_head(), 121)
        self.push_from_b("theirs one")
        text, fetches = self.start_counting_fetches()
        self.assertEqual(fetches, 1)
        self.assertIn("1 nowy commit", text)
        self.assertNotIn("bez nowego pobrania", text)
        self.age(self.fetch_head(), -3600)  # a clock set back since
        self.push_from_b("theirs two")
        text, fetches = self.start_counting_fetches()
        self.assertEqual(fetches, 1)
        self.assertIn("1 nowy commit", text)

    def test_a_threshold_of_zero_fetches_every_time(self):
        self.start()
        _, fetches = self.start_counting_fetches()
        self.assertEqual(fetches, 1)

    def test_a_failed_fetch_leaves_no_freshness_behind(self):
        self.cfg["session_start"]["fetch_fresh_s"] = 120
        url = git(self.a.path, "remote", "get-url", "origin")
        git(self.a.path, "remote", "set-url", "origin", str(self.tmp / "no-such-origin.git"))
        self.assertIn("nie powiodło się", self.start())
        fetch_head = self.fetch_head()
        self.assertFalse(fetch_head.exists() and fetch_head.stat().st_size, "git empties FETCH_HEAD before the network")
        git(self.a.path, "remote", "set-url", "origin", url)
        self.push_from_b("theirs")
        text, fetches = self.start_counting_fetches()
        self.assertEqual(fetches, 1)
        self.assertIn("1 nowy commit", text)

    def test_fetch_head_of_another_branch_or_another_tip_is_no_proof(self):
        self.cfg["session_start"]["fetch_fresh_s"] = 120
        tip = self.tracking()
        self.fetch_head().write_text(f"{tip}\tnot-for-merge\tbranch 'other' of {self.origin}\n", encoding="utf-8")
        _, fetches = self.start_counting_fetches()
        self.assertEqual(fetches, 1)
        self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        self.a.push()  # the push moves the ref past the tip FETCH_HEAD holds
        self.assertNotIn(self.tracking(), self.fetch_head().read_text(encoding="utf-8"))
        _, fetches = self.start_counting_fetches()
        self.assertEqual(fetches, 1)

    def test_without_fetch_head_the_reflog_of_the_ref_tells_the_age(self):
        self.cfg["session_start"]["fetch_fresh_s"] = 120
        self.push_from_b("theirs one")
        self.start()  # moves the ref, so its reflog has an entry from a moment ago
        self.fetch_head().unlink()
        self.push_from_b("theirs two")
        text, fetches = self.start_counting_fetches()
        self.assertEqual(fetches, 0, text)
        self.assertIn("nie ma 1 commita z origin/master według stanu sprzed", text)
        # an entry an hour old — written as a fetch would, with the date git gives it — is no freshness
        seed = git(self.a.path, "rev-parse", "HEAD")
        with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": f"@{int(time.time()) - 3600} +0000"}):
            git(self.a.path, "update-ref", "-m", "fetch: an hour ago", "refs/remotes/origin/master", seed)
        text, fetches = self.start_counting_fetches()
        self.assertEqual(fetches, 1)
        self.assertIn("2 nowe commity", text)
        # an empty reflog tells nothing
        self.fetch_head().unlink()
        git(self.a.path, "reflog", "expire", "--expire=all", "refs/remotes/origin/master")
        _, fetches = self.start_counting_fetches()
        self.assertEqual(fetches, 1)

    def test_a_linked_worktree_reads_its_own_fetch_head(self):
        self.cfg["session_start"]["fetch_fresh_s"] = 120
        wt = self.tmp / "wt"
        git(self.a.path, "worktree", "add", "-q", "-b", "wt-branch", str(wt))
        self.assertTrue((wt / ".git").is_file())
        self.push_from_b("theirs one")
        _, fetches = self.start_counting_fetches(wt)
        self.assertEqual(fetches, 1)
        self.assertNotEqual(self.fetch_head(wt), self.fetch_head())
        self.assertTrue(self.fetch_head(wt).is_file())
        self.push_from_b("theirs two")
        text, fetches = self.start_counting_fetches(wt)
        self.assertEqual(fetches, 0, text)
        self.assertIn("Gałąź wt-branch nie ma 1 commita z origin/master według stanu sprzed", text)

    def test_main_reads_the_hook_input_and_always_exits_zero(self):
        self.push_from_b("theirs")
        cfg_path = self.tmp / "config.yaml"
        import yaml
        cfg_path.write_text(yaml.safe_dump(self.cfg, allow_unicode=True), encoding="utf-8")
        out = io.StringIO()
        stdin = sys.stdin
        try:
            sys.stdin = io.StringIO('{"source": "compact"}')
            with contextlib.redirect_stdout(out):
                self.assertEqual(start.main(["--root", str(self.a.path), "--config", str(cfg_path)]), 0)
            self.assertEqual(out.getvalue(), "")
            sys.stdin = io.StringIO('{"source": "startup"}')
            with contextlib.redirect_stdout(out):
                self.assertEqual(start.main(["--root", str(self.a.path), "--config", str(cfg_path)]), 0)
        finally:
            sys.stdin = stdin
        self.assertIn("1 nowy commit", out.getvalue())


if __name__ == "__main__":
    unittest.main()
