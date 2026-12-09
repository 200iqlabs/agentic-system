"""Tests of migrate_shape.py — run with `tools/py -m unittest tools/rules/test_migrate_shape.py`.

Each test builds a throwaway git repository with a store whose history it writes commit by commit, because the script
tells a source's occurrences and a refused record's past apart by git."""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("migrate_shape_under_test", HERE / "migrate_shape.py")
ms = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ms
spec.loader.exec_module(ms)

TODAY = date(2026, 11, 23)

HEAD = """schema: rule-store/1
home: foundation
covering_role: unsettled
last_updated: 2026-11-01
rules:
"""


def record(rid, *, source_lines, state="accepted", count=1, exception=None):
    exception = exception or [
        "Nie wiesz, co zrobić: zapytaj użytkownika. Nowy przypadek zapisz jako nową regułę."]
    lines = [f"  - id: {rid}", "    content: >-", f"      Treść reguły {rid}.", "    scope: >-",
             "      Każda sesja.", "    anti_scope: >-", "      Nic.", "    exception_path: >-"]
    lines += [f"      {x}" for x in exception]
    lines += ["    source_signal:", "      kind: incident", "      source: >-"]
    lines += [f"        {x}" for x in source_lines]
    lines += ["    home: foundation", f"    state: {state}", f"    counter: {count}", ""]
    return "\n".join(lines)


class Repo:
    def __init__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="migrate-shape-"))
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "Test")
        self.git("config", "core.autocrlf", "false")
        self.n = 0

    def git(self, *args):
        day = f"2026-10-{10 + getattr(self, 'n', 0):02d}T10:00:00+00:00"
        return subprocess.run(["git", "-C", str(self.dir), *args], check=True, capture_output=True,
                              env={**os.environ, "GIT_COMMITTER_DATE": day, "GIT_AUTHOR_DATE": day})

    def commit(self, text, message="change", path="rules.yaml"):
        self.n += 1
        (self.dir / path).parent.mkdir(parents=True, exist_ok=True)
        (self.dir / path).write_bytes(text.encode("utf-8"))
        self.git("add", path)
        self.git("commit", "-q", "-m", message)

    def read(self, path="rules.yaml"):
        return (self.dir / path).read_bytes().decode("utf-8")

    def run(self, *args):
        return ms.main(["--root", str(self.dir), "--today", TODAY.isoformat(), *args])

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class FormulaTests(unittest.TestCase):
    def test_whole_sentence_goes(self):
        self.assertEqual(ms.stripped_exception_path("Zapytaj. Nowy przypadek zapisz jako nową regułę."),
                         ("Zapytaj.", "sentence"))
        self.assertEqual(ms.stripped_exception_path(
            "Zapytaj. Przypadek, którego drabina nie rozstrzyga, zapisz jako nową regułę."), ("Zapytaj.", "sentence"))

    def test_last_clause_goes_and_the_sentence_ends(self):
        self.assertEqual(ms.stripped_exception_path("Zgłoś twórcom systemu; wniosek zapisz jako nową regułę."),
                         ("Zgłoś twórcom systemu.", "clause"))
        self.assertEqual(ms.stripped_exception_path("Brak zgłoś twórcom systemu; zapisz jako nową regułę."),
                         ("Brak zgłoś twórcom systemu.", "clause"))

    def test_joined_action_stays(self):
        self.assertEqual(ms.stripped_exception_path(
            "Zapytaj. Przypadek, którego reguła nie zna, zgłoś twórcom systemu i zapisz jako nową regułę."),
            ("Zapytaj. Przypadek, którego reguła nie zna, zgłoś twórcom systemu.", "joined"))

    def test_an_ending_with_a_case_of_its_own_is_left_for_a_person(self):
        self.assertIsNone(ms.stripped_exception_path("Zapytaj; nowy rodzaj kodu zapisz jako nową regułę."))
        self.assertIsNone(ms.stripped_exception_path("Zapytaj i zapisz odpowiedź jako nową regułę."))

    def test_a_formula_that_is_the_whole_path_is_left_for_a_person(self):
        self.assertIsNone(ms.stripped_exception_path("Nowy przypadek zapisz jako nową regułę."))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()

    def tearDown(self):
        self.repo.close()

    def build_history(self, extra="", refused=True):
        first = ["2026-09-01: pierwsze wystąpienie, opisane w kilku", "liniach zawiniętych ręcznie."]
        a = record("regula-a", source_lines=first, count=3,
                   exception=["Zapytaj użytkownika, gdy nie wiesz,", "co zrobić. Nowy przypadek zapisz jako nową",
                              "regułę."])
        b = record("regula-b", source_lines=["2026-09-02: propozycja."], state="proposed")
        self.repo.commit(HEAD + a + b + extra, "add rules")
        a2 = record("regula-a", source_lines=first + ["Przegląd transkryptów, 2026-10-05, sesja x: drugie wystąpienie."],
                    count=3, exception=["Zapytaj użytkownika, gdy nie wiesz,",
                                        "co zrobić. Nowy przypadek zapisz jako nową", "regułę."])
        self.repo.commit(HEAD + a2 + b + extra, "counter a")
        a3 = record("regula-a", source_lines=first + [
            "Przegląd transkryptów, 2026-10-05, sesja x: drugie wystąpienie.",
            "Przegląd transkryptów, 2026-10-07, sesja y: trzecie wystąpienie."], count=3,
            exception=["Zapytaj użytkownika, gdy nie wiesz,", "co zrobić. Nowy przypadek zapisz jako nową", "regułę."])
        if refused:
            b = b.replace("state: proposed", "state: refused")
        self.repo.commit(HEAD + a3 + b + extra, "refuse b")

    def plan(self, decisions=None):
        return ms.plan_store(self.repo.dir, self.repo.dir / "rules.yaml", decisions or {}, TODAY)

    def test_dry_run_shortens_the_source_and_removes_the_formula(self):
        self.build_history()
        before = self.repo.read()
        self.assertEqual(self.repo.run(), 0)
        self.assertEqual(self.repo.read(), before, "a dry run writes nothing")
        plan = self.plan()
        rec = {r["id"]: r for r in yaml.safe_load(plan.new_text)["rules"]}["regula-a"]
        self.assertEqual(rec["source_signal"]["source"],
                         "2026-09-01: pierwsze wystąpienie, opisane w kilku liniach zawiniętych ręcznie.")
        self.assertEqual(rec["source_signal"]["last"], "Przegląd transkryptów, 2026-10-07, sesja y: trzecie wystąpienie.")
        self.assertEqual(rec["exception_path"], "Zapytaj użytkownika, gdy nie wiesz, co zrobić.")
        self.assertEqual(rec["counter"], 3)
        self.assertEqual([w["id"] for w in plan.waiting], ["regula-b"])

    def test_write_refuses_a_store_with_an_undecided_refusal(self):
        self.build_history()
        before = self.repo.read()
        self.assertEqual(self.repo.run("--write"), 1)
        self.assertEqual(self.repo.read(), before)
        self.assertFalse((self.repo.dir / "rules.archive.yaml").exists())

    def write_decisions(self, items):
        path = self.repo.dir.parent / f"{self.repo.dir.name}-decisions.yaml"
        path.write_text(yaml.safe_dump(items, allow_unicode=True), encoding="utf-8")
        self.addCleanup(path.unlink)
        return path

    def test_write_moves_the_refused_record_and_a_second_run_changes_nothing(self):
        self.build_history()
        dec = self.write_decisions([{"home": "foundation", "id": "regula-b", "as": "refused"}])
        self.assertEqual(self.repo.run("--decisions", str(dec), "--write"), 0)
        store_text, archive = self.repo.read(), self.repo.read("rules.archive.yaml")
        self.assertNotIn("regula-b", store_text)
        self.assertIn("state: refused", archive)
        self.assertIn("last_updated: 2026-11-23", store_text)
        home = ms.store.load(self.repo.dir / "rules.yaml", self.repo.dir)
        self.assertEqual(home.errors, [])
        self.assertEqual(ms.store.check_archive(home).errors, [])
        self.repo.git("add", "-A")
        self.repo.commit(store_text, "migrated")
        self.assertEqual(self.repo.run("--decisions", str(dec), "--write"), 0)
        self.assertEqual(self.repo.read(), store_text, "the second run changes nothing")
        self.assertEqual(self.repo.read("rules.archive.yaml"), archive)

    def test_withdrawn_gets_its_fields_and_the_successor_its_link(self):
        succ = record("regula-c", source_lines=["2026-10-01: następca."])
        self.build_history(extra=succ)
        dec = self.write_decisions([{"home": "foundation", "id": "regula-b", "as": "withdrawn",
                                     "withdrawn_on": "2026-10-12", "replaced_by": ["regula-c"]}])
        self.assertEqual(self.repo.run("--decisions", str(dec), "--write"), 0)
        archived = yaml.safe_load(self.repo.read("rules.archive.yaml"))["rules"][0]
        self.assertEqual((archived["state"], str(archived["withdrawn_on"]), archived["replaced_by"]),
                         ("withdrawn", "2026-10-12", ["regula-c"]))
        rules = {r["id"]: r for r in yaml.safe_load(self.repo.read())["rules"]}
        self.assertEqual(rules["regula-c"]["replaces"], ["regula-b"])
        home = ms.store.load(self.repo.dir / "rules.yaml", self.repo.dir)
        self.assertEqual(home.errors + ms.store.check_archive(home).errors, [])

    def test_withdrawn_with_no_successor_needs_a_confirmed_reason(self):
        path = self.write_decisions([{"home": "foundation", "id": "regula-b", "as": "withdrawn",
                                      "withdrawn_on": "2026-10-12", "replaced_by": [],
                                      "reason": "(proposal) Odrzucona"}])
        with self.assertRaises(ms.MigrationError):
            ms.read_decisions(path)

    def test_counter_one_and_new_shape_stay_byte_for_byte(self):
        one = record("jeden", source_lines=["2026-09-01: wpis.", "Odrzucona przez operatora 2026-09-24: „nie”."],
                     exception=["Zapytaj."])
        self.repo.commit(HEAD + one, "one")
        self.assertFalse(self.plan().changes)

    def test_proposal_reads_the_history(self):
        self.build_history()
        plans = [self.plan()]
        self.assertEqual(ms.proposal(self.repo.dir, plans)[0]["as"], "refused")
        # The same record accepted once, refused later: withdrawn, on the day of the move.
        text = self.repo.read().replace("state: refused", "state: accepted")
        self.repo.commit(text, "accept b")
        self.repo.commit(self._refuse_b(text), "withdraw b")
        entry = ms.proposal(self.repo.dir, [self.plan()])[0]
        self.assertEqual(entry["as"], "withdrawn")
        self.assertEqual(entry["withdrawn_on"], "2026-10-15")

    @staticmethod
    def _refuse_b(text):
        head, tail = text.split("  - id: regula-b", 1)
        return head + "  - id: regula-b" + tail.replace("state: accepted", "state: refused", 1)

    def test_dated_asides_are_listed_not_changed(self):
        rec = record("z-data", source_lines=["2026-09-01: wpis."], exception=["Zapytaj."]).replace(
            "      Każda sesja.", "      Każda sesja (dopisane 13.10.2026, zatwierdził Alice).")
        self.repo.commit(HEAD + rec, "dated")
        plan = self.plan()
        self.assertFalse(plan.changes)
        self.assertEqual([(b["id"], b["field"], b["why"]) for b in plan.by_hand], [("z-data", "scope", "dated aside")])

    def test_one_line_quoted_exception_path(self):
        rec = record("cytat", source_lines=["2026-09-01: wpis."]).replace(
            "    exception_path: >-\n      Nie wiesz, co zrobić: zapytaj użytkownika. Nowy przypadek zapisz jako nową "
            "regułę.",
            '    exception_path: "Zapytaj. Przypadek, którego reguła nie zna, zgłoś osobie i zapisz jako nową regułę."')
        self.repo.commit(HEAD + rec, "quoted")
        new = yaml.safe_load(self.plan().new_text)["rules"][0]
        self.assertEqual(new["exception_path"], "Zapytaj. Przypadek, którego reguła nie zna, zgłoś osobie.")


if __name__ == "__main__":
    unittest.main()
