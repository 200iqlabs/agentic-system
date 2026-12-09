"""Tests for rules_hook_channel.py — run with `tools/py -m unittest tools/context-lint/test_rules_hook_channel.py`.

Each test builds a throwaway repository with its own `.claude/settings.json` and a stand-in
`tools/rules/view.py` that answers `--stats` with prepared numbers per home, so the numbers are
known exactly. The stand-in refuses to run without the hook's `--max-chars`: the check has to
count the way the hook cuts.
"""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rules_hook_channel as check  # noqa: E402

FAKE_VIEW = """import json, os, sys
argv = sys.argv[1:]
if "--stats" not in argv or "--max-chars" not in argv:
    sys.exit("the check must run the hook's own view, with its --max-chars, and --stats")
home = argv[argv.index("--home") + 1]
stats = json.load(open(os.path.join(os.path.dirname(__file__), "stats.json"), encoding="utf-8"))[home]
stats.update(homes=[home], limit=int(argv[argv.index("--max-chars") + 1]))
print(json.dumps(stats))
"""
HOOK = ('python "${CLAUDE_PROJECT_DIR:-.}/tools/rules/view.py" --home %s --compact '
        '--max-chars %d --root "${CLAUDE_PROJECT_DIR:-.}"')


class RulesHookChannelTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        os.makedirs(os.path.join(self.root, ".claude"))
        os.makedirs(os.path.join(self.root, "tools", "rules"))
        with open(os.path.join(self.root, "tools", "rules", "view.py"), "w", encoding="utf-8") as fh:
            fh.write(FAKE_VIEW)

    def tearDown(self):
        self.tmp.cleanup()

    def settings(self, *commands: str) -> None:
        hooks = [{"hooks": [{"type": "command", "command": c}]} for c in commands]
        with open(os.path.join(self.root, ".claude", "settings.json"), "w", encoding="utf-8") as fh:
            json.dump({"hooks": {"SessionStart": hooks}}, fh)

    def stats(self, **per_home: dict) -> None:
        """Numbers the stand-in view reports per home: rules, cut, chars, room."""
        data = {home: {"rules": s["rules"], "shown": s["rules"] - s.get("cut", 0), "cut": s.get("cut", 0),
                       "chars": s["chars"], "room": s.get("room")} for home, s in per_home.items()}
        with open(os.path.join(self.root, "tools", "rules", "stats.json"), "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    def run_check(self, *extra: str) -> tuple[int, list[list[str]]]:
        out = io.StringIO()
        with redirect_stdout(out):
            code = check.main(["--root", self.root, *extra])
        return code, [line.split("\t") for line in out.getvalue().splitlines()]

    def test_hook_started_through_the_launcher_runs_everywhere(self):
        # The real hook starts the view through `tools/py`, a shell script Windows cannot run
        # as a program; the check has to run the view with its own interpreter instead.
        self.settings('"${CLAUDE_PROJECT_DIR:-.}/tools/py" "${CLAUDE_PROJECT_DIR:-.}/tools/rules/view.py" '
                      '--home foundation --compact --max-chars 2000 --root "${CLAUDE_PROJECT_DIR:-.}"')
        self.stats(foundation={"rules": 10, "chars": 1000, "room": 9})
        self.assertEqual(self.run_check(), (0, []))

    def test_a_variable_the_hook_sets_for_the_launcher_is_not_the_program(self):
        # The start hooks set TOOLS_PY_REMEMBER for `tools/py`; the program is the word after it.
        self.settings('TOOLS_PY_REMEMBER=1 "${CLAUDE_PROJECT_DIR:-.}/tools/py" '
                      '"${CLAUDE_PROJECT_DIR:-.}/tools/rules/view.py" '
                      '--home foundation --compact --max-chars 2000 --root "${CLAUDE_PROJECT_DIR:-.}"')
        self.stats(foundation={"rules": 10, "chars": 1000, "room": 9})
        self.assertEqual(self.run_check(), (0, []))

    def test_view_within_the_margin_is_silent(self):
        self.settings(HOOK % ("foundation", 2000))
        self.stats(foundation={"rules": 10, "chars": 1799, "room": 1})
        self.assertEqual(self.run_check(), (0, []))

    def test_view_past_the_margin_warns_with_the_room_left(self):
        self.settings(HOOK % ("foundation", 2000))
        self.stats(foundation={"rules": 18, "chars": 1850, "room": 1})
        code, findings = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual([f[:3] for f in findings], [["WARN", "channel", ".claude/settings.json"]])
        self.assertIn("the rules store `foundation` (18 rules) uses 1850 of the 2000 characters", findings[0][3])
        self.assertIn("about 1 more rules", findings[0][3])

    def test_rules_cut_by_the_hook_are_a_warning_not_an_error(self):
        # Rules may go past the limit; the heartbeat reports it and the agent acts with the
        # person (04.10) — so the linter warns and does not fail.
        self.settings(HOOK % ("foundation", 2000))
        self.stats(foundation={"rules": 25, "cut": 3, "chars": 1990})
        code, findings = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual(findings[0][0], "WARN")
        self.assertIn("the rules store `foundation` leaves out 3 of its 25 rules at the 2000 characters",
                      findings[0][3])
        self.assertIn("they reach the session only as a count", findings[0][3])

    def test_rules_named_by_id_are_said_to_reach_the_session_by_id(self):
        # A hook with --index names the rules whose content did not fit: still a warning, worded so.
        self.settings((HOOK % ("foundation", 2000)) + " --index --session")
        self.stats(foundation={"rules": 25, "cut": 3, "chars": 1990})
        with open(os.path.join(self.root, "tools", "rules", "stats.json"), encoding="utf-8") as fh:
            data = json.load(fh)
        data["foundation"]["indexed"] = 3
        with open(os.path.join(self.root, "tools", "rules", "stats.json"), "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        code, findings = self.run_check()
        self.assertEqual((code, findings[0][0]), (0, "WARN"))
        self.assertIn("leaves out 3 of its 25 rules", findings[0][3])
        self.assertIn("they reach the session by id only", findings[0][3])

    def test_every_hook_is_measured_and_named_by_its_store(self):
        self.settings(HOOK % ("foundation", 2000), HOOK % ("company", 2000))
        self.stats(foundation={"rules": 25, "cut": 2, "chars": 1980}, company={"rules": 20, "chars": 1900, "room": 0})
        code, findings = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual(len(findings), 2)
        self.assertIn("`foundation` leaves out 2", findings[0][3])
        self.assertIn("`company` (20 rules) uses 1900", findings[1][3])

    def test_warn_share_comes_from_the_argument(self):
        self.settings(HOOK % ("foundation", 2000))
        self.stats(foundation={"rules": 10, "chars": 1100, "room": 8})
        code, findings = self.run_check("--warn-at", "0.5")
        self.assertEqual((code, findings[0][0]), (0, "WARN"))

    def test_hook_without_a_limit_is_reported(self):
        self.settings((HOOK % ("foundation", 2000)).replace(" --max-chars 2000", ""))
        code, findings = self.run_check()
        self.assertEqual(code, 0)
        self.assertEqual(findings[0][0], "WARN")
        self.assertIn("for foundation has no --max-chars", findings[0][3])

    def test_missing_hook_is_reported(self):
        self.settings('python "${CLAUDE_PROJECT_DIR:-.}/tools/example/start.py" hook start')
        code, findings = self.run_check()
        self.assertEqual(code, 0)
        self.assertIn("no SessionStart hook runs", findings[0][3])

    def test_unreadable_settings_stop_the_check(self):
        with open(os.path.join(self.root, ".claude", "settings.json"), "w", encoding="utf-8") as fh:
            fh.write("{ not json")
        self.assertEqual(self.run_check()[0], 2)

    def test_a_view_that_cannot_say_what_it_does_stops_the_check(self):
        self.settings(HOOK % ("foundation", 2000))  # no stats.json: the stand-in fails
        self.assertEqual(self.run_check()[0], 2)

    def test_signal_counts_the_rules_cut_across_hooks(self):
        self.settings(HOOK % ("foundation", 2000), HOOK % ("company", 3000),
                      (HOOK % ("inny", 2000)).replace(" --max-chars 2000", ""))
        self.stats(foundation={"rules": 25, "cut": 2, "chars": 1980}, company={"rules": 4, "chars": 900, "room": 9})
        out = io.StringIO()
        with redirect_stdout(out):
            code = check.main(["--root", self.root, "--signal"])
        payload = json.loads(out.getvalue())
        self.assertEqual(code, 0)
        self.assertEqual(payload["value"], 2)
        self.assertEqual(payload["items"], [{"home": "foundation", "cut": 2, "rules": 25, "chars": 1980, "limit": 2000}])
        self.assertEqual((payload["details"]["hooks"], payload["details"]["unbounded"]), (3, 1))
        self.assertIn("company 4/4 (900/3000 zn.)", payload["details"]["stores"])


if __name__ == "__main__":
    unittest.main()
