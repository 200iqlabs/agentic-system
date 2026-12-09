"""Tests of the wiring: the post-commit hook's mode and the two heartbeat signals.

    tools/py -m unittest discover -s tools/sync-mechanical/tests

The hook mode is tested twice — its conditions with the spawn replaced, and once end to end:
a partial commit through a real hook whose detached run must finish on the real index.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import yaml

from test_sync import REPO, SyncCase, git, norm
import sync as S

LEDGER = REPO / "tools" / "events" / "ledger.py"


class HookConditions(SyncCase):
    def setUp(self):
        super().setUp()
        self.spawned: list[tuple[Path, Path]] = []
        self.real_spawn = S.spawn_run
        S.spawn_run = lambda root, config: self.spawned.append((Path(root), Path(config)))
        for key in (S.OFF_ENV, S.RUNNING_ENV):
            os.environ.pop(key, None)

    def tearDown(self):
        S.spawn_run = self.real_spawn
        super().tearDown()

    def hook(self, cwd: Path | None = None) -> tuple[int, str]:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = S.hook(cwd or self.a.path, S.DEFAULT_CONFIG)
        return code, err.getvalue()

    def test_commit_in_the_main_directory_starts_a_detached_run(self):
        self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        code, err = self.hook()
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertEqual([(p.resolve(), c) for p, c in self.spawned], [(self.a.path.resolve(), S.DEFAULT_CONFIG)])

    def test_off_switch(self):
        os.environ[S.OFF_ENV] = "1"
        self.assertEqual(self.hook(), (0, ""))
        self.assertEqual(self.spawned, [])

    def test_call_from_inside_a_run(self):
        os.environ[S.RUNNING_ENV] = "1"
        self.assertEqual(self.hook(), (0, ""))
        self.assertEqual(self.spawned, [])

    def test_linked_worktree_does_not_sync(self):
        wt = self.tmp / "wt-feature"
        git(self.a.path, "worktree", "add", "-q", "-b", "feature", str(wt))
        git(wt, "branch", "--set-upstream-to=origin/master", "feature")
        self.assertEqual(self.hook(wt), (0, ""))
        self.assertEqual(self.spawned, [])

    def test_commits_replayed_by_a_rebase_merge_or_cherry_pick_do_not_sync(self):
        gd = Path(git(self.a.path, "rev-parse", "--absolute-git-dir"))
        for marker in ("rebase-merge", "MERGE_HEAD", "CHERRY_PICK_HEAD"):
            path = gd / marker
            path.mkdir() if marker == "rebase-merge" else path.write_text("x\n", encoding="utf-8")
            try:
                self.assertEqual(self.hook(), (0, ""), marker)
            finally:
                path.rmdir() if marker == "rebase-merge" else path.unlink()
        self.assertEqual(self.spawned, [])

    def test_branch_without_upstream_does_not_sync(self):
        git(self.a.path, "checkout", "-q", "-b", "local-only")
        self.assertEqual(self.hook(), (0, ""))
        self.assertEqual(self.spawned, [])

    def test_waiting_handoff_is_one_sentence_and_no_run(self):
        self.b.commit("theirs: alpha", **{"a.txt": "alpha from B\n"})
        self.b.push()
        self.a.commit("ours: alpha", **{"a.txt": "alpha from A\n"})
        stopped = self.run_sync(self.a)
        self.assertEqual(stopped["result"], "konflikt", stopped)
        before = len(self.recorded())
        code, err = self.hook()
        self.assertEqual(code, 0)
        self.assertEqual(len(err.strip().splitlines()), 1, err)
        self.assertIn(stopped["handoff"], err)
        self.assertEqual(self.spawned, [])
        self.assertEqual(len(self.recorded()), before)

    def test_a_script_the_configuration_names_differing_from_head_stands_the_run_down(self):
        # The run starts the scripts its configuration names from the working tree and
        # pushes to origin, so another session's uncommitted change to one of them must not go out.
        self.a.commit("a script of the run", **{"tools__resolve.py": "print('v1')\n"})
        cfg = dict(self.cfg, tools=dict(self.cfg["tools"], resolve="tools/resolve.py"))
        config = self.tmp / "sync-config.yaml"
        config.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
        self.assertEqual(S.hook(self.a.path, config), 0)
        self.assertEqual(len(self.spawned), 1)
        self.assertIn("tools/resolve.py", S.code_paths(self.a.path, config, cfg))
        self.a.write("tools/resolve.py", "print('v2')\n")
        code, err = 0, io.StringIO()
        with contextlib.redirect_stderr(err):
            code = S.hook(self.a.path, config)
        self.assertEqual(code, 0)
        self.assertEqual(len(self.spawned), 1)
        self.assertIn("pominięta", err.getvalue())
        self.assertEqual(len(err.getvalue().strip().splitlines()), 1, err.getvalue())

    def test_spawned_run_gets_no_git_hook_variables(self):
        S.spawn_run = self.real_spawn
        seen = {}
        real_popen = S.subprocess.Popen

        def fake_popen(command, **kwargs):
            seen["command"], seen["env"], seen["kwargs"] = command, kwargs["env"], kwargs
            return None

        os.environ["GIT_INDEX_FILE"] = str(self.tmp / "next-index-123.lock")
        os.environ["GIT_DIR"] = str(self.tmp / "elsewhere")
        S.subprocess.Popen = fake_popen
        try:
            S.spawn_run(self.a.path, S.DEFAULT_CONFIG)
        finally:
            S.subprocess.Popen = real_popen
            os.environ.pop("GIT_INDEX_FILE", None)
            os.environ.pop("GIT_DIR", None)
        self.assertNotIn("GIT_INDEX_FILE", seen["env"])
        self.assertNotIn("GIT_DIR", seen["env"])
        self.assertNotIn(S.RUNNING_ENV, seen["env"])
        self.assertEqual(seen["env"].get("CLAUDE_CODE_SESSION_ID"), os.environ["CLAUDE_CODE_SESSION_ID"])
        self.assertEqual(seen["command"][2:], ["run", "--config", str(S.DEFAULT_CONFIG)])
        self.assertEqual(seen["kwargs"]["stdout"], subprocess.DEVNULL)


class HookIdentity(SyncCase):
    """Finding 2 of the trial on a client repository: on a station whose identity is not
    set the events ledger refuses every entry ("events: cannot tell who is writing"), and the run the
    hook starts throws its output away — so the run's entry was lost without a word. The hook says it
    in one line, with the command that fixes it, guesses nobody, and starts the run all the same."""

    def setUp(self):
        super().setUp()
        self.spawned: list[Path] = []
        self.real_spawn = S.spawn_run
        S.spawn_run = lambda root, config: self.spawned.append(Path(root))
        for key in (S.OFF_ENV, S.RUNNING_ENV, "EVENTS_WRITER", "STATION_PERSON"):
            os.environ.pop(key, None)
        cfg = dict(self.cfg, events=dict(self.cfg["events"], ledger=str(LEDGER)))
        self.config = self.tmp / "sync-config.yaml"
        self.config.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
        self.a.commit("ours", **{"a.txt": "alpha 2\n"})

    def tearDown(self):
        S.spawn_run = self.real_spawn
        super().tearDown()

    def hook(self) -> tuple[int, str]:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = S.hook(self.a.path, self.config)
        return code, err.getvalue()

    def test_a_station_with_no_identity_hears_it_in_one_line_and_the_run_starts(self):
        code, err = self.hook()
        self.assertEqual(code, 0)
        self.assertEqual(len(err.strip().splitlines()), 1, err)
        self.assertIn("tools/py tools/people/identity.py --init <id>", err)
        self.assertEqual(len(self.spawned), 1)

    def test_a_station_whose_identity_names_the_person_hears_nothing(self):
        self.a.write("CLAUDE.local.md", "person: alice\n")
        self.assertEqual(self.hook(), (0, ""))
        self.assertEqual(len(self.spawned), 1)

    def test_a_configuration_with_no_ledger_says_nothing(self):
        cfg = dict(self.cfg, events={"append": None, "entity": "."})
        self.config.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
        self.assertEqual(self.hook(), (0, ""))
        self.assertEqual(len(self.spawned), 1)


class HookEndToEnd(SyncCase):
    def test_partial_commit_through_a_real_hook_syncs_on_the_real_index(self):
        self.b.commit("theirs", **{"c.txt": "gamma from B\n"})
        self.b.push()
        cfg_path = self.tmp / "sync-config.yaml"
        cfg_path.write_text(yaml.safe_dump(self.cfg, allow_unicode=True), encoding="utf-8")
        hooks = self.tmp / "hooks-a"
        hooks.mkdir()
        hook = hooks / "post-commit"
        hook.write_text(f'#!/bin/sh\n"{Path(sys.executable).as_posix()}" "{(S.HERE / "sync.py").as_posix()}" '
                        f'hook --config "{cfg_path.as_posix()}"\n', encoding="utf-8")
        hook.chmod(0o755)
        git(self.a.path, "config", "core.hooksPath", hooks.as_posix())
        self.a.write("b.txt", "beta — staged\n")
        git(self.a.path, "add", "b.txt")
        staged = git(self.a.path, "ls-files", "-s", "b.txt")
        self.a.write("a.txt", "alpha 2\n")
        self.age_everything()
        started = time.time()
        git(self.a.path, "commit", "-q", "-m", "ours: alpha", "--", "a.txt")
        returned = time.time() - started
        deadline = time.time() + 120
        while time.time() < deadline and not self.recorded():
            time.sleep(0.5)
        entries = self.recorded()
        self.assertEqual(len(entries), 1, entries)
        self.assertIn("wynik: ok", entries[0])
        self.assertEqual(git(self.origin, "log", "--first-parent", "--format=%s", "-2", "master").splitlines(),
                         [S.merge_subject(1, 1), "ours: alpha"])
        self.assertEqual(git(self.origin, "log", "-1", "--format=%s", "master^2"), "theirs")
        self.assertEqual(git(self.a.path, "ls-files", "-s", "b.txt"), staged)
        self.assertEqual(git(self.a.path, "diff", "--cached", "--name-only"), "b.txt")
        self.assertEqual(norm(self.a.read("c.txt")), "gamma from B\n")
        self.assertLess(returned, 20, "the commit waited for the run")


def write_stream(root: Path, stream: str, entries: list[dict]) -> None:
    path = root / "events" / "2026" / "10" / f"{stream}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({"strumien": stream, "schema_version": 1, "start": "2026-10-01T00:00:00Z"})]
    lines += [json.dumps(e, ensure_ascii=False) for e in entries]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def sync_entry(writer: str, when: datetime, result: str, system: str = "git/origin",
               station: str | None = None) -> dict:
    stamp = when.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S.") + f"{when.microsecond // 1000:03d}Z"
    entry = {"id": f"EV-{stamp}-{writer}-a1b2", "typ": "przebieg_synchronizacji",
             "kiedy": when.isoformat(timespec="seconds"), "encja": ".", "system": system, "wynik": result,
             "co": f"przebieg {result}"}
    if station:
        entry["stacja"] = station
    return entry


class Signals(SyncCase):
    def setUp(self):
        super().setUp()
        self.cfg["events"]["ledger"] = str(LEDGER)
        os.environ["EVENTS_WRITER"] = "alice"
        self.now = datetime.now(timezone.utc)

    def signal(self, name: str, root: Path | None = None) -> tuple[int, dict | None, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = S.signal(name, root or self.a.path, self.cfg, now=self.now)
        return code, (json.loads(out.getvalue()) if out.getvalue().strip() else None), err.getvalue()

    def test_last_sync_counts_whole_days_since_this_persons_last_ok(self):
        write_stream(self.a.path, "s1", [
            sync_entry("alice", self.now - timedelta(days=3, hours=2), "ok"),
            sync_entry("alice", self.now - timedelta(days=1), "pominiety"),
            sync_entry("bob", self.now - timedelta(hours=1), "ok"),
            sync_entry("alice", self.now - timedelta(hours=2), "ok", system="airtable/crm"),
        ])
        code, payload, err = self.signal("last-sync")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["value"], 3)
        self.assertEqual(payload["details"]["last_result"], "pominiety")
        self.assertEqual(payload["details"]["person"], "alice")
        self.assertEqual(payload["details"]["handoff"], "—")

    def test_last_sync_without_any_ok_entry_cannot_be_counted(self):
        write_stream(self.a.path, "s1", [sync_entry("alice", self.now - timedelta(hours=3), "pominiety"),
                                         sync_entry("bob", self.now - timedelta(hours=1), "ok")])
        code, payload, err = self.signal("last-sync")
        self.assertNotEqual(code, 0)
        self.assertIsNone(payload)
        self.assertIn("alice", err.strip().splitlines()[-1])

    def name_station(self, name: str) -> None:
        self.a.write("CLAUDE.local.md", f"person: alice\nstation: {name}\n")

    def test_last_sync_counts_this_station_not_the_persons_other_one(self):
        self.name_station("stacja-a")
        write_stream(self.a.path, "s1", [
            sync_entry("alice", self.now - timedelta(days=4, hours=1), "ok"),                     # before the field
            sync_entry("alice", self.now - timedelta(hours=3), "ok", station="stacja-b"),         # the other station
            sync_entry("bob", self.now - timedelta(hours=1), "ok", station="stacja-a"),       # this station, another writer
        ])
        code, payload, err = self.signal("last-sync")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["value"], 0)
        self.assertEqual((payload["details"]["station"], payload["details"]["person"]), ("stacja-a", "alice"))
        write_stream(self.a.path, "s1", [
            sync_entry("alice", self.now - timedelta(days=4, hours=1), "ok"),
            sync_entry("alice", self.now - timedelta(hours=3), "ok", station="stacja-b"),
            sync_entry("alice", self.now - timedelta(days=2, hours=1), "pominiety", station="stacja-a"),
        ])
        code, payload, err = self.signal("last-sync")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["value"], 4, "an entry with no station counts for its writer's station")
        self.assertEqual(payload["details"]["last_result"], "pominiety")

    def test_station_with_no_name_counts_only_unnamed_entries_of_its_person(self):
        write_stream(self.a.path, "s1", [
            sync_entry("alice", self.now - timedelta(days=5, hours=1), "ok"),
            sync_entry("alice", self.now - timedelta(hours=2), "ok", station="stacja-b"),
        ])
        code, payload, err = self.signal("last-sync")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["value"], 5)
        self.assertEqual(payload["details"]["station"], "bez nazwy")

    def test_only_the_other_stations_ok_cannot_be_counted_here(self):
        self.name_station("stacja-a")
        write_stream(self.a.path, "s1", [sync_entry("alice", self.now - timedelta(hours=2), "ok", station="stacja-b")])
        code, payload, err = self.signal("last-sync")
        self.assertNotEqual(code, 0)
        self.assertIsNone(payload)
        self.assertIn("stacja-a", err.strip().splitlines()[-1])

    def test_git_state_counts_unpushed_commits_without_the_network(self):
        self.a.commit("ours 1", **{"a.txt": "alpha 2\n"})
        self.a.commit("ours 2", **{"a.txt": "alpha 3\n"})
        self.b.commit("theirs", **{"b.txt": "beta 2\n"})
        self.b.push()
        git(self.a.path, "fetch", "-q", "origin")
        self.b.commit("theirs, not fetched", **{"b.txt": "beta 3\n"})
        self.b.push()
        self.a.write("draft.md", "untracked\n")
        self.a.write("notes.md", "changed\n")
        git(self.a.path, "remote", "set-url", "origin", str(self.tmp / "no-such-origin.git"))
        code, payload, err = self.signal("git-state")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["value"], 2)
        details = payload["details"]
        self.assertEqual((details["behind"], details["changed"], details["untracked"], details["handoff"]),
                         (1, 1, 1, "—"))
        self.assertEqual(details["fetched_minutes"], 0, "a plain `git fetch origin` holds the tip in FETCH_HEAD")

    def aged(self, rel: str, hours: float) -> None:
        moment = (self.now - timedelta(hours=hours)).timestamp()
        os.utime(self.a.path / rel, (moment, moment))

    def test_stale_dirty_files_counts_what_nobody_touched_for_a_day(self):
        self.a.write("left-behind.md", "untracked\n")
        self.a.write("notes.md", "changed\n")
        self.a.write("in-progress.md", "untracked\n")
        self.aged("left-behind.md", 25.5)
        self.aged("notes.md", 49.5)
        self.aged("in-progress.md", 23)
        code, payload, err = self.signal("stale-dirty-files")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["value"], 2)
        self.assertEqual(payload["items"], [{"path": "notes.md", "hours": 49}, {"path": "left-behind.md", "hours": 25}])
        self.assertEqual((payload["details"]["hours"], payload["details"]["oldest_hours"]), (24, 49))

    def test_stale_dirty_files_takes_its_threshold_from_the_configuration(self):
        self.a.write("left-behind.md", "untracked\n")
        self.aged("left-behind.md", 7)
        self.cfg = {**self.cfg, "stale_dirty_hours": 6}
        code, payload, err = self.signal("stale-dirty-files")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["value"], 1)

    def test_stale_dirty_files_is_zero_on_a_clean_tree(self):
        code, payload, err = self.signal("stale-dirty-files")
        self.assertEqual(code, 0, err)
        self.assertEqual((payload["value"], payload["items"], payload["details"]["oldest_hours"]), (0, [], "—"))

    def test_stale_dirty_files_passes_over_a_deleted_file(self):
        (self.a.path / "notes.md").unlink()
        code, payload, err = self.signal("stale-dirty-files")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["value"], 0)

    def fetch_head(self) -> Path:
        return Path(git(self.a.path, "rev-parse", "--path-format=absolute", "--git-path", "FETCH_HEAD"))

    def test_git_state_dates_the_reading_by_the_fetch_not_by_the_commit(self):
        # A commit made long ago and fetched now. Without FETCH_HEAD the age comes from the reflog —
        # from its entry's time; until 15.10 the signal read the commit's (`%ct`), here 2001.
        dated = "2001-01-01T00:00:00+00:00"
        with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": dated, "GIT_AUTHOR_DATE": dated}):
            self.b.commit("theirs, dated 2001", **{"b.txt": "beta 2\n"})
        self.b.push()
        git(self.a.path, "fetch", "-q", "origin")
        self.assertEqual(git(self.a.path, "log", "-1", "--format=%cs", "refs/remotes/origin/master"), "2001-01-01")
        self.fetch_head().unlink()
        code, payload, err = self.signal("git-state")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["details"]["fetched_minutes"], 0)

    def test_git_state_with_an_empty_fetch_head_shows_no_age(self):
        # A fetch empties FETCH_HEAD before it reaches the network, so one that failed leaves an
        # empty file with a fresh time; until 15.10 the signal read that as a fetch a moment ago.
        git(self.a.path, "fetch", "-q", "origin")
        git(self.a.path, "remote", "set-url", "origin", str(self.tmp / "no-such-origin.git"))
        git(self.a.path, "fetch", "-q", "origin", ok=False)
        self.assertEqual(self.fetch_head().read_text(encoding="utf-8"), "")
        code, payload, err = self.signal("git-state")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["details"]["fetched_minutes"], "—")

    def test_git_state_on_a_branch_that_tracks_nothing_reads_it_against_the_default_upstream(self):
        # A session in a linked worktree works on a branch with no upstream (OS-29 on windows-alice).
        self.cfg["session_start"] = {"default_upstream": "origin/master"}
        git(self.a.path, "checkout", "-q", "-b", "session-branch")
        self.a.commit("ours on the session branch", **{"a.txt": "alpha 2\n"})
        code, payload, err = self.signal("git-state")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["value"], 1)
        self.assertEqual(payload["details"]["upstream"], "origin/master")

    def test_git_state_on_a_branch_that_tracks_nothing_without_the_key_reads_it_against_origins_main_branch(self):
        # Since 22.10 a configuration without `default_upstream` means origin/<main branch>, not "cannot be counted";
        # the main branch here is a name only DEPLOYMENT_MAIN_BRANCH holds.
        self.cfg["session_start"] = {}
        git(self.a.path, "push", "-q", "origin", "HEAD:refs/heads/trunk-under-test")
        os.environ["DEPLOYMENT_MAIN_BRANCH"] = "trunk-under-test"
        git(self.a.path, "checkout", "-q", "-b", "session-branch")
        self.a.commit("ours on the session branch", **{"a.txt": "alpha 2\n"})
        code, payload, err = self.signal("git-state")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["value"], 1)
        self.assertEqual(payload["details"]["upstream"], "origin/trunk-under-test")

    def test_git_state_on_a_branch_that_tracks_nothing_cannot_be_counted_against_a_remote_the_repository_lacks(self):
        self.cfg["session_start"] = {"default_upstream": "no-such-remote/master"}
        git(self.a.path, "checkout", "-q", "-b", "session-branch")
        code, payload, err = self.signal("git-state")
        self.assertEqual(code, 3)
        self.assertIsNone(payload)
        self.assertIn("nie śledzi", err)

    def test_a_run_still_refuses_a_branch_that_tracks_nothing_though_a_default_upstream_is_configured(self):
        # The fallback is the signal's alone: it passes the configuration, a run's `locate` does not.
        self.cfg["session_start"] = {"default_upstream": "origin/master"}
        git(self.a.path, "checkout", "-q", "-b", "session-branch")
        with self.assertRaises(S.Stop) as raised:
            S.locate(self.a.path)
        self.assertIn("nie śledzi", raised.exception.sentence)

    def test_git_state_names_a_waiting_handoff(self):
        self.b.commit("theirs: alpha", **{"a.txt": "alpha from B\n"})
        self.b.push()
        self.a.commit("ours: alpha", **{"a.txt": "alpha from A\n"})
        stopped = self.run_sync(self.a)
        self.assertEqual(stopped["result"], "konflikt", stopped)
        code, payload, _err = self.signal("git-state")
        self.assertEqual(code, 0)
        self.assertEqual(payload["details"]["handoff"], stopped["handoff"])


if __name__ == "__main__":
    unittest.main()
