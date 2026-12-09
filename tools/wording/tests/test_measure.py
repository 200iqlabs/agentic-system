"""Tests for the wording measure — run with `tools/py -m unittest discover -s tools/wording/tests -q`."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "measure.py"
GLOSSARY = "schema: wording-glossary/1\nlanguage: pl\nterms:\n  - id: a\n    term: [commit, niezapisane]\n  - id: b\n    term: [push]\n"
TS = "2026-11-03T12:00:00Z"


def user(text, **extra):
    return {"type": "user", "timestamp": TS, "message": {"content": text}, **extra}


def reply(text):
    return {"type": "assistant", "timestamp": TS, "message": {"content": [{"type": "text", "text": text}]}}


class MeasureTest(unittest.TestCase):
    def run_measure(self, sessions, since="2026-11-01", until="2026-11-07"):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "g.yaml").write_text(GLOSSARY, encoding="utf-8")
            folder = tmp / "t"
            folder.mkdir()
            for i, rows in enumerate(sessions):
                (folder / f"s{i}.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            out = subprocess.run([sys.executable, str(SCRIPT), "--dir", str(folder), "--glossary", str(tmp / "g.yaml"),
                                  "--since", since, "--until", until], capture_output=True, text=True,
                                 encoding="utf-8", check=True)
        return json.loads(out.stdout)

    def test_hit_and_clean_reply(self):
        data = self.run_measure([[user("hej"), reply("Zrobiłem commit."), reply("Gotowe.")]])
        self.assertEqual(data["git-words-to-people"], {"value": 0.5, "reason": None})
        self.assertEqual(data["details"]["top_words"], [["commit", 1]])

    def test_code_and_quotes_ignored(self):
        text = "Słowo `commit`, „push” i \"commit\" oraz\n```\npush\n```\nnic więcej; commitment też nie."
        data = self.run_measure([[user("hej"), reply(text)]])
        self.assertEqual(data["git-words-to-people"]["value"], 0.0)

    def test_excluded_session(self):
        data = self.run_measure([[user("zrób commit"), reply("commit zrobiony")], [user("hej"), reply("ok")]])
        self.assertEqual(data["details"]["sessions_excluded"], 1)
        self.assertEqual(data["details"]["replies"], 1)
        self.assertEqual(data["git-words-to-people"]["value"], 0.0)

    def test_no_genuine_user_message(self):
        rows = [user("<system-reminder>x</system-reminder>"), user("tool", isMeta=True),
                {"type": "user", "timestamp": TS, "message": {"content": [{"type": "tool_result"}]}},
                reply("commit")]
        data = self.run_measure([rows])
        self.assertIsNone(data["git-words-to-people"]["value"])
        self.assertEqual(data["details"]["replies"], 0)

    def test_empty_window_is_null(self):
        data = self.run_measure([[user("hej"), reply("commit")]], since="2026-10-01", until="2026-10-02")
        self.assertIsNone(data["git-words-to-people"]["value"])
        self.assertTrue(data["git-words-to-people"]["reason"])


if __name__ == "__main__":
    unittest.main()
