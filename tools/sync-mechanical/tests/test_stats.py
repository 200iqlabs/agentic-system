"""Tests of the `stats` mode: the guard's reasons read back from the ledger, what another
window would have let through, and the count of runs against the commits of the same time.

    tools/py -m unittest discover -s tools/sync-mechanical/tests
"""
from __future__ import annotations

import os
import re
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from test_hook_signals import LEDGER, sync_entry, write_stream
from test_sync import SyncCase
import sync as S

CFG = {"generated": {"keep_on_merge": ["context/tasks/_index.md"],
                     "regions": [{"pattern": "*/status.md", "markers": [["<!-- AUTO:START -->", "<!-- AUTO:END -->"]]}]}}


def skipped(*reasons: str) -> str:
    return S.SKIPPED + "; ".join(reasons) + " — nic nie zmieniono."


def sessions(*items: tuple[str, int], more: int = 0) -> str:
    return f"{S.REASON_SESSIONS} (" + S.listing([(sid, age * 60) for sid, age in items]) + \
        (f" i {more} kolejnych" if more else "") + ")"


def files(*items: tuple[str, int], more: int = 0) -> str:
    return f"{S.REASON_FILES} (" + S.listing([(p, age * 60) for p, age in items]) + \
        (f" i {more} kolejnych" if more else "") + ")"


class ReadSkip(unittest.TestCase):
    def test_every_reason_is_read_back_with_its_items(self):
        sentence = skipped(f"{S.REASON_GIT_OP} (index.lock)", sessions(("abcd1234", 1), ("ef567890", 7), more=3),
                           files(("context/tasks/_index.md", 0), ("notes.md", 12)))
        found = S.read_skip(sentence)
        self.assertEqual(set(found), {"git-operation", "sessions", "files"})
        self.assertEqual(found["sessions"], {"items": [("abcd1234", 1), ("ef567890", 7)], "more": 3, "whole": True})
        self.assertEqual(found["files"]["items"], [("context/tasks/_index.md", 0), ("notes.md", 12)])
        self.assertTrue(found["files"]["whole"])

    def test_listing_of_the_guard_names_three_and_counts_the_rest(self):
        text = S.listing([("a", 60), ("b", 120), ("c", 180), ("d", 240), ("e", 300)])
        self.assertEqual(text, "a 1 min temu, b 2 min temu, c 3 min temu i 2 kolejnych")
        found = S.read_skip(skipped(f"{S.REASON_FILES} ({text})"))
        self.assertEqual(found["files"]["more"], 2)

    def test_a_sentence_cut_by_the_ledger_leaves_its_last_list_unsettled(self):
        sentence = S.one_line(skipped(sessions(("abcd1234", 1)), files(("context/tasks/_index.md", 0),
                                                                          ("context/projects/X/status.md", 3),
                                                                          ("tools/some/very/long/path.py", 9))), 150)
        self.assertTrue(sentence.endswith("…"))
        found = S.read_skip(sentence)
        self.assertTrue(found["sessions"]["whole"])
        self.assertFalse(found["files"]["whole"])

    def test_plain_reasons(self):
        self.assertEqual(set(S.read_skip(f"{S.SKIPPED}{S.REASON_LOCK} w tym repozytorium.")), {"another-run"})
        self.assertEqual(set(S.read_skip(f"{S.SKIPPED}{S.REASON_MOVED} 3 podejść z rzędu — trwa praca")),
                         {"branch-moving"})
        self.assertEqual(set(S.read_skip(f"{S.SKIPPED}{S.REASON_GIT_OP} (rebase-merge).")), {"git-operation"})


class WouldPass(unittest.TestCase):
    def check(self, sentence: str, window: float, count_generated: bool) -> bool:
        return S.would_pass(S.read_skip(sentence), window, CFG, count_generated)

    def test_sessions_pass_a_window_shorter_than_the_youngest(self):
        sentence = skipped(sessions(("abcd1234", 10)))
        self.assertFalse(self.check(sentence, 60, True))
        self.assertTrue(self.check(sentence, 5, True))

    def test_generated_files_alone_pass_only_when_not_counted(self):
        sentence = skipped(files(("context/tasks/_index.md", 0), ("context/projects/X/status.md", 0)))
        self.assertFalse(self.check(sentence, 60, True))
        self.assertTrue(self.check(sentence, 60, False))

    def test_somebodys_file_holds_unless_older_than_the_window(self):
        sentence = skipped(files(("context/tasks/_index.md", 0), ("notes.md", 20)))
        self.assertFalse(self.check(sentence, 60, False))
        self.assertFalse(self.check(sentence, 15, True))
        self.assertTrue(self.check(sentence, 15, False))

    def test_unlisted_files_hold_unless_older_than_the_window(self):
        sentence = skipped(files(("context/tasks/_index.md", 0), ("context/projects/X/status.md", 4), more=2))
        self.assertFalse(self.check(sentence, 5, False))
        self.assertTrue(self.check(sentence, 3, False))

    def test_a_git_operation_or_another_run_never_passes(self):
        self.assertFalse(self.check(skipped(f"{S.REASON_GIT_OP} (index.lock)"), 1, False))
        self.assertFalse(self.check(f"{S.SKIPPED}{S.REASON_LOCK} w tym repozytorium.", 1, False))


class Stats(SyncCase):
    def setUp(self):
        super().setUp()
        self.cfg["events"]["ledger"] = str(LEDGER)
        self.cfg["generated"].update(CFG["generated"])
        os.environ["EVENTS_WRITER"] = "alice"
        self.now = datetime.now(timezone.utc)

    def entry(self, writer: str, minutes_ago: float, result: str, co: str, station: str | None = None) -> dict:
        e = sync_entry(writer, self.now - timedelta(minutes=minutes_ago), result, station=station)
        e["co"] = co
        return e

    def transcript(self, project: str, sid: str) -> None:
        d = self.claude / "projects" / project
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{sid}.jsonl").write_text("{}\n", encoding="utf-8")

    def test_runs_reasons_windows_and_commits(self):
        here = re.sub(r"[^A-Za-z0-9]", "-", str(self.a.path.resolve()))
        self.transcript(here, "aaaa1111-0000")
        self.transcript(here + "--claude-worktrees-x", "bbbb2222-0000")
        self.transcript("C--Projects-elsewhere", "cccc3333-0000")
        write_stream(self.a.path, "s1", [
            self.entry("alice", 300, "ok", "Wypchnięto 1 naszych commitów na origin."),
            self.entry("alice", 240, "pominiety", skipped(sessions(("aaaa1111", 2)))),
            self.entry("alice", 200, "pominiety", skipped(sessions(("cccc3333", 20)),
                                                          files(("context/tasks/_index.md", 0)))),
            self.entry("alice", 100, "pominiety", skipped(f"{S.REASON_GIT_OP} (index.lock)",
                                                          sessions(("bbbb2222", 1)),
                                                          files(("notes.md", 3)))),
            self.entry("bob", 90, "pominiety", skipped(files(("context/tasks/_index.md", 0)))),
            self.entry("bob", 60, "konflikt", "Synchronizacja zatrzymana: kolizja numerów."),
            self.entry("alice", 30, "pominiety", skipped(sessions(("aaaa1111", 1))), station="inna-stacja"),
        ])
        self.a.commit("ours", **{"a.txt": "alpha 2\n"})
        report = S.stats(self.a.path, self.cfg, until=self.now + timedelta(hours=1), windows=(60, 10))
        self.assertEqual(report["runs"], 7)
        self.assertEqual(report["by_writer"], {"alice": {"ok": 1, "pominiety": 4},
                                                  "bob": {"pominiety": 1, "konflikt": 1}})
        self.assertEqual(report["by_station"]["inna-stacja"], {"pominiety": 1})
        self.assertEqual(report["skipped"], 5)
        self.assertEqual(report["reasons"], {"sessions": 4, "files": 3, "git-operation": 1})
        self.assertEqual(report["only_reason"], {"sessions": 2, "files": 1})
        self.assertEqual(report["files"], {"total": 3, "with_generated": 2, "only_generated": 2, "with_work": 1,
                                           "undetermined": 0})
        windows = {row["window_min"]: row for row in report["windows"]}
        self.assertEqual((windows[60]["with_generated"], windows[60]["without_generated"]), (0, 1))
        self.assertEqual((windows[10]["with_generated"], windows[10]["without_generated"]), (0, 2))
        # Only this station's runs say where their sessions worked; the run on another station does not count.
        self.assertEqual(report["youngest_session"], {S.PLACE_HERE: 1, S.PLACE_ELSEWHERE: 1, S.PLACE_TREE: 1})
        self.assertEqual(report["no_session_here"], 1)
        self.assertEqual(report["commits"], 2)
        self.assertIn("Pominięte: 5.", S.render_stats(report))

    def test_since_and_until_cut_the_period(self):
        write_stream(self.a.path, "s1", [
            self.entry("alice", 300, "ok", "Wypchnięto 1 naszych commitów na origin."),
            self.entry("alice", 30, "pominiety", skipped(sessions(("aaaa1111", 2)))),
        ])
        report = S.stats(self.a.path, self.cfg, since=self.now - timedelta(hours=1), until=self.now)
        self.assertEqual((report["runs"], report["skipped"]), (1, 1))


if __name__ == "__main__":
    unittest.main()
