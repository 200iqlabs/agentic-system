"""Tests of sections.py — run: tools/py -m unittest tools/sections/test_sections.py"""
from __future__ import annotations

import importlib.util
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sections  # noqa: E402

DOCTRINE = """---
description: a doctrine made up for the tests
---

# Doctrine

## 8 reguł, których agent pilnuje

### 1. Przychód prowadzi

text 1

### 2. Liczba między oczy

text 2

---

## Skasowane z doktryny (sprzeczne z jedną drogą)

```
## not a heading, an example in a code block
```

## 2.1. Rzutowanie liczby na komunikat

rzutowanie

## Ton (kanał LinkedIn)

ton

## Tonacja

tonacja

## Kanon liczby przychodowej (aktualizacja 2026-09-11 — liczby ze strony v2)

kanon
"""


def lines_of(doc, a, b):
    return doc.lines[a - 1:b]


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = sections.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class Definition(unittest.TestCase):
    def setUp(self):
        self.doc = sections.parse(DOCTRINE)
        self.by = {s.title: s for s in self.doc.sections}

    def test_front_matter_is_neither_a_section_nor_text(self):
        self.assertEqual(self.doc.front_matter, (1, 3))
        self.assertIsNone(self.doc.preamble)
        self.assertEqual(self.doc.sections[0].title, "Doctrine")

    def test_a_section_keeps_its_subsections_and_skips_trailing_blank_and_separator(self):
        s = self.by["8 reguł, których agent pilnuje"]
        body = lines_of(self.doc, s.line, s.end)
        self.assertEqual(body[0], "## 8 reguł, których agent pilnuje")
        self.assertEqual(body[-1], "text 2")        # the --- and the blank lines before the next heading are left out

    def test_without_subsections_a_section_ends_before_the_next_heading(self):
        s = self.by["8 reguł, których agent pilnuje"]
        self.assertEqual(s.own_end, s.line)        # nothing of its own between it and ### 1.
        self.assertEqual(s.own_chars, len(self.doc.lines[s.line - 1]) + 1)

    def test_the_top_heading_spans_the_file(self):
        top = self.by["Doctrine"]
        self.assertEqual(top.end, len(self.doc.lines))
        self.assertEqual(top.chars, sections.chars_of(self.doc.lines, top.line, top.end))

    def test_a_heading_in_a_code_block_is_not_a_heading(self):
        self.assertNotIn("not a heading, an example in a code block", self.by)
        s = self.by["Skasowane z doktryny (sprzeczne z jedną drogą)"]
        self.assertEqual(lines_of(self.doc, s.line, s.end)[-1], "```")

    def test_chars_count_line_ends(self):
        self.assertEqual(sections.chars_of(["ab", "c"], 1, 2), 5)
        self.assertEqual(sections.chars_of(["ab"], 2, 1), 0)
        self.assertEqual(self.doc.chars, len(DOCTRINE))

    def test_crlf_is_read_as_lf(self):
        doc = sections.parse("# A\r\n\r\ntext\r\n")
        self.assertEqual(doc.lines, ["# A", "", "text"])
        self.assertEqual(doc.sections[0].end, 3)

    def test_a_byte_order_mark_does_not_hide_the_front_matter(self):
        doc = sections.parse("\ufeff---\nd: x\n---\n# A\n")
        self.assertEqual(doc.front_matter, (1, 3))


class Headings(unittest.TestCase):
    def titles(self, text):
        return [(s.level, s.title) for s in sections.parse(text).sections]

    def test_atx_forms(self):
        text = "# One\n   ## Two ##\n    ### indented code\n#hashtag\n####### seven\n### C#\n#\n"
        self.assertEqual(self.titles(text), [(1, "One"), (2, "Two"), (3, "C#"), (1, "")])

    def test_tilde_fence_and_longer_closing(self):
        text = "# A\n~~~~\n# no\n~~~\n# still no\n~~~~~\n# B\n"
        self.assertEqual(self.titles(text), [(1, "A"), (1, "B")])

    def test_inline_triple_backticks_open_no_fence(self):
        text = "# A\n```x``` inline\n# B\n"
        self.assertEqual(self.titles(text), [(1, "A"), (1, "B")])

    def test_unclosed_front_matter_is_not_front_matter(self):
        doc = sections.parse("---\ntitle: x\n# A\n")
        self.assertIsNone(doc.front_matter)
        self.assertEqual(doc.preamble.start, 2)

    def test_level_skip_keeps_the_definition(self):
        doc = sections.parse("# A\n\n### deep\n\ntext\n\n# B\n")
        a, deep, b = doc.sections
        self.assertEqual((a.end, deep.end, b.line), (5, 5, 7))


class Parser(unittest.TestCase):
    """The five CommonMark rules the parser functions hold for every tool that loads them —
    the heading tree, the context linter, the scripts outside the template — and the cases
    where the copies those tools used to keep read a line differently."""

    def fenced(self, text):
        return sections.fenced_lines(text.split("\n"))

    # 1. the length of the fence's run
    def test_a_run_shorter_than_the_opening_one_does_not_close_the_block(self):
        self.assertEqual(self.fenced("````\n```\n## x\n```\n````\nafter"),
                         [True, True, True, True, True, False])
        self.assertTrue(sections.closes_fence("`````", ("`", 4)), "a longer run closes")
        self.assertFalse(sections.closes_fence("```", ("`", 4)))

    def test_two_characters_are_no_fence(self):
        self.assertIsNone(sections.fence_run("``"))
        self.assertIsNone(sections.fence_run("~~ x"))
        self.assertEqual(sections.fence_run("~~~~ yaml"), ("~", 4, "yaml"))

    def test_a_block_that_never_closes_runs_to_the_last_line(self):
        self.assertEqual(self.fenced("text\n```\n## x\n"), [False, True, True, True])

    # 2. the fence's character
    def test_a_run_of_the_other_character_does_not_close_the_block(self):
        self.assertEqual(self.fenced("```\n~~~\n## x\n```\nafter"), [True, True, True, True, False])
        self.assertEqual(self.fenced("~~~\n```\n## x\n~~~\nafter"), [True, True, True, True, False])

    # 3. a backtick in the info string of a backtick fence
    def test_a_backtick_fence_carries_no_backtick_in_its_info_string(self):
        self.assertIsNone(sections.fence_run("``` `## Recent Changes` is what an index must not carry"))
        self.assertEqual(self.fenced("``` `x` inline\n## Heading"), [False, False])
        self.assertEqual(sections.fence_run("~~~ `x`"), ("~", 3, "`x`"), "a tilde fence has no such rule")

    def test_a_fence_with_an_info_string_does_not_close_the_block(self):
        self.assertFalse(sections.closes_fence("```python", ("`", 3)))
        self.assertTrue(sections.closes_fence("```  ", ("`", 3)), "trailing whitespace is no info string")

    # 4. the indentation and the level of an ATX heading, and the indentation of a fence
    def test_three_spaces_of_indentation_at_most(self):
        self.assertEqual(sections.atx_heading("   ## Two"), (2, "Two"))
        self.assertIsNone(sections.atx_heading("    ## indented code"))
        self.assertIsNone(sections.atx_heading("\t## indented code"))
        self.assertEqual(sections.fence_run("   ```"), ("`", 3, ""))
        self.assertIsNone(sections.fence_run("    ```"))

    def test_the_level_runs_from_one_to_six_and_needs_a_space_after_it(self):
        self.assertEqual(sections.atx_heading("###### Six"), (6, "Six"))
        self.assertIsNone(sections.atx_heading("####### Seven"))
        self.assertIsNone(sections.atx_heading("#hashtag"))
        self.assertEqual(sections.atx_heading("#\tTab"), (1, "Tab"))
        self.assertEqual(sections.atx_heading("#"), (1, ""))

    # 5. the closing run of hashes
    def test_a_closing_run_after_whitespace_is_not_part_of_the_title(self):
        self.assertEqual(sections.atx_heading("## Wpisy ##"), (2, "Wpisy"))
        self.assertEqual(sections.atx_heading("## Wpisy #####   "), (2, "Wpisy"))
        self.assertEqual(sections.atx_heading("# C#"), (1, "C#"))
        self.assertEqual(sections.atx_heading("## a ## b"), (2, "a ## b"))

    # Where the copies in the linter and the pull read a line otherwise, CommonMark decides.
    def test_a_closing_run_right_after_the_opening_one_leaves_no_title(self):
        # the copies kept "###" as the title
        self.assertEqual(sections.atx_heading("### ###"), (3, ""))

    def test_a_tab_before_the_hashes_or_a_closing_fence_is_four_columns(self):
        # the copies took " \t## x" for a heading; this module's own copy closed a block on "\t```"
        self.assertIsNone(sections.atx_heading(" \t## x"))
        self.assertFalse(sections.closes_fence("\t```", ("`", 3)))
        self.assertEqual(self.fenced("```\n\t```\n## x\n```\nafter"), [True, True, True, True, False])

    def test_only_a_space_or_a_tab_is_whitespace_around_the_hashes(self):
        # the copies stripped any Unicode whitespace, a no-break space among it
        self.assertIsNone(sections.atx_heading(" ## x"))
        self.assertEqual(sections.atx_heading("## x ##"), (2, "x ##"))

    def test_the_tree_reads_headings_with_the_same_functions(self):
        text = "# A\n```\n\t```\n# not\n```\n### ###\n## Wpisy ##\n"
        self.assertEqual([(s.level, s.title) for s in sections.parse(text).sections],
                         [(1, "A"), (3, ""), (2, "Wpisy")])


class LoadedByPath(unittest.TestCase):
    """Tools outside the template load this file by its path; loading it must cost them
    nothing they did not ask for."""

    def test_loading_runs_no_process_reads_no_tree_and_looks_for_no_root(self):
        path = Path(sections.__file__).resolve()
        spec = importlib.util.spec_from_file_location("sections_loaded_by_path", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module          # dataclasses look their module up by name
        refuse = mock.Mock(side_effect=AssertionError("called while the module loads"))
        try:
            with mock.patch("subprocess.run", refuse), mock.patch("subprocess.Popen", refuse), \
                    mock.patch("os.walk", refuse), mock.patch("os.getcwd", refuse), \
                    mock.patch("pathlib.Path.read_text", refuse), mock.patch("pathlib.Path.exists", refuse), \
                    mock.patch("pathlib.Path.is_dir", refuse), mock.patch("pathlib.Path.is_file", refuse):
                spec.loader.exec_module(module)
        finally:
            sys.modules.pop(spec.name, None)
        refuse.assert_not_called()
        for name in ("fence_run", "closes_fence", "fenced_lines", "atx_heading"):
            self.assertTrue(callable(getattr(module, name)), name)


class Parts(unittest.TestCase):
    def test_two_or_more_parts_are_listed(self):
        doc = sections.parse("# Notes\n\none\n\n---\n\ntwo\nmore\n\n---\n\nthree\n\n---\n\n# Next\n")
        notes = doc.sections[0]
        self.assertEqual([(p.start, p.end) for p in notes.parts], [(3, 3), (7, 8), (12, 12)])
        self.assertEqual(notes.parts[1].chars, len("two\nmore\n"))

    def test_one_part_is_just_the_heading_text(self):
        doc = sections.parse("# Notes\n\none\n\n---\n\n# Next\n")
        self.assertEqual(doc.sections[0].parts, [])

    def test_parts_stop_at_a_subsection(self):
        doc = sections.parse("# A\n\none\n\n---\n\ntwo\n\n## A1\n\nx\n\n---\n\ny\n")
        a, a1 = doc.sections
        self.assertEqual([(p.start, p.end) for p in a.parts], [(3, 3), (7, 7)])
        self.assertEqual([(p.start, p.end) for p in a1.parts], [(11, 11), (15, 15)])

    def test_text_before_the_first_heading_and_its_parts(self):
        doc = sections.parse("---\nd: x\n---\n\nintro\n\n---\n\nmore\n\n# A\n")
        self.assertEqual((doc.preamble.start, doc.preamble.end), (5, 9))
        self.assertEqual([(p.start, p.end) for p in doc.preamble_parts], [(5, 5), (9, 9)])


class Find(unittest.TestCase):
    def setUp(self):
        self.doc = sections.parse(DOCTRINE)

    def one(self, name):
        hits = sections.find(self.doc, name)
        self.assertEqual(len(hits), 1, f"{name!r} → {[h.title for h in hits]}")
        return hits[0].title

    def test_name_without_diacritics(self):
        self.assertEqual(self.one("8 regul, ktorych agent pilnuje"), "8 reguł, których agent pilnuje")

    def test_name_without_the_numbering(self):
        self.assertEqual(self.one("Rzutowanie liczby na komunikat"), "2.1. Rzutowanie liczby na komunikat")
        self.assertEqual(self.one("Przychód prowadzi"), "1. Przychód prowadzi")

    def test_shorter_name_stops_at_a_word_end(self):
        self.assertEqual(self.one("Ton"), "Ton (kanał LinkedIn)")
        self.assertEqual(self.one("Skasowane z doktryny"), "Skasowane z doktryny (sprzeczne z jedną drogą)")
        doc = sections.parse("# Guardraile(lista)\n\n# Zasady: krótko\n\n# Cel, zakres\n")
        for name, line in (("Guardraile", 1), ("Zasady", 3), ("Cel", 5)):
            self.assertEqual([s.line for s in sections.find(doc, name)], [line], name)

    def test_ellipsis(self):
        self.assertEqual(self.one("Kanon liczby przychodowej (aktualizacja 2026-09-11..."),
                         "Kanon liczby przychodowej (aktualizacja 2026-09-11 — liczby ze strony v2)")
        self.assertEqual(self.one("Tonac…"), "Tonacja")

    def test_a_line_pasted_from_the_tree_and_quotes(self):
        self.assertEqual(self.one("## Tonacja"), "Tonacja")
        self.assertEqual(self.one("„Tonacja”"), "Tonacja")
        self.assertEqual(self.one("`Tonacja`"), "Tonacja")

    def test_a_quote_that_belongs_to_the_title_is_kept(self):
        doc = sections.parse('# A\n\n## Ścieżka „duże konto" — kiedy cold jest błędem\n\n## Ścieżka\n')
        self.assertEqual([s.line for s in sections.find(doc, "Ścieżka «duże konto»")], [3])
        self.assertEqual([s.line for s in sections.find(doc, "„Ścieżka”")], [5])

    def test_the_exact_title_wins_over_a_longer_one(self):
        doc = sections.parse("# Ton\n\n# Ton (kanał LinkedIn)\n")
        self.assertEqual([s.line for s in sections.find(doc, "ton")], [1])

    def test_no_match_and_ambiguous(self):
        self.assertEqual(sections.find(self.doc, "Sekcja, której nie ma"), [])
        self.assertEqual(sections.find(self.doc, "   "), [])
        doc = sections.parse("# A\n\n## Ton (mail)\n\n## Ton (LinkedIn)\n")
        self.assertEqual([s.line for s in sections.find(doc, "Ton")], [3, 5])


REPORT = """# Raport

## Sprzedaż

### Podsumowanie

s

## Marketing

### Kanały

#### Podsumowanie

k

### Podsumowanie

m

## Notatki

### Notatki

n
"""


class Paths(unittest.TestCase):
    """A title may repeat under different headings; the path — the titles above and its own —
    is what a section is picked by when the title alone does not settle it."""

    def setUp(self):
        self.doc = sections.parse(REPORT)

    def lines(self, name, doc=None):
        return [s.line for s in sections.find(doc or self.doc, name)]

    def test_parents_and_paths(self):
        up = sections.parents(self.doc)
        by_line = {s.line: s for s in self.doc.sections}
        self.assertIsNone(up[1])
        self.assertEqual(up[13].title, "Kanały")
        self.assertEqual(up[17].title, "Marketing")
        self.assertEqual(sections.path_text(self.doc, by_line[13]), "Raport → Marketing → Kanały → Podsumowanie")
        self.assertEqual([s.line for s in sections.path(self.doc, by_line[5])], [1, 3, 5])
        level_skip = sections.parse("# A\n\n### B\n\n## C\n")
        self.assertEqual([p.title for p in sections.parents(level_skip).values() if p], ["A", "A"])

    def test_a_repeated_title_alone_picks_nothing(self):
        self.assertEqual(self.lines("Podsumowanie"), [5, 13, 17])

    def test_a_path_picks_the_section_under_the_heading_it_names(self):
        self.assertEqual(self.lines("Sprzedaż → Podsumowanie"), [5])
        self.assertEqual(self.lines("Kanały → Podsumowanie"), [13])
        self.assertEqual(self.lines("Raport → Sprzedaż → Podsumowanie"), [5])

    def test_each_title_of_a_path_is_matched_like_a_name(self):
        self.assertEqual(self.lines("sprzedaz → podsumowanie"), [5])
        self.assertEqual(self.lines("„Sprzedaż” → „Podsumowanie”"), [5])
        self.assertEqual(self.lines("## Sprzedaż→### Podsu…"), [5])
        self.assertEqual(self.lines("→ *Raport* → *Sprzedaż* → *Podsumowanie*"), [5])   # pasted from a reference

    def test_a_path_that_fits_several_sections_picks_none(self):
        # Marketing holds two: its own subsection and Kanały's.
        self.assertEqual(self.lines("Marketing → Podsumowanie"), [13, 17])

    def test_the_whole_path_picks_its_section(self):
        self.assertEqual(self.lines("Raport → Marketing → Podsumowanie"), [17])
        self.assertEqual(self.lines("Raport → Notatki"), [21])
        self.assertEqual(self.lines("Raport → Notatki → Notatki"), [23])
        self.assertEqual(self.lines("Notatki"), [21, 23])
        doc = sections.parse("# A\n\n## Notatki\n\n# B\n\n## A\n")
        self.assertEqual(self.lines("A", doc), [1])
        self.assertEqual(self.lines("B → A", doc), [7])

    def test_every_path_a_refusal_lists_picks_its_section(self):
        up = sections.parents(self.doc)
        for s in self.doc.sections:
            with self.subTest(line=s.line):
                self.assertEqual(self.lines(sections.path_text(self.doc, s, up)), [s.line])

    def test_a_title_that_holds_an_arrow(self):
        doc = sections.parse("# Przejścia\n\n## Acme (JDG) → Beta (PSA)\n\n# Inne\n\n## Acme (JDG) → Beta (PSA)\n")
        self.assertEqual(self.lines("Acme (JDG) → Beta (PSA)", doc), [3, 7])
        self.assertEqual(self.lines("Przejścia → Acme (JDG) → Beta (PSA)", doc), [3])
        self.assertEqual(self.lines("Inne → Acme (JDG) → Beta (PSA)", doc), [7])

    def test_no_title_runs_on_past_an_ellipsis(self):
        doc = sections.parse("# Kanon liczby\n\n## Podsumowanie\n\n# Kanon tonu\n\n## Ton\n")
        self.assertEqual(self.lines("Kanon… → Podsumowanie", doc), [3])

    def test_a_path_that_lands_nowhere(self):
        self.assertEqual(self.lines("Sprzedaż → Kanały"), [])
        self.assertEqual(self.lines("Sprzedaż →  → Podsumowanie"), [])
        self.assertEqual(self.lines(" → "), [])


class Check(unittest.TestCase):
    def codes(self, text):
        return [(f.line, f.code) for f in sections.check(sections.parse(text))]

    def test_a_file_that_keeps_the_standard(self):
        self.assertEqual(self.codes(DOCTRINE), [])
        self.assertEqual(self.codes(""), [])
        self.assertEqual(self.codes("---\nd: x\n---\n"), [])

    def test_no_heading(self):
        self.assertEqual(self.codes("just text\n\n---\n\nmore\n"), [(1, "no-heading")])

    def test_text_before_the_first_heading(self):
        self.assertEqual(self.codes("---\nd: x\n---\n\nintro\n\n# A\n"), [(5, "text-before-heading")])

    def test_a_separator_alone_before_the_first_heading_is_no_text(self):
        self.assertEqual(self.codes("---\nd: x\n---\n\n---\n\n# A\n"), [])

    def test_duplicate_title_folded(self):
        self.assertEqual(self.codes("# A\n\n## Notatki\n\n## **notatki**\n\n## Notatki 2\n"), [(5, "duplicate-title")])
        f = sections.check(sections.parse("# A\n## B\n## B\n"))[0]
        self.assertIn('line 2 under "A" (line 1)', f.message)
        self.assertIn('the path "A → B"', f.message)
        f = sections.check(sections.parse("# A\n\n# A\n"))[0]
        self.assertIn("line 1 at the top of the file", f.message)

    def test_a_title_repeated_under_different_parents_is_no_finding(self):
        self.assertEqual(self.codes(REPORT), [])
        self.assertEqual(self.codes("# A\n\n## Notatki\n\n### notatki\n"), [])

    def test_a_title_repeated_under_one_parent_is_a_finding_whatever_lies_between(self):
        found = self.codes("# Raport\n\n## Sprzedaż\n\n### Podsumowanie\n\n### Dane\n\n#### Podsumowanie\n\n### Podsumowanie\n")
        self.assertEqual(found, [(11, "duplicate-title")])
        level_skip = "# A\n\n### B\n\n## C\n\n## B\n"   # B under A twice, at two levels: one path
        self.assertEqual(self.codes(level_skip), [(7, "duplicate-title")])

    def test_heading_without_title(self):
        self.assertEqual(self.codes("# A\n\n##\n"), [(3, "heading-without-title")])

    def test_underline_heading(self):
        self.assertEqual(self.codes("# A\n\nsome text\n---\n"), [(4, "underline-heading")])
        self.assertEqual(self.codes("# A\n\nline one\nline two\n===\n"), [(5, "underline-heading")])
        self.assertEqual(self.codes("# A\n\n**Label:** text\n---\n"), [(4, "underline-heading")])

    def test_a_separator_that_markdown_reads_as_a_separator(self):
        for block in ("- item\n---", "- item\nlazy line\n---", "1. item\n---", "> quote\n---", "| a | b |\n|---|---|\n| 1 | 2 |\n---",
                      "<!-- AUTO:END -->\n---", "## H\n---", "text\n\n---", "```\ncode\n```\n---"):
            with self.subTest(block=block):
                self.assertEqual(self.codes(f"# A\n\n{block}\n"), [])

    def test_findings_come_in_line_order(self):
        found = self.codes("intro\n\n# A\n\ntext\n---\n\n# A\n")
        self.assertEqual(found, [(1, "text-before-heading"), (6, "underline-heading"), (8, "duplicate-title")])


class CommandLine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.file = self.root / "doctrine.md"
        self.file.write_text(DOCTRINE, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_tree(self):
        code, out, _ = run("tree", str(self.file))
        self.assertEqual(code, 0)
        rows = out.splitlines()
        doc = sections.parse(DOCTRINE)
        self.assertEqual(rows[0], f"{self.file}: {len(doc.lines)} lines, {doc.chars} chars, {len(doc.sections)} headings")
        self.assertEqual(rows[1].split(), ["1-3", str(sections.chars_of(doc.lines, 1, 3)), "(front", "matter)"])
        top = doc.sections[0]
        self.assertEqual(rows[2].split(), [f"{top.line}-{top.end}", str(top.chars), "#", "Doctrine"])
        self.assertTrue(rows[3].endswith("  ## 8 reguł, których agent pilnuje"))
        self.assertTrue(rows[4].endswith("    ### 1. Przychód prowadzi"))

    def test_tree_own_and_parts(self):
        self.file.write_text("# Notes\n\none\n\n---\n\ntwo\n\n## Sub\n\nx\n", encoding="utf-8")
        _, out, _ = run("tree", str(self.file), "--own")
        rows = [r.split() for r in out.splitlines()[1:]]
        self.assertEqual(rows, [["1-7", str(len("# Notes\n\none\n\n---\n\ntwo\n")), "#", "Notes"],
                                ["3-3", "4", "---", "part", "1"], ["7-7", "4", "---", "part", "2"],
                                ["9-11", str(len("## Sub\n\nx\n")), "##", "Sub"]])
        self.assertIn("(ranges without subsections)", out.splitlines()[0])

    def test_tree_of_a_missing_or_undecodable_file(self):
        code, out, err = run("tree", str(self.root / "none.md"))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("no such file", err)
        bad = self.root / "bad.md"
        bad.write_bytes(b"# A\n\xff\xfe\n")
        self.assertEqual(run("tree", str(bad))[0], 2)

    def test_section(self):
        code, out, _ = run("section", str(self.file), "8 regul, ktorych agent pilnuje", "Tonacja")
        self.assertEqual(code, 0)
        s = sections.find(sections.parse(DOCTRINE), "Tonacja")[0]
        first, second = out.splitlines()
        self.assertTrue(first.endswith(": ## 8 reguł, których agent pilnuje"))
        self.assertEqual(second, f"lines {s.line}-{s.end} (offset {s.line}, limit {s.end - s.line + 1}), {s.chars} chars: ## Tonacja")

    def test_section_not_found_or_ambiguous(self):
        code, out, err = run("section", str(self.file), "Tonacja", "Brak")
        self.assertEqual(code, 1)
        self.assertIn("## Tonacja", out)
        self.assertIn('matches "Brak"', err)
        self.file.write_text("# A\n\n## Ton (mail)\n\n## Ton (LinkedIn)\n", encoding="utf-8")
        code, out, err = run("section", str(self.file), "Ton")
        self.assertEqual((code, out), (1, ""))
        self.assertIn('name one by its path: "A → Ton (mail)" (lines 3-3); "A → Ton (LinkedIn)" (lines 5-5)', err)
        self.assertNotIn("share one path", err)

    def test_section_by_path(self):
        self.file.write_text(REPORT, encoding="utf-8")
        code, out, err = run("section", str(self.file), "Podsumowanie")
        self.assertEqual((code, out), (1, ""))
        self.assertIn('"Raport → Sprzedaż → Podsumowanie" (lines 5-7); '
                      '"Raport → Marketing → Kanały → Podsumowanie" (lines 13-15); '
                      '"Raport → Marketing → Podsumowanie" (lines 17-19)', err)
        code, out, _ = run("section", str(self.file), "Raport → Marketing → Podsumowanie", "Notatki → Notatki")
        self.assertEqual(code, 0)
        self.assertEqual([row.split(" ")[1] for row in out.splitlines()], ["17-19", "23-25"])

    def test_two_sections_with_one_path_are_named_in_the_refusal(self):
        self.file.write_text("# A\n\n## B\n\n## B\n", encoding="utf-8")
        code, _, err = run("section", str(self.file), "A → B")
        self.assertEqual(code, 1)
        self.assertIn('"A → B" (lines 3-3); "A → B" (lines 5-5) — two of them share one path', err)

    def test_check_file_and_summary(self):
        self.assertEqual(run("check", str(self.file))[0], 0)
        bad = self.root / "bad.md"
        bad.write_text("intro\n\n# A\n\n# A\n", encoding="utf-8")
        code, out, _ = run("check", str(bad))
        self.assertEqual(code, 1)
        self.assertIn(f"{bad}:1: text-before-heading — ", out)
        self.assertIn(f"{bad}:5: duplicate-title — ", out)
        code, out, _ = run("check", "--summary", str(self.root))
        self.assertEqual(code, 1)
        self.assertNotIn("—", out)
        self.assertIn("checked 2 Markdown files: 1 with findings, 2 findings", out)
        self.assertIn("text-before-heading    1", out)

    def test_check_missing_path(self):
        code, _, err = run("check", str(self.root / "none"))
        self.assertEqual(code, 2)
        self.assertIn("no such file or directory", err)


@unittest.skipIf(shutil.which("git") is None, "git is not installed")
class DirectoryInARepository(unittest.TestCase):
    def test_ignored_files_are_left_out_and_untracked_ones_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            (root / ".gitignore").write_text("state/\n", encoding="utf-8")
            (root / "state").mkdir()
            (root / "state" / "cache.md").write_text("no heading\n", encoding="utf-8")
            (root / "docs").mkdir()
            (root / "docs" / "a.md").write_text("# A\n", encoding="utf-8")
            (root / "docs" / "b.MD").write_text("# B\n", encoding="utf-8")
            (root / "docs" / "c.txt").write_text("x\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "docs/a.md"], check=True)
            found = sorted(p.relative_to(root).as_posix() for p in sections.markdown_files(root))
            self.assertEqual(found, ["docs/a.md", "docs/b.MD"])
            inside = sorted(p.as_posix() for p in sections.markdown_files(root / "docs"))
            self.assertEqual(inside, [(root / "docs" / "a.md").as_posix(), (root / "docs" / "b.MD").as_posix()])

    def test_outside_a_repository_hidden_directories_are_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".hidden").mkdir()
            (root / ".hidden" / "x.md").write_text("# X\n", encoding="utf-8")
            (root / "y.md").write_text("# Y\n", encoding="utf-8")
            probe = subprocess.run(["git", "-C", str(root), "rev-parse"], capture_output=True)
            if probe.returncode == 0:
                self.skipTest("the temporary directory lies inside a git repository")
            self.assertEqual([p.name for p in sections.markdown_files(root)], ["y.md"])


if __name__ == "__main__":
    unittest.main()
