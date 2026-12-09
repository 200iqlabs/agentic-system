"""Tests of counter.py — raising a rule's counter and noting the latest occurrence of its signal, as a text edit
of the store.

    tools/py -m unittest tools/rules/test_counter.py
"""

from __future__ import annotations

import importlib.util
import io
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("rules_counter", HERE / "counter.py")
counter = importlib.util.module_from_spec(spec)
sys.modules["rules_counter"] = counter
spec.loader.exec_module(counter)

TODAY = date(2026, 10, 20)

STORE = """# Magazyn reguł domu „foundation" — komentarz nagłówka zostaje.

schema: rule-store/1
home: foundation
covering_role: unsettled
last_updated: 2026-10-14
rules:

  # ── Pierwsza grupa ──

  - id: pokaz-plan-przed-zapisem
    content: >-
      Zanim cokolwiek zapiszesz w repozytorium, pokaż osobie plan zmian.
    scope: >-
      Każda sesja.
    anti_scope: unsettled
    exception_path: zapytaj
    source_signal:
      kind: operator-correction
      source: >-
        Operator 2026-09-11, w torze sprzedażowym
        (notatka pamięci stacji `plan-najpierw`)
    home: foundation
    state: accepted
    counter: 2

  - id: cytowane-zrodlo
    content: Druga reguła.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: incident
      source: "2026-10-05, dzień sprzedaży: „tak”."
    home: foundation
    state: proposed
    counter: 1

  - id: zwykle-zrodlo
    content: Trzecia reguła.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal: {kind: incident, source: test}
    home: foundation
    state: accepted
    counter: 1

  - id: z-ostatnim
    content: Czwarta reguła.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: operator-correction
      source: >-
        Pierwsze wystąpienie, 2026-09-01.
      last: >-
        Ostatnie wystąpienie,
        2026-10-01.
    home: foundation
    state: accepted
    counter: 4

  - id: wycofana
    content: Piąta reguła.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: incident
      source: "2026-09-02"
    home: foundation
    state: withdrawn
    counter: 3
    withdrawn_on: 2026-11-18
    replaced_by: [nastepczyni]

  - id: nastepczyni
    content: Szósta reguła.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: incident
      source: "2026-09-02"
    home: foundation
    state: accepted
    counter: 3
    replaces: [wycofana]

  - id: wycofana-bez-nastepcy
    content: Siódma reguła.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: incident
      source: "2026-09-03"
    home: foundation
    state: withdrawn
    counter: 1
    withdrawn_on: 2026-11-18
    replaced_by: []
    withdrawn_reason: Nikt jej nie potrzebował.
"""


class CounterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = self.tmp / "rules.yaml"
        self.path.write_text(STORE, encoding="utf-8")

    def rule(self, text, rid):
        return next(r for r in yaml.safe_load(text)["rules"] if r["id"] == rid)

    def test_a_first_repeat_writes_the_latest_occurrence_after_the_source_and_keeps_the_source(self):
        done = counter.raise_counter(self.path, "pokaz-plan-przed-zapisem",
                                     "Przegląd transkryptów stacji s, 2026-10-20, sesja abc.", today=TODAY)
        self.assertEqual((done["before"], done["after"], done["home"]), (2, 3, "foundation"))
        text = self.path.read_text(encoding="utf-8")
        rule = self.rule(text, "pokaz-plan-przed-zapisem")
        self.assertEqual(rule["counter"], 3)
        self.assertEqual(rule["source_signal"]["source"],
                         self.rule(STORE, "pokaz-plan-przed-zapisem")["source_signal"]["source"])   # the first stays
        self.assertEqual(rule["source_signal"]["last"], "Przegląd transkryptów stacji s, 2026-10-20, sesja abc.")
        self.assertIn("(notatka pamięci stacji `plan-najpierw`)\n"
                      '      last: "Przegląd transkryptów stacji s, 2026-10-20, sesja abc."\n    home: foundation', text)
        self.assertIn("# ── Pierwsza grupa ──", text)                      # comments stay
        self.assertIn("last_updated: 2026-10-20", text)
        self.assertEqual(len(text.splitlines()), len(STORE.splitlines()) + 1)
        self.assertEqual(self.rule(text, "cytowane-zrodlo"), self.rule(STORE, "cytowane-zrodlo"))

    def test_a_repeat_replaces_the_latest_occurrence_and_keeps_the_first(self):
        counter.raise_counter(self.path, "z-ostatnim", "Nowe wystąpienie, 2026-10-20.", today=TODAY)
        text = self.path.read_text(encoding="utf-8")
        rule = self.rule(text, "z-ostatnim")
        self.assertEqual(rule["counter"], 5)
        self.assertEqual(rule["source_signal"], {"kind": "operator-correction", "source": "Pierwsze wystąpienie, 2026-09-01.",
                                                 "last": "Nowe wystąpienie, 2026-10-20."})
        self.assertNotIn("Ostatnie wystąpienie", text)                     # the old latest one is replaced, not kept
        self.assertEqual(len(text.splitlines()), len(STORE.splitlines()) - 2)   # a three-line `last` became one line
        counter.raise_counter(self.path, "z-ostatnim", "Jeszcze nowsze, 2026-10-21.", today=TODAY)
        rule = self.rule(self.path.read_text(encoding="utf-8"), "z-ostatnim")
        self.assertEqual((rule["counter"], rule["source_signal"]["last"]), (6, "Jeszcze nowsze, 2026-10-21."))
        self.assertEqual(rule["source_signal"]["source"], "Pierwsze wystąpienie, 2026-09-01.")

    def test_a_latest_occurrence_is_escaped_inside_its_quotes(self):
        counter.raise_counter(self.path, "cytowane-zrodlo", 'Sesja "x" \\ y.', today=TODAY)
        rule = self.rule(self.path.read_text(encoding="utf-8"), "cytowane-zrodlo")
        self.assertEqual(rule["counter"], 2)
        self.assertEqual(rule["source_signal"]["source"], "2026-10-05, dzień sprzedaży: „tak”.")
        self.assertEqual(rule["source_signal"]["last"], 'Sesja "x" \\ y.')

    def test_a_withdrawn_rule_is_refused_and_names_its_successors(self):
        with self.assertRaises(counter.CounterError) as caught:
            counter.raise_counter(self.path, "wycofana", "Źródło.", today=TODAY)
        self.assertIn("withdrawn", str(caught.exception))
        self.assertIn("`nastepczyni`", str(caught.exception))
        with self.assertRaises(counter.CounterError) as caught:
            counter.raise_counter(self.path, "wycofana-bez-nastepcy", "Źródło.", today=TODAY)
        self.assertIn("nothing replaced it", str(caught.exception))
        self.assertEqual(self.path.read_text(encoding="utf-8"), STORE)
        done = counter.raise_counter(self.path, "nastepczyni", "Źródło.", today=TODAY)   # the successor takes it
        self.assertEqual((done["before"], done["after"]), (3, 4))

    def test_last_updated_never_goes_back(self):
        counter.raise_counter(self.path, "cytowane-zrodlo", "Źródło.", today=date(2026, 10, 1))
        self.assertIn("last_updated: 2026-10-14", self.path.read_text(encoding="utf-8"))

    def test_what_it_cannot_extend_exactly_is_refused_and_nothing_is_written(self):
        for rid, source, why in (("zwykle-zrodlo", "Źródło.", "form"), ("nie-ma-takiej", "Źródło.", "no rule"),
                                 ("pokaz-plan-przed-zapisem", "  ", "empty"),
                                 ("pokaz-plan-przed-zapisem", "a\x07b", "control")):
            with self.subTest(why=why):
                with self.assertRaises(counter.CounterError):
                    counter.raise_counter(self.path, rid, source, today=TODAY)
                self.assertEqual(self.path.read_text(encoding="utf-8"), STORE)

    def test_a_counter_that_is_not_a_whole_number_is_refused(self):
        self.path.write_text(STORE.replace("counter: 2", "counter: dwa"), encoding="utf-8")
        with self.assertRaises(counter.CounterError):
            counter.raise_counter(self.path, "pokaz-plan-przed-zapisem", "Źródło.", today=TODAY)

    def test_the_command_finds_the_store_by_its_home_and_dry_run_writes_nothing(self):
        root = self.tmp / "repo"
        root.mkdir()
        shutil.move(str(self.path), root / "rules.yaml")
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = counter.main(["--home", "foundation", "--id", "pokaz-plan-przed-zapisem", "--source", "Źródło.",
                                 "--root", str(root), "--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("foundation/pokaz-plan-przed-zapisem: counter 2 → 3", out.getvalue())
        self.assertEqual((root / "rules.yaml").read_text(encoding="utf-8"), STORE)
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(counter.main(["--home", "nie-ma", "--id", "x", "--source", "y", "--root", str(root)]), 2)
            self.assertEqual(counter.main(["--home", "foundation", "--id", "zwykle-zrodlo", "--source", "y",
                                           "--root", str(root)]), 1)
            self.assertEqual(counter.main(["--home", "foundation", "--id", "cytowane-zrodlo", "--source", "Źródło.",
                                           "--root", str(root)]), 0)
        self.assertEqual(self.rule((root / "rules.yaml").read_text(encoding="utf-8"), "cytowane-zrodlo")["counter"], 2)


ARCHIVE = """schema: rule-archive/1
home: foundation
last_updated: 2026-11-18
rules:
  - id: odrzucona
    content: Pomysł, którego osoba nie przyjęła.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: operator-correction
      source: "Pierwsze wystąpienie, 2026-09-04."
    home: foundation
    state: refused
    counter: 2

  - id: w-archiwum-wycofana
    content: Ósma reguła.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: incident
      source: "2026-09-05"
    home: foundation
    state: withdrawn
    counter: 1
    withdrawn_on: 2026-11-18
    replaced_by: [nastepczyni]
"""


class ArchiveCounterTests(unittest.TestCase):
    """A rule the store does not hold is looked up in the archive beside it (README.md, "The archive")."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / "rules.yaml").write_text(STORE, encoding="utf-8")
        self.archive = self.root / "rules.archive.yaml"
        self.archive.write_text(ARCHIVE, encoding="utf-8")

    def test_a_refused_rule_of_the_archive_has_its_counter_raised_there(self):
        done = counter.raise_counter(self.root / "rules.yaml", "odrzucona", "Wróciło, 2026-11-21.", today=TODAY)
        self.assertEqual((done["before"], done["after"], done["archived"], done["path"]), (2, 3, True, self.archive))
        rule = next(r for r in yaml.safe_load(self.archive.read_text(encoding="utf-8"))["rules"]
                    if r["id"] == "odrzucona")
        self.assertEqual((rule["counter"], rule["source_signal"]["last"]), (3, "Wróciło, 2026-11-21."))
        self.assertEqual(rule["source_signal"]["source"], "Pierwsze wystąpienie, 2026-09-04.")
        self.assertEqual((self.root / "rules.yaml").read_text(encoding="utf-8"), STORE)   # the store is untouched
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = counter.main(["--home", "foundation", "--id", "odrzucona", "--source", "Znowu, 2026-11-22.",
                                 "--root", str(self.root)])
        self.assertEqual(code, 0)
        self.assertIn("foundation/odrzucona: counter 3 → 4 · rules.archive.yaml", out.getvalue())

    def test_a_withdrawn_rule_of_the_archive_is_refused_with_its_successors(self):
        with self.assertRaises(counter.CounterError) as caught:
            counter.raise_counter(self.root / "rules.yaml", "w-archiwum-wycofana", "Źródło.", today=TODAY)
        self.assertIn("`nastepczyni`", str(caught.exception))
        self.assertEqual(self.archive.read_text(encoding="utf-8"), ARCHIVE)
        with self.assertRaises(counter.CounterError) as caught:
            counter.raise_counter(self.root / "rules.yaml", "nie-ma-nigdzie", "Źródło.", today=TODAY)
        self.assertIn("no rule `nie-ma-nigdzie`", str(caught.exception))
        done = counter.raise_counter(self.root / "rules.yaml", "nastepczyni", "Źródło.", today=TODAY)
        self.assertEqual((done["archived"], done["after"]), (False, 4))       # a rule the store holds stays there


if __name__ == "__main__":
    unittest.main()
