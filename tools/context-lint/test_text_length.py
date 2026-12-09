"""Tests for text_length.py — run with `tools/py -m unittest tools/context-lint/test_text_length.py`.

The module answers two questions a wrong answer to which reads like a right one: whether a
text is over its limit, and whether it is old (unchanged since the baseline commit) or new.
Both are checked here against a throwaway git repository: an old text must stay old after the
file around it changed or moved, and a changed text must turn new — otherwise variant `a`
either blocks work on texts nobody wrote or lets a new long title through.

Git history answers "old or new" once, into the inventory of old overruns; the linter reads the
inventory. So every verdict is checked twice — as the history gives it and as the inventory
gives it after the work that followed — and once more in a shallow clone, where the history
cannot answer at all (the night run of 11.11.2026 let two long descriptions through that way).
"""

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import text_length as T  # noqa: E402

LONG = "Bardzo długi tytuł, który nie mieści się w żadnym z limitów standardu długości tekstów systemu"  # 94
LONG_DECISION = LONG + " — i jeszcze dopisek, który wypycha go ponad limit tytułu decyzji"                # over 100
TASK_LIMIT, DECISION_LIMIT, DESCRIPTION_LIMIT, ROW_LIMIT, COMMIT_LIMIT, COMMIT_MAX = 80, 100, 200, 300, 100, 200


def settings(variant="a", baseline="", enforce=True, path="/x/text_length.yaml", **limits) -> T.Settings:
    base = {"commit_title": COMMIT_LIMIT, "commit_title_max": COMMIT_MAX, "decision_title": DECISION_LIMIT, "task_title": TASK_LIMIT,
            "file_description": DESCRIPTION_LIMIT, "status_closed_row": ROW_LIMIT}
    base.update(limits)
    return T.Settings(variant, baseline, base, 60, "decisions", ("template/",), path, enforce)


def two_drives(root: str):
    """os.path.relpath as Windows has it when the repository and the temporary folder lie on two drives
    (D: and C: on a Windows station, 18.11.2026): a path inside `root` and one outside it have no relative path
    between them, and relpath raises ValueError. Patch it in with mock.patch.object(os.path, "relpath", …)."""
    real = os.path.relpath
    base = os.path.normcase(os.path.abspath(root))

    def inside(path) -> bool:
        path = os.path.normcase(os.path.abspath(path))
        return path == base or path.startswith(base + os.sep)

    def relpath(path, start=os.curdir):
        if inside(path) != inside(start):
            raise ValueError("path is on mount 'C:', start on mount 'D:'")
        return real(path, start)
    return relpath


class PureFunctionsTest(unittest.TestCase):
    def test_fit_leaves_a_short_text_and_cuts_a_long_one_within_the_limit(self):
        self.assertEqual(T.fit("krótki tytuł", 50), "krótki tytuł")
        cut = T.fit("słowo " * 40, 50)
        self.assertLessEqual(len(cut), 50)
        self.assertTrue(cut.endswith(T.ELLIPSIS))
        self.assertNotIn("  ", cut)

    def test_fit_cuts_at_a_word_when_one_is_near_the_end_and_inside_a_word_otherwise(self):
        self.assertEqual(T.fit("aaaa bbbb cccc dddd", 15), "aaaa bbbb cccc" + T.ELLIPSIS)
        self.assertEqual(T.fit("x" * 30, 10), "x" * 9 + T.ELLIPSIS)

    def test_fit_prefers_the_joint_of_a_summary_when_one_is_in_the_second_half(self):
        text = "pierwsza część wyniku; druga część wyniku; trzecia część wyniku, którą trzeba uciąć"
        cut = T.fit(text, 50, parts=("; ",))
        self.assertEqual(cut, "pierwsza część wyniku; druga część wyniku" + T.ELLIPSIS)
        self.assertLessEqual(len(cut), 50)

    def test_subject_skips_blank_and_comment_lines(self):
        self.assertEqual(T.subject_of("\n# komentarz\n\nfeat(x): efekt\n\nTreść\n"), "feat(x): efekt")
        self.assertEqual(T.subject_of("# tylko komentarz\n"), "")

    def test_a_title_up_to_the_first_limit_is_fine_up_to_the_second_a_warning_and_over_it_a_refusal(self):
        s = settings()
        self.assertIsNone(T.commit_title_problem("x" * COMMIT_LIMIT, s))
        kind, text = T.commit_title_problem("x" * (COMMIT_LIMIT + 1), s)
        self.assertEqual(kind, "warn")
        self.assertIn("101 znaków", text)
        self.assertIn("skróć poniżej 100 znaków", text)
        self.assertIn("treści commita", text)
        self.assertEqual(T.commit_title_problem("x" * COMMIT_MAX, s)[0], "warn", "the second limit itself still passes")
        kind, text = T.commit_title_problem("x" * (COMMIT_MAX + 1), s)
        self.assertEqual(kind, "refuse")
        self.assertIn("201 znaków", text)
        self.assertIn("odrzuca", text)

    def test_message_check_warns_over_the_first_limit_and_refuses_over_the_second_while_the_switch_is_on(self):
        warn_message = "feat(x): " + "y" * 120 + "\n\nTreść.\n"
        refuse_message = "feat(x): " + "y" * 220 + "\n\nTreść.\n"
        for variant in T.VARIANTS:
            code, text = T.check_message(warn_message, settings(variant, enforce=True))
            self.assertEqual(code, 0, variant)
            self.assertIn("skróć poniżej 100 znaków", text)
            self.assertEqual(T.check_message(refuse_message, settings(variant, enforce=True))[0], T.REFUSED, variant)
            for message in (warn_message, refuse_message):
                self.assertEqual(T.check_message(message, settings(variant, enforce=False)), (0, ""), variant)
        self.assertEqual(T.check_message("feat(x): krótko\n", settings("a")), (0, ""))

    def test_header_field_reads_a_string_and_ignores_a_broken_or_missing_header(self):
        self.assertEqual(T.header_field('---\ntitle: "Tytuł"\n---\nTreść', "title"), "Tytuł")
        self.assertIsNone(T.header_field("Bez nagłówka", "title"))
        self.assertIsNone(T.header_field("---\ntitle: [nie zamknięte\n---\n", "title"))
        self.assertIsNone(T.header_field("---\ntitle: 12\n---\n", "title"))

    def test_closed_rows_come_from_the_hand_written_part_only(self):
        board = textwrap.dedent("""\
            | Stan | Co |
            |---|---|
            | 🟢 | zamknięte ręcznie |
            | 🔴 | czeka na stronę |
            <!-- AUTO:START -->
            | 🟢 | w sekcji generowanej |
            <!-- AUTO:END -->
            """)
        self.assertEqual(T.closed_rows(board), ["| 🟢 | zamknięte ręcznie |"])


class SettingsTest(unittest.TestCase):
    def write(self, text):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8")
        tmp.write(textwrap.dedent(text))
        tmp.close()
        self.addCleanup(os.unlink, tmp.name)
        return tmp.name

    GOOD = """\
        variant: a
        baseline_commit: abc
        limits: {commit_title: 100, commit_title_max: 200, decision_title: 100, task_title: 80, file_description: 200, status_closed_row: 300}
        commit_title_guard: 60
        """

    def test_the_shipped_settings_load(self):
        loaded = T.read_settings()
        self.assertIn(loaded.variant, T.VARIANTS)
        self.assertGreaterEqual(loaded.limit(T.COMMIT_TITLE), loaded.guard)

    def test_a_good_file_loads(self):
        self.assertEqual(T.load_settings(self.write(self.GOOD)).limit(T.TASK_TITLE), 80)

    def test_an_unquoted_off_is_refused_not_read_as_a_variant(self):
        with self.assertRaises(T.SettingsError):
            T.load_settings(self.write(self.GOOD.replace("variant: a", "variant: off")))

    def test_a_guard_above_the_commit_limit_is_refused(self):
        with self.assertRaises(T.SettingsError):
            T.load_settings(self.write(self.GOOD.replace("commit_title_guard: 60", "commit_title_guard: 150")))

    def test_the_hook_switch_defaults_to_off_and_must_be_a_boolean(self):
        self.assertFalse(T.load_settings(self.write(self.GOOD)).enforce_commit_title)
        self.assertTrue(T.load_settings(self.write(self.GOOD + "enforce_commit_title: true\n")).enforce_commit_title)
        with self.assertRaises(T.SettingsError):
            T.load_settings(self.write(self.GOOD + "enforce_commit_title: yes please\n"))

    def test_a_refusal_limit_below_the_warning_limit_is_refused(self):
        with self.assertRaises(T.SettingsError):
            T.load_settings(self.write(self.GOOD.replace("commit_title_max: 200", "commit_title_max: 90")))

    def test_the_shipped_settings_have_the_hook_on_with_the_two_limits_of_d808(self):
        shipped = T.read_settings()
        self.assertTrue(shipped.enforce_commit_title)
        self.assertEqual((shipped.limit(T.COMMIT_TITLE), shipped.limit(T.COMMIT_TITLE_MAX)), (100, 200))

    def test_a_missing_limit_is_refused(self):
        with self.assertRaises(T.SettingsError):
            T.load_settings(self.write(self.GOOD.replace("task_title: 80, ", "")))

    def test_the_inventory_lies_beside_the_settings_unless_they_name_another(self):
        path = self.write(self.GOOD)
        self.assertEqual(T.load_settings(path).old_texts_path(), os.path.join(os.path.dirname(path), T.OLD_TEXTS_FILE))
        named = T.load_settings(self.write(self.GOOD + "old_texts: inne.txt\n"))
        self.assertEqual(os.path.basename(named.old_texts_path()), "inne.txt")
        with self.assertRaises(T.SettingsError):
            T.load_settings(self.write(self.GOOD + "old_texts: [a, b]\n"))

    @unittest.skip("(b) sprawdza spis starych tekstów naszego repozytorium; konfiguracja startowa nie ma commitu bazowego, więc spis jest pusty")
    def test_the_shipped_inventory_fits_the_shipped_settings(self):
        """The inventory in the repository is made from the baseline and limits of text_length.yaml;
        a baseline moved or a limit lowered without `old-texts generate` fails here, not in the night."""
        shipped = T.read_settings()
        loaded = T.OldTexts.load(os.path.dirname(os.path.dirname(T.HERE)), shipped)
        self.assertIsNone(loaded.error)
        self.assertTrue(loaded.entries)


class InventoryFileTest(unittest.TestCase):
    ENTRIES = {("D/decisions/b.md", T.DECISION_TITLE, "0123456789"),
               ("D/decisions/a.md", T.DECISION_TITLE, "abcdefabcd"),
               ("E/status.md", T.CLOSED_ROW, "1111111111"),
               ("E/status.md", T.CLOSED_ROW, "2222222222"),
               ("status.md", T.CLOSED_ROW, "3333333333"),
               ("E/tasks/z.md", T.TASK_TITLE, "4444444444")}

    def test_the_file_is_the_same_bytes_whatever_the_order_and_reads_back_whole(self):
        s = settings(baseline="b" * 40)
        text = T.render_old_texts(self.ENTRIES, s)
        self.assertEqual(text, T.render_old_texts(sorted(self.ENTRIES, reverse=True), s))
        entries, meta = T.parse_old_texts(text)
        self.assertEqual(entries, self.ENTRIES)
        self.assertEqual(meta["baseline_commit"], "b" * 40)
        self.assertIsNone(T._made_with_problem(meta, s))

    def test_each_folder_is_named_once_and_its_files_follow_it(self):
        lines = [l for l in T.render_old_texts(self.ENTRIES, settings()).splitlines() if not l.startswith("#")]
        self.assertEqual(lines, ["./", "r 3333333333 status.md",
                                 "D/decisions/", "d abcdefabcd a.md", "d 0123456789 b.md",
                                 "E/", "r 1111111111 status.md", "r 2222222222 status.md",
                                 "E/tasks/", "t 4444444444 z.md"])

    def test_a_line_that_is_neither_comment_folder_nor_entry_is_refused(self):
        for bad in ("D/\nx 0123456789 a.md\n", "D/\nd 0123 a.md\n", "d 0123456789 a.md\n"):
            with self.assertRaises(ValueError, msg=bad):
                T.parse_old_texts(bad)

    def test_another_baseline_or_a_lowered_limit_does_not_fit_and_a_raised_one_does(self):
        made = T.parse_old_texts(T.render_old_texts(self.ENTRIES, settings(baseline="b" * 40)))[1]
        self.assertIn("baseline", T._made_with_problem(made, settings(baseline="c" * 40)))
        self.assertIn("task_title", T._made_with_problem(made, settings(baseline="b" * 40, task_title=70)))
        self.assertIsNone(T._made_with_problem(made, settings(baseline="b" * 40, task_title=90)))
        self.assertIsNotNone(T._made_with_problem({}, settings()))


class GitRepoTest(unittest.TestCase):
    """A repository with a baseline commit; the texts in it are the old ones. The settings and the
    inventory beside them lie outside the repository, as the inventory of a clone does not move."""

    CATALOG: tuple = ()     # the files that owe a description, as the catalog tool would list them

    def setUp(self):
        T.forget()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        side = tempfile.TemporaryDirectory()
        self.side = os.path.realpath(side.name)
        self.addCleanup(side.cleanup)
        self.git("init", "-q")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args, cwd=None):
        return subprocess.run(["git", "-C", cwd or self.root, "-c", "core.hooksPath=/dev/null", *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def write(self, rel, text):
        path = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    def commit(self, message="m"):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    @staticmethod
    def task(title):
        return f'---\nid: T-1\ntitle: "{title}"\n---\nTreść\n'

    def settings(self, variant="a", baseline=None, **limits):
        return settings(variant, self.baseline if baseline is None else baseline,
                        path=os.path.join(self.side, "text_length.yaml"), **limits)

    def make_inventory(self, **limits):
        """What `old-texts generate` writes: the history's answer at this moment, kept for later."""
        s = self.settings(**limits)
        entries = T.generate_old_texts(self.root, s, T.collect(self.root, s, catalog_paths=list(self.CATALOG)))
        with open(s.old_texts_path(), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(T.render_old_texts(entries, s))
        return entries

    def context(self, variant="a", baseline=None, root=None):
        return T.Context(root or self.root, self.settings(variant, baseline))

    def texts(self, ctx, catalog=None):
        return T.collect(ctx.root, ctx.settings, catalog_paths=list(self.CATALOG if catalog is None else catalog))

    def verdicts(self, variant="a", root=None):
        """old or new per file name, as the linter sees it now: from the inventory."""
        ctx = self.context(variant, root=root)
        self.assertIsNone(ctx.old_texts.error)
        return {o.text.path.rsplit("/", 1)[-1]: o.old for o in ctx.overruns(self.texts(ctx))}

    def history(self):
        """old or new per file name, as git history says it now."""
        ctx = self.context()
        baseline = T.Baseline(self.root, self.baseline)
        return {t.path.rsplit("/", 1)[-1]: baseline.is_old(t.path, t.value, T.extractor(t.kind))
                for t in self.texts(ctx) if len(t.value) > t.limit}


class OldOrNewTest(GitRepoTest):
    def setUp(self):
        super().setUp()
        self.write("E/tasks/old.md", self.task(LONG))
        self.write("E/tasks/edited.md", self.task(LONG))
        self.write("E/tasks/moved.md", self.task(LONG))
        self.write("E/tasks/fine.md", self.task("Krótki"))
        self.baseline = self.commit("baseline")
        self.make_inventory()

    def assertBoth(self, name, old):
        """The inventory made at the baseline gives, after the work since, what the history gives."""
        self.assertEqual(self.verdicts()[name], old, f"{name} from the inventory")
        self.assertEqual(self.history()[name], old, f"{name} from the history")

    def test_untouched_texts_are_old(self):
        self.assertEqual(self.verdicts(), {"old.md": True, "edited.md": True, "moved.md": True})
        self.assertEqual(self.verdicts(), self.history())

    def test_a_text_changed_after_the_baseline_is_new_even_when_still_long(self):
        self.write("E/tasks/edited.md", self.task(LONG + " — dopisek"))
        self.assertBoth("edited.md", False)

    def test_a_file_changed_around_an_unchanged_text_keeps_the_text_old(self):
        self.write("E/tasks/edited.md", self.task(LONG).replace("Treść", "Inna treść"))
        self.assertBoth("edited.md", True)

    def test_a_file_moved_without_a_change_stays_old(self):
        os.makedirs(os.path.join(self.root, "F", "tasks"))
        self.git("mv", "E/tasks/moved.md", "F/tasks/moved.md")
        self.assertBoth("moved.md", True)

    def test_a_file_moved_and_edited_around_an_unchanged_text_keeps_the_text_old(self):
        """The one place the inventory reads more kindly than git: git sees a new file at the new
        path, the inventory the same text whose old path is empty — the text was not written anew."""
        os.makedirs(os.path.join(self.root, "F", "tasks"))
        self.git("mv", "E/tasks/moved.md", "F/tasks/moved.md")
        self.write("F/tasks/moved.md", self.task(LONG).replace("Treść", "Inna treść"))
        self.assertTrue(self.verdicts()["moved.md"])
        self.assertFalse(self.history()["moved.md"])

    def test_a_new_file_is_new_committed_staged_or_not_even_added(self):
        self.write("E/tasks/new1.md", self.task(LONG))
        self.assertBoth("new1.md", False)            # untracked
        self.git("add", "E/tasks/new1.md")
        self.assertBoth("new1.md", False)            # staged
        self.commit("later")
        self.assertBoth("new1.md", False)            # committed after the baseline

    def test_a_short_title_is_no_overrun_whatever_its_age(self):
        self.assertNotIn("fine.md", self.verdicts())

    def test_an_inventory_made_later_gives_the_history_s_verdict_of_that_moment(self):
        self.write("E/tasks/edited.md", self.task(LONG + " — dopisek"))
        self.write("E/tasks/new1.md", self.task(LONG + " — nowy"))
        os.makedirs(os.path.join(self.root, "F", "tasks"))
        self.git("mv", "E/tasks/moved.md", "F/tasks/moved.md")
        self.commit("later")
        self.make_inventory()
        self.assertEqual(self.verdicts(), self.history())
        self.assertEqual(self.verdicts(), {"old.md": True, "edited.md": False, "moved.md": True, "new1.md": False})

    def test_without_the_history_the_verdict_is_the_one_with_it(self):
        """A shallow clone, as the session in the cloud has: git cannot read the baseline commit there,
        and the inventory still gives what the station with the full history gives."""
        self.write("E/tasks/edited.md", self.task(LONG + " — dopisek"))
        self.write("E/tasks/new1.md", self.task(LONG + " — nowy"))
        self.commit("later")
        clone = os.path.join(self.side, "clone")
        subprocess.run(["git", "clone", "-q", "--depth", "1", "file://" + self.root, clone],
                       check=True, capture_output=True)
        self.assertIsNotNone(T.Baseline(clone, self.baseline).error, "the clone must not see the baseline")
        with_history = self.verdicts()
        self.assertEqual(with_history, self.history())
        self.assertEqual(self.verdicts(root=clone), with_history)
        self.assertEqual(with_history, {"old.md": True, "edited.md": False, "moved.md": True, "new1.md": False})

    def test_a_copy_of_an_old_text_into_a_new_file_is_new_while_the_original_stays(self):
        self.write("F/tasks/copy.md", self.task(LONG))
        self.assertBoth("copy.md", False)

    def test_a_missing_inventory_marks_everything_old_and_says_so_once(self):
        os.unlink(self.settings().old_texts_path())
        ctx = self.context()
        self.assertIn("missing", ctx.old_texts.error)
        self.assertTrue(all(o.old for o in ctx.overruns(self.texts(ctx))))
        found = T.lint_findings(ctx, self.texts(ctx), lambda *a: a, lambda p: True)
        errors = [f for f in found if f[0] == "ERROR"]
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0][2].endswith(T.OLD_TEXTS_FILE), errors[0][2])
        self.assertIn("old-texts generate", errors[0][3])

    def test_an_inventory_on_another_drive_than_the_repository_is_read_and_named_whole(self):
        """The hook puts the settings and the inventory into the temporary folder; on Windows that may be
        another drive than the repository, where no relative path exists to show the inventory by."""
        with mock.patch.object(os.path, "relpath", two_drives(self.root)):
            self.assertEqual(self.verdicts(), {"old.md": True, "edited.md": True, "moved.md": True})
            os.unlink(self.settings().old_texts_path())
            ctx = self.context()
            found = T.lint_findings(ctx, self.texts(ctx), lambda *a: a, lambda p: True)
        shown = self.settings().old_texts_path().replace(os.sep, "/")
        self.assertIn(f"the inventory of old overruns {shown} is missing", ctx.old_texts.error)
        self.assertEqual([f[2] for f in found if f[0] == "ERROR"], [shown])

    def test_an_inventory_of_another_baseline_is_not_used(self):
        ctx = self.context(baseline="f" * 40)
        self.assertIn("baseline", ctx.old_texts.error)
        self.assertTrue(all(o.old for o in ctx.overruns(self.texts(ctx))))

    def test_the_inventory_is_never_made_without_the_history(self):
        with self.assertRaises(OSError):
            T.generate_old_texts(self.root, self.settings(baseline="0" * 40))

    def test_the_level_follows_the_variant(self):
        for variant, old_level, new_level in (("report", "WARN", "WARN"), ("a", "WARN", "ERROR"), ("b", "ERROR", "ERROR")):
            ctx = self.context(variant)
            self.assertEqual((ctx.level(True), ctx.level(False)), (old_level, new_level), variant)


class PruneTest(GitRepoTest):
    def setUp(self):
        super().setUp()
        for name in ("keep", "short", "changed", "moved", "gone"):
            self.write(f"E/tasks/{name}.md", self.task(f"{LONG} {name}"))
        self.baseline = self.commit("baseline")
        self.make_inventory()

    def prune(self, **limits):
        ctx = T.Context(self.root, self.settings(**limits), T.OldTexts.load(self.root, self.settings()))
        return ctx.old_texts.prune(self.texts(ctx), ctx.settings), ctx

    def test_lines_whose_text_is_gone_drop_a_moved_one_follows_and_nothing_is_added(self):
        self.write("E/tasks/short.md", self.task("Krótki"))
        self.write("E/tasks/changed.md", self.task(f"{LONG} changed — inaczej"))
        os.makedirs(os.path.join(self.root, "F", "tasks"))
        self.git("mv", "E/tasks/moved.md", "F/tasks/moved.md")
        os.unlink(os.path.join(self.root, "E", "tasks", "gone.md"))
        self.write("E/tasks/new.md", self.task(f"{LONG} new"))
        before = self.verdicts()
        (kept, dropped, moved), ctx = self.prune()
        self.assertEqual(sorted(p for p, _, _ in kept), ["E/tasks/keep.md", "F/tasks/moved.md"])
        self.assertEqual(sorted(p for p, _, _ in dropped), ["E/tasks/changed.md", "E/tasks/gone.md", "E/tasks/short.md"])
        self.assertEqual([(old[0], new[0]) for old, new in moved], [("E/tasks/moved.md", "F/tasks/moved.md")])
        with open(ctx.settings.old_texts_path(), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(T.render_old_texts(kept, ctx.settings))
        self.assertEqual(self.verdicts(), before, "pruning changes no verdict")

    def test_a_text_within_a_raised_limit_drops_out(self):
        (kept, dropped, _), _ = self.prune(task_title=200)
        self.assertEqual(kept, set())
        self.assertEqual(len(dropped), 5)


class RowsAndFindingsTest(GitRepoTest):
    CATALOG = ("D/data/opis.md",)

    def board(self, *rows):
        return "# Stan\n\n| Stan | Co |\n|---|---|\n" + "".join(f"| 🟢 | {r} |\n" for r in rows)

    def setUp(self):
        super().setUp()
        self.long_row = "w" * 400
        self.write("E/status.md", self.board(self.long_row, "krótki"))
        self.write("D/decisions/stara.md", f'---\ntitle: "{LONG_DECISION}"\n---\n')
        self.write("D/data/opis.md", "---\ndescription: " + "o" * 250 + "\n---\n")
        self.baseline = self.commit("baseline")
        self.make_inventory()

    def test_an_old_row_stays_old_when_the_board_gains_a_row_and_a_new_long_row_is_new(self):
        self.write("E/status.md", self.board(self.long_row, "krótki", "n" * 400))
        ctx = self.context("a")
        self.assertEqual(ctx.row_level("E/status.md", f"| 🟢 | {self.long_row} |"), "WARN")
        self.assertEqual(ctx.row_level("E/status.md", f"| 🟢 | {'n' * 400} |"), "ERROR")

    def test_a_board_with_a_condensed_row_has_no_row_overrun(self):
        self.write("E/status.md", self.board("krótki"))
        ctx = self.context("a")
        self.assertEqual([o for o in ctx.overruns(self.texts(ctx)) if o.text.kind == T.CLOSED_ROW], [])

    def test_old_titles_and_descriptions_are_grouped_under_a_and_single_under_b(self):
        for variant, expected in (("a", 1), ("b", 1)):
            ctx = self.context(variant)
            found = T.lint_findings(ctx, self.texts(ctx),
                                    lambda level, check, path, msg: (level, check, path, msg), lambda p: True)
            titles = [f for f in found if "decision title" in f[3]]
            self.assertEqual(len(titles), expected, variant)
        ctx = self.context("a")
        found = T.lint_findings(ctx, self.texts(ctx), lambda *a: a, lambda p: True)
        self.assertEqual({f[0] for f in found}, {"WARN"})
        self.assertTrue(all("text_length.py list" in f[3] for f in found))
        ctx = self.context("b")
        found = T.lint_findings(ctx, self.texts(ctx), lambda *a: a, lambda p: True)
        self.assertEqual({f[0] for f in found}, {"ERROR"})
        self.assertEqual({f[2] for f in found}, {"D/decisions/stara.md", "D/data/opis.md"})

    def test_a_new_overrun_is_a_single_error_under_a(self):
        self.write("D/decisions/nowa.md", f'---\ntitle: "{LONG_DECISION}"\n---\n')
        ctx = self.context("a")
        found = T.lint_findings(ctx, self.texts(ctx, ()), lambda *a: a, lambda p: True)
        errors = [f for f in found if f[0] == "ERROR"]
        self.assertEqual([f[2] for f in errors], ["D/decisions/nowa.md"])

    def test_scope_leaves_out_what_lies_outside_it(self):
        ctx = self.context("b")
        found = T.lint_findings(ctx, self.texts(ctx), lambda *a: a, lambda p: p.startswith("D/data"))
        self.assertEqual([f[2] for f in found], ["D/data/opis.md"])

    def test_a_text_that_left_the_catalog_s_scope_keeps_its_line_until_it_is_shortened(self):
        ctx = self.context()
        kept, dropped, _ = ctx.old_texts.prune(self.texts(ctx, ()), ctx.settings)
        self.assertIn("D/data/opis.md", {p for p, _, _ in kept})
        self.assertEqual(dropped, [])
        self.write("D/data/opis.md", "---\ndescription: krótki opis\n---\n")
        kept, dropped, _ = ctx.old_texts.prune(self.texts(ctx, ()), ctx.settings)
        self.assertEqual([p for p, _, _ in dropped], ["D/data/opis.md"])

    def test_excluded_trees_and_generated_files_are_not_collected(self):
        self.write("template/tasks/x.md", self.task_text())
        self.write("E/tasks/_index.md", self.task_text())
        self.write("E/tasks/README.md", self.task_text())
        ctx = self.context("a")
        paths = {t.path for t in self.texts(ctx) if t.kind == T.TASK_TITLE}
        self.assertEqual(paths, set())

    @staticmethod
    def task_text():
        return f'---\nid: T-9\ntitle: "{LONG}"\n---\n'


if __name__ == "__main__":
    unittest.main()
