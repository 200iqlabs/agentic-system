"""Tests of the stream a synchronisation run's ledger entry goes into (`event_stream` in sync.py): the calling
session's own when the session works in the synchronised checkout, `sync-mechanical-<run>` when no session calls
or the session works in another checkout — a worktree session landing its result in the main directory, whose
entry, written there under the session's name, lay loose beside the stream its branch carries and stopped the
main directory's fast-forward on 11.11 (commit 0c4f677ac5).

    tools/py -m unittest tools/sync-mechanical/tests/test_sync_event_stream.py

A file of its own, beside test_sync.py, on a bare origin, one clone and a linked worktree of it.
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
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent
REPO = TOOL.parents[1]
sys.path.insert(0, str(TOOL))
import sync as S  # noqa: E402

APPEND = REPO / "tools" / "events" / "append.py"
TRANSCRIPTS = REPO / "tools" / "sessions" / "transcripts.py"
SESSION = "4c0ffee0-0000-4000-8000-00000000e2e0"
RUN_ID = "20261111T160000Z-ab12"
AUTOMATON = f"sync-mechanical-{RUN_ID}"
TASKS_SCHEMA = "id_prefix: ACME\nowners: [alice, bob]\n"

# Stands in for append.py: what it was called with, and the entry it was given.
RECORD = """\
import json, sys
with open(sys.argv[1], "a", encoding="utf-8") as f:
    f.write(json.dumps({"args": sys.argv[2:], "entry": sys.stdin.read()}) + "\\n")
"""


def git(cwd: Path, *args: str) -> str:
    r = subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args], cwd=str(cwd),
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise AssertionError(f"git {' '.join(args)} in {cwd}: {r.stderr}")
    return r.stdout.strip()


def rmtree(path: Path) -> None:
    def onerror(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    shutil.rmtree(path, onerror=onerror)


def munge(path: Path) -> str:
    """The name of a checkout's transcript directory — the session register's rule (transcripts.munge)."""
    return S.load_module(TRANSCRIPTS, "sessions_transcripts_for_sync").munge(path)


@unittest.skipIf(shutil.which("git") is None, "needs git")
class EventStream(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sms-")).resolve()
        self.saved_env = dict(os.environ)
        for key in ("EVENTS_STREAM", "CLAUDE_CODE_SESSION_ID", "AGENT_STATE_DIR", S.RUNNING_ENV):
            os.environ.pop(key, None)
        self.projects = self.tmp / "claude" / "projects"
        self.projects.mkdir(parents=True)
        os.environ.update(CLAUDE_CONFIG_DIR=str(self.tmp / "claude"), EVENTS_WRITER="bob", PYTHONIOENCODING="utf-8")

        origin = self.tmp / "origin.git"
        git(self.tmp, "init", "-q", "--bare", "-b", "master", str(origin))
        main = self.tmp / "main"
        git(self.tmp, "clone", "-q", str(origin), str(main))
        git(main, "config", "core.hooksPath", str(self.tmp / "no-hooks"))
        (main / "tools" / "tasks").mkdir(parents=True)
        (main / "tools" / "tasks" / "schema.yaml").write_text(TASKS_SCHEMA, encoding="utf-8")
        (main / "a.txt").write_text("a\n", encoding="utf-8")
        git(main, "add", "-A")
        git(main, "commit", "-q", "-m", "seed")
        git(main, "push", "-q", "origin", "HEAD:master")
        git(main, "branch", "-q", "--set-upstream-to", "origin/master")
        git(main, "worktree", "add", "-q", "-b", "wt", str(main / ".claude" / "worktrees" / "wt"))

        self.cfg = S.load_config(S.DEFAULT_CONFIG)
        self.cfg["activity"]["transcripts_module"] = str(TRANSCRIPTS)
        self.cfg["session_start"] = {"default_upstream": "origin/master"}
        self.log = self.tmp / "append.log"
        (self.tmp / "record.py").write_text(RECORD, encoding="utf-8")
        self.cfg["events"] = {"append": [str(self.tmp / "record.py"), str(self.log)], "entity": "."}
        self.main = S.locate(main).root
        self.tree = S.locate(main / ".claude" / "worktrees" / "wt", self.cfg).root

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved_env)
        rmtree(self.tmp)

    # ── helpers ──

    def session_in(self, checkout: Path | str) -> None:
        """The calling session, its transcript in the directory of `checkout` (a path, or a directory name)."""
        os.environ["CLAUDE_CODE_SESSION_ID"] = SESSION
        directory = self.projects / (checkout if isinstance(checkout, str) else munge(checkout))
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{SESSION}.jsonl").write_text('{"type": "user"}\n', encoding="utf-8")

    def append(self, root: Path) -> str | None:
        """The stream append.py was told to write, after one run of the checkout `root` — None: its default."""
        repo = S.locate(root, self.cfg)
        warning = S.append_event(S.Run(repo, self.cfg, RUN_ID, datetime.now(timezone.utc)), "ok", "Nic do zrobienia.")
        self.assertIsNone(warning)
        [call] = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]
        self.log.unlink()
        args = call["args"]
        return args[args.index("--stream") + 1] if "--stream" in args else None

    # ── cases ──

    def test_a_session_in_the_main_checkout_writes_its_own_stream(self):
        self.session_in(self.main)
        self.assertIsNone(self.append(self.main), "the session's own stream, as before")

    def test_a_worktree_session_landing_in_the_main_directory_writes_the_automatons_stream(self):
        self.session_in(self.tree)
        self.assertEqual(self.append(self.main), AUTOMATON)

    def test_a_worktree_session_synchronising_its_own_worktree_writes_its_own_stream(self):
        self.session_in(self.tree)
        self.assertIsNone(self.append(self.tree))

    def test_a_session_of_a_gone_worktree_belongs_to_the_main_checkout(self):
        """The register's rule: the main checkout owns the transcript directories of worktrees that no longer exist."""
        self.session_in(munge(self.main) + "--claude-worktrees-gone")
        self.assertIsNone(self.append(self.main))

    def test_a_session_with_no_transcript_here_writes_the_automatons_stream(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = SESSION
        self.assertEqual(self.append(self.main), AUTOMATON)

    def test_no_session_writes_the_automatons_stream(self):
        self.assertEqual(self.append(self.main), AUTOMATON)

    def test_without_the_transcripts_module_the_session_writes_its_own_stream_as_before(self):
        self.cfg["activity"]["transcripts_module"] = None
        self.session_in(self.tree)
        self.assertIsNone(self.append(self.main))

    def test_a_module_that_cannot_answer_gives_the_automatons_stream(self):
        self.cfg["activity"]["transcripts_module"] = str(self.tmp / "no-such-module.py")
        self.session_in(self.main)
        self.assertEqual(self.append(self.main), AUTOMATON)

    def test_a_stream_the_caller_names_is_left_to_append(self):
        os.environ["EVENTS_STREAM"] = "named-by-caller"
        self.session_in(self.tree)
        self.assertIsNone(self.append(self.main))

    def test_the_real_writer_puts_a_worktree_sessions_landing_into_the_automatons_file(self):
        """Through append.py itself: nothing named after the session in the main directory's ledger — the file that
        stopped the fast-forward on 11.11 — and the entry still names the session."""
        self.session_in(self.tree)
        self.cfg["events"] = {"append": [str(APPEND), "--root", "{root}"], "entity": "."}
        run = S.Run(S.locate(self.main), self.cfg, RUN_ID, datetime.now(timezone.utc))
        self.assertIsNone(S.append_event(run, "ok", "Nic do zrobienia."))
        files = sorted(p.name for p in (self.main / "events").rglob("*.jsonl"))
        self.assertEqual(files, [f"{AUTOMATON}.jsonl"])
        [path] = list((self.main / "events").rglob("*.jsonl"))
        entries = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if '"typ"' in line]
        self.assertEqual([(e["typ"], e["sesja"]) for e in entries], [("przebieg_synchronizacji", SESSION)])
        self.assertFalse((self.tree / "events").exists())

    def test_a_session_id_that_is_no_stream_name_gives_the_automatons_stream(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "../elsewhere"
        self.assertEqual(self.append(self.main), AUTOMATON)

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                     "a directory with no permissions refuses only a plain user on a POSIX system")
    def test_a_transcript_directory_that_cannot_be_read_gives_the_automatons_stream_and_never_raises(self):
        """`Path.is_file` raises PermissionError where it cannot look; `append_event` serves `execute` and `land`,
        which never raise."""
        self.session_in(self.main)
        directory = self.projects / munge(self.main)
        os.chmod(directory, 0)
        try:
            self.assertEqual(self.append(self.main), AUTOMATON)
        finally:
            os.chmod(directory, stat.S_IRWXU)   # before tearDown removes the sandbox

    def test_the_landing_of_a_worktree_session_leaves_the_fast_forward_free(self):
        """The incident of 11.11 (commit 0c4f677ac5): the worktree session's stream is committed on its branch; the
        run's entry in the main directory, written under the session's name, lay there untracked at the same path,
        and `git merge --ff-only` of the session's result refused. Written in the automaton's stream, it is in no
        one's way."""
        self.session_in(self.tree)
        work = "typ: przebieg_synchronizacji\nencja: .\nsystem: git/origin\nwynik: ok\nco: praca sesji w worktree\n"
        done = subprocess.run([sys.executable, str(APPEND), "--root", str(self.tree)], input=work, capture_output=True,
                              text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        [own] = [p.relative_to(self.tree).as_posix() for p in (self.tree / "events").rglob(f"{SESSION}.jsonl")]
        git(self.tree, "add", "--", own)
        git(self.tree, "commit", "-q", "-m", "the session's work with its stream")

        self.cfg["events"] = {"append": [str(APPEND), "--root", "{root}"], "entity": "."}
        run = S.Run(S.locate(self.main), self.cfg, RUN_ID, datetime.now(timezone.utc))
        self.assertIsNone(S.append_event(run, "konflikt", "Lądowanie wstrzymane."))
        self.assertFalse((self.main / own).exists(), "nothing at the path the session's branch carries")
        merged = subprocess.run(["git", "merge", "--ff-only", "-q", "wt"], cwd=str(self.main), capture_output=True,
                                text=True, encoding="utf-8")
        self.assertEqual(merged.returncode, 0, merged.stderr)
        self.assertEqual(git(self.main, "rev-parse", "HEAD"), git(self.tree, "rev-parse", "HEAD"))
        loose = git(self.main, "ls-files", "--others", "--exclude-standard", "--", "events").splitlines()
        self.assertEqual([Path(p).name for p in loose], [f"{AUTOMATON}.jsonl"])


if __name__ == "__main__":
    unittest.main()
