import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from check_night_plan import check, main  # noqa: E402

NAME = "night-2026-01-02.md"
CONSENT = "„Tak, bez scalania”"


def plan(state="planned", result="—", morning=""):
    return (
        '---\ndescription: "Noc"\n---\n\n# Noc\n\n## Zgody\n\n'
        f"- PR: {CONSENT}\n\n## Zadania\n\n"
        "| ID | Zakres | Wykonawca | Fala | Stan | Wynik |\n|---|---|---|---|---|---|\n"
        f"| demo-1 | raport | sesja a | 1 | {state} | {result} |\n\n## Rano\n\n{morning}\n"
    )


class CheckTest(unittest.TestCase):
    def test_evening_plan_passes(self):
        self.assertEqual(check(plan(), "evening", NAME), [])

    def test_morning_plan_passes(self):
        self.assertEqual(check(plan("done", "PR 1", "- demo-1: gotowe"), "morning", NAME), [])

    def test_unfinished_row_fails_in_the_morning(self):
        found = check(plan("running", "PR 1", "- demo-1"), "morning", NAME)
        self.assertEqual(found, ["demo-1: still running in the morning"])

    def test_result_is_required(self):
        found = check(plan("done", "—", "- demo-1"), "morning", NAME)
        self.assertEqual(found, ["demo-1: done with no result"])

    def test_line_is_required_and_a_longer_id_is_not_it(self):
        for morning in ("", "- demo-12: ok"):
            found = check(plan("failed", "zawisła", morning), "morning", NAME)
            self.assertEqual(found, ["demo-1: no line in `## Rano`"])

    def test_bad_state(self):
        self.assertEqual(len(check(plan("gotowe"), "evening", NAME)), 1)

    def test_missing_consent(self):
        self.assertEqual(len(check(plan().replace(CONSENT, "tak"), "evening", NAME)), 1)

    def test_missing_separator_does_not_hide_a_task(self):
        text = plan("running", "—").replace("|---|---|---|---|---|---|\n", "")
        for phase in ("evening", "morning"):
            found = check(text, phase, NAME)
            self.assertEqual(found, ["`## Zadania` has no separator row under the column names"])

    def test_escaped_pipe_and_bad_name(self):
        self.assertEqual(check(plan().replace("raport", "a \\| b"), "evening", NAME), [])
        self.assertEqual(len(check(plan(), "evening", "plan.md")), 1)


class NamePatternTest(unittest.TestCase):
    """A deployment that names its plans otherwise passes its own pattern (example-department-3512)."""

    OTHER = "_nocka-{date}.md"

    def test_default_refuses_another_name(self):
        self.assertEqual(check(plan(), "evening", "_nocka-2026-01-02.md"),
                         ["file name is not night-YYYY-MM-DD.md"])

    def test_own_pattern_takes_its_name_and_refuses_the_default(self):
        self.assertEqual(check(plan(), "evening", "_nocka-2026-01-02.md", self.OTHER), [])
        self.assertEqual(check(plan(), "evening", NAME, self.OTHER),
                         ["file name is not _nocka-YYYY-MM-DD.md"])

    def test_pattern_is_literal_apart_from_the_date(self):
        self.assertEqual(len(check(plan(), "evening", "_nockaX2026-01-02.md", "_nocka.{date}.md")), 1)

    def test_pattern_without_one_date_is_refused_on_the_command_line(self):
        import io, tempfile
        from contextlib import redirect_stderr
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / NAME
            path.write_text(plan(), encoding="utf-8")
            with redirect_stderr(io.StringIO()):
                self.assertEqual(main([str(path), "--phase", "evening", "--name-pattern", "night.md"]), 2)
            self.assertEqual(main([str(path), "--phase", "evening"]), 0)


if __name__ == "__main__":
    unittest.main()
