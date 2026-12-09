"""Tests of change.py — editing a rule's four regulating fields and withdrawing a rule with its successors, as text
edits of the store.

    tools/py -m unittest tools/rules/test_change.py
"""

from __future__ import annotations

import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("rules_change", HERE / "change.py")
change = importlib.util.module_from_spec(spec)
sys.modules["rules_change"] = change
spec.loader.exec_module(change)

TODAY = date(2026, 11, 18)

STORE = """# Magazyn reguł domu „foundation" — komentarz nagłówka zostaje.

schema: rule-store/1
home: foundation
covering_role: unsettled
last_updated: 2026-11-01
rules:

  # ── Pierwsza grupa ──

  - id: pokaz-plan
    content: >-
      Zanim cokolwiek zapiszesz, pokaż osobie
      plan zmian.
    scope: >-
      Każda sesja.
    anti_scope: unsettled
    exception_path: zapytaj
    source_signal:
      kind: operator-correction
      source: >-
        Operator 2026-09-11, w torze sprzedażowym.
      last: "Przegląd transkryptów, 2026-11-10."
    home: foundation
    state: accepted
    counter: 5
    on_top: true

  - id: druga
    content: Druga reguła.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: incident
      source: "2026-10-05, dzień sprzedaży."
    home: foundation
    state: accepted
    counter: 2

  - id: propozycja
    content: Trzecia reguła.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: incident
      source: test
    home: foundation
    state: proposed
    counter: 1

  - id: odrzucona
    content: Czwarta reguła.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: incident
      source: test
    home: foundation
    state: refused
    counter: 1

  # ── Druga grupa ──

  - id: ostatnia
    content: Piąta reguła.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: decision
      source: test
    home: foundation
    state: accepted
    counter: 3
"""

SPLIT = [
    {"id": "pokaz-plan-przed-zapisem", "content": "Zanim zapiszesz plik, pokaż plan.", "scope": "Zapis w repozytorium.",
     "anti_scope": "Odczyt.", "exception_path": "Zapytaj osobę."},
    {"id": "pokaz-plan-przed-wysylka", "content": "Zanim wyślesz wiadomość, pokaż jej treść.",
     "scope": "Wysyłka na zewnątrz.", "anti_scope": "Notatka w repozytorium.", "exception_path": "Zapytaj osobę."},
]


def records(text: str) -> list[dict]:
    return yaml.safe_load(text)["rules"]


def by_id(text: str) -> dict[str, dict]:
    return {r["id"]: r for r in records(text)}


class EditTests(unittest.TestCase):
    def test_an_edit_changes_only_the_regulating_fields_it_names(self):
        text, changed = change.edited_text(STORE, "pokaz-plan", {"content": "Zanim cokolwiek zapiszesz, pokaż plan.",
                                                                  "anti_scope": "Odczyt  plików."}, today=TODAY)
        self.assertEqual(changed, ["content", "anti_scope"])
        old, new = by_id(STORE), by_id(text)
        self.assertEqual(new["pokaz-plan"], {**old["pokaz-plan"], "content": "Zanim cokolwiek zapiszesz, pokaż plan.",
                                             "anti_scope": "Odczyt plików."})
        for rid in old:
            if rid != "pokaz-plan":
                self.assertEqual(new[rid], old[rid])
        self.assertIn("# ── Pierwsza grupa ──", text)                 # comments stay
        self.assertIn("    content: >-\n      Zanim cokolwiek zapiszesz, pokaż plan.\n    scope: >-", text)
        self.assertIn("last_updated: 2026-11-18", text)
        self.assertEqual(yaml.safe_load(text)["home"], "foundation")

    def test_every_regulating_field_can_be_edited_and_a_proposal_too(self):
        for field in ("content", "scope", "anti_scope", "exception_path"):
            with self.subTest(field=field):
                text, _ = change.edited_text(STORE, "propozycja", {field: "Nowy tekst."}, today=TODAY)
                self.assertEqual(by_id(text)["propozycja"][field], "Nowy tekst.")
                self.assertEqual(by_id(text)["propozycja"]["state"], "proposed")

    def test_id_counter_state_and_home_are_refused(self):
        for field in ("id", "counter", "state", "home", "source_signal", "on_top", "replaces", "withdrawn_on", "kolor"):
            with self.subTest(field=field), self.assertRaises(change.ChangeError) as caught:
                change.edited_text(STORE, "pokaz-plan", {field: "x"}, today=TODAY)
            self.assertIn(f"`{field}`", str(caught.exception))
        with self.assertRaises(change.ChangeError) as caught:
            change.edited_text(STORE, "pokaz-plan", {"content": "Nowa treść.", "counter": "9"}, today=TODAY)
        self.assertIn("counter.py", str(caught.exception))       # one refused field refuses the whole edit

    def test_a_refused_or_withdrawn_rule_is_not_edited_and_an_unchanged_text_is_refused(self):
        with self.assertRaises(change.ChangeError):
            change.edited_text(STORE, "odrzucona", {"content": "Nowa."}, today=TODAY)
        withdrawn, _, _ = change.withdrawn_text(STORE, ["druga"], reason="Nikt jej nie potrzebuje.", today=TODAY)
        with self.assertRaises(change.ChangeError):
            change.edited_text(withdrawn, "druga", {"content": "Nowa."}, today=TODAY)
        with self.assertRaises(change.ChangeError) as caught:
            change.edited_text(STORE, "druga", {"content": "Druga   reguła."}, today=TODAY)
        self.assertIn("already reads so", str(caught.exception))
        for bad in ("", "  ", "a\x07b"):
            with self.subTest(bad=bad), self.assertRaises(change.ChangeError):
                change.edited_text(STORE, "druga", {"content": bad}, today=TODAY)


class WithdrawTests(unittest.TestCase):
    def test_one_successor_inherits_the_counter_signal_and_top_and_both_name_each_other(self):
        text, archive, written = change.withdrawn_text(STORE, ["pokaz-plan"], successors=SPLIT[:1], today=TODAY)
        rules, ended = by_id(text), by_id(archive)
        self.assertNotIn("pokaz-plan", rules)                       # the withdrawn rule left the store for the archive
        old = ended["pokaz-plan"]
        self.assertEqual(old, {**by_id(STORE)["pokaz-plan"], "state": "withdrawn", "withdrawn_on": TODAY,
                               "replaced_by": ["pokaz-plan-przed-zapisem"]})
        new = rules["pokaz-plan-przed-zapisem"]
        self.assertEqual((new["counter"], new["state"], new["home"], new["replaces"], new["on_top"]),
                         (5, "proposed", "foundation", ["pokaz-plan"], True))
        self.assertEqual(new["source_signal"], {"kind": "operator-correction",
                                                "source": "Operator 2026-09-11, w torze sprzedażowym.",
                                                "last": "Przegląd transkryptów, 2026-11-10."})
        self.assertEqual([r["id"] for r in records(text)],         # the successor stands where its predecessor stood
                         ["pokaz-plan-przed-zapisem", "druga", "propozycja", "odrzucona", "ostatnia"])
        self.assertEqual(written[0]["id"], "pokaz-plan-przed-zapisem")
        for rid in ("druga", "propozycja", "odrzucona", "ostatnia"):
            self.assertEqual(rules[rid], by_id(STORE)[rid])
        self.assertIn("# ── Pierwsza grupa ──", text)
        self.assertIn("# ── Druga grupa ──", text)
        head = yaml.safe_load(archive)
        self.assertEqual((head["schema"], head["home"], head["last_updated"]), ("rule-archive/1", "foundation", TODAY))
        self.assertIn("      Zanim cokolwiek zapiszesz, pokaż osobie\n      plan zmian.\n", archive)   # its own lines

    def test_two_successors_each_inherit_the_whole_counter(self):
        text, archive, written = change.withdrawn_text(STORE, ["pokaz-plan"], successors=SPLIT, state="accepted",
                                                       today=TODAY)
        rules = by_id(text)
        self.assertEqual(by_id(archive)["pokaz-plan"]["replaced_by"],
                         ["pokaz-plan-przed-zapisem", "pokaz-plan-przed-wysylka"])
        for sid in ("pokaz-plan-przed-zapisem", "pokaz-plan-przed-wysylka"):
            self.assertEqual((rules[sid]["counter"], rules[sid]["state"], rules[sid]["replaces"]),
                             (5, "accepted", ["pokaz-plan"]))
        self.assertEqual(len(written), 2)

    def test_two_rules_merged_into_one_give_it_the_sum_of_their_counters(self):
        merged = [{"id": "jedna-zamiast-dwoch", "content": "Połączona.", "scope": "wszędzie", "anti_scope": "nigdzie",
                   "exception_path": "zapytaj", "source_signal": {"kind": "decision", "source": "Decyzja, 2026-11-18."},
                   "on_top": False}]
        text, archive, _ = change.withdrawn_text(STORE, ["druga", "ostatnia"], successors=merged, today=TODAY)
        rules, ended = by_id(text), by_id(archive)
        self.assertEqual(rules["jedna-zamiast-dwoch"]["counter"], 2 + 3)
        self.assertEqual(rules["jedna-zamiast-dwoch"]["replaces"], ["druga", "ostatnia"])
        self.assertIs(rules["jedna-zamiast-dwoch"]["on_top"], False)
        self.assertEqual([r["id"] for r in records(archive)], ["druga", "ostatnia"])     # in the store's order
        for rid in ("druga", "ostatnia"):
            self.assertEqual((ended[rid]["state"], ended[rid]["replaced_by"]), ("withdrawn", ["jedna-zamiast-dwoch"]))
        self.assertEqual([r["id"] for r in records(text)][-1], "jedna-zamiast-dwoch")   # where the last of them stood
        with self.assertRaises(change.ChangeError) as caught:                         # a merge names its signal
            change.withdrawn_text(STORE, ["druga", "ostatnia"],
                                  successors=[{k: v for k, v in merged[0].items() if k != "source_signal"}], today=TODAY)
        self.assertIn("source_signal", str(caught.exception))

    def test_a_rule_nothing_replaces_carries_the_reason(self):
        text, archive, written = change.withdrawn_text(STORE, ["druga"], reason="Praktyka poszła  inaczej.",
                                                       on=date(2026, 11, 17), today=TODAY)
        rule = by_id(archive)["druga"]
        self.assertEqual((rule["state"], rule["withdrawn_on"], rule["replaced_by"], rule["withdrawn_reason"]),
                         ("withdrawn", date(2026, 11, 17), [], "Praktyka poszła inaczej."))
        self.assertNotIn("druga", by_id(text))
        self.assertEqual(written, [])

    def test_what_cannot_be_withdrawn_is_refused(self):
        cases = {
            "a proposal": (["propozycja"], {"reason": "x"}),
            "a refused rule": (["odrzucona"], {"reason": "x"}),
            "an unknown rule": (["nie-ma"], {"reason": "x"}),
            "neither successors nor reason": (["druga"], {}),
            "both": (["druga"], {"reason": "x", "successors": SPLIT[:1]}),
            "a reused id": (["druga"], {"successors": [{**SPLIT[0], "id": "ostatnia"}]}),
            "the same successor twice": (["druga"], {"successors": [SPLIT[0], SPLIT[0]]}),
            "a successor with a counter": (["druga"], {"successors": [{**SPLIT[0], "counter": 9}]}),
            "a successor with a state": (["druga"], {"successors": [{**SPLIT[0], "state": "accepted"}]}),
            "a successor without scope": (["druga"], {"successors": [{k: v for k, v in SPLIT[0].items() if k != "scope"}]}),
            "a bad id": (["druga"], {"successors": [{**SPLIT[0], "id": "Zła Nazwa"}]}),
            "a reason for two rules": (["druga", "ostatnia"], {"reason": "x"}),
            "a successor state of refused": (["druga"], {"successors": SPLIT[:1], "state": "refused"}),
        }
        for why, (ids, kwargs) in cases.items():
            with self.subTest(why=why), self.assertRaises(change.ChangeError):
                change.withdrawn_text(STORE, ids, today=TODAY, **kwargs)
        once, archive, _ = change.withdrawn_text(STORE, ["druga"], reason="x", today=TODAY)
        with self.assertRaises(change.ChangeError) as caught:
            change.withdrawn_text(once, ["druga"], reason="y", archive=archive, today=TODAY)
        self.assertIn("lies in the archive, withdrawn", str(caught.exception))
        with self.assertRaises(change.ChangeError) as caught:         # an id in the archive is never used again
            change.withdrawn_text(once, ["ostatnia"], successors=[{**SPLIT[0], "id": "druga"}], archive=archive,
                                  today=TODAY)
        self.assertIn("taken in this home", str(caught.exception))


class ArchiveTests(unittest.TestCase):
    """The move into the archive beside the store (README.md, "The archive")."""

    def test_a_second_withdrawal_appends_to_the_archive_and_the_home_validates(self):
        once, archive, _ = change.withdrawn_text(STORE, ["druga"], reason="Pierwsza.", today=TODAY)
        twice, archive, _ = change.withdrawn_text(once, ["ostatnia"], reason="Druga.", archive=archive,
                                                  today=date(2026, 11, 19))
        self.assertEqual([r["id"] for r in records(archive)], ["druga", "ostatnia"])
        self.assertEqual([r["id"] for r in records(twice)], ["pokaz-plan", "propozycja", "odrzucona"])
        self.assertEqual(yaml.safe_load(archive)["last_updated"], date(2026, 11, 19))
        store = change._store()
        home = store.load_text(Path("rules.yaml"), Path("."), twice)
        beside = store.check_archive(home, archive)
        self.assertEqual((home.errors, beside.errors), ([], []))

    def test_an_archive_indented_otherwise_takes_the_record_in_its_own_indentation(self):
        archive = ("schema: rule-archive/1\nhome: foundation\nlast_updated: 2026-11-02\n"
                   "rules:\n- id: dawna\n  content: Dawna.\n  scope: x\n  anti_scope: y\n  exception_path: z\n"
                   "  source_signal:\n    kind: incident\n    source: test\n  home: foundation\n  state: refused\n"
                   "  counter: 1\n")
        _, after, _ = change.withdrawn_text(STORE, ["druga"], reason="Bez potrzeby.", archive=archive, today=TODAY)
        self.assertIn("\n- id: druga\n  content: Druga reguła.\n", after)
        self.assertEqual([r["id"] for r in records(after)], ["dawna", "druga"])

    def test_the_last_rule_leaving_leaves_an_empty_list(self):
        only = STORE.split("  # ── Pierwsza grupa ──")[0] + STORE[STORE.index("  - id: druga"):STORE.index("  - id: propozycja")]
        text, archive, _ = change.withdrawn_text(only, ["druga"], reason="Ostatnia.", today=TODAY)
        self.assertEqual(records(text), [])
        self.assertIn("rules: []\n", text)
        self.assertEqual([r["id"] for r in records(archive)], ["druga"])

    def test_a_refused_proposal_moves_to_the_archive(self):
        text, archive = change.refused_text(STORE, "propozycja", today=TODAY)
        self.assertNotIn("propozycja", by_id(text))
        self.assertEqual(by_id(archive)["propozycja"], {**by_id(STORE)["propozycja"], "state": "refused"})
        for rid in ("pokaz-plan", "druga", "odrzucona", "ostatnia"):
            self.assertEqual(by_id(text)[rid], by_id(STORE)[rid])
        for rid, why in (("druga", "by `withdraw`"), ("odrzucona", "refused already"), ("nie-ma", "no rule")):
            with self.subTest(rid=rid), self.assertRaises(change.ChangeError) as caught:
                change.refused_text(STORE, rid, today=TODAY)
            self.assertIn(why, str(caught.exception))
        with self.assertRaises(change.ChangeError) as caught:
            change.refused_text(text, "propozycja", archive=archive, today=TODAY)
        self.assertIn("lies in the archive, refused", str(caught.exception))

    def test_a_refused_successor_leaves_its_predecessor_withdrawn(self):
        text, archive, _ = change.withdrawn_text(STORE, ["druga"], successors=SPLIT[:1], today=TODAY)
        text, archive = change.refused_text(text, "pokaz-plan-przed-zapisem", archive=archive, today=TODAY)
        ended = by_id(archive)
        self.assertEqual((ended["druga"]["state"], ended["pokaz-plan-przed-zapisem"]["state"]), ("withdrawn", "refused"))
        store = change._store()
        home = store.load_text(Path("rules.yaml"), Path("."), text)
        self.assertEqual(store.check_archive(home, archive).errors, [])


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / "rules.yaml").write_text(STORE, encoding="utf-8")

    def run_main(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = change.main([*argv[:1], "--root", str(self.root), *argv[1:]])
        return code, out.getvalue(), err.getvalue()

    def store_text(self) -> str:
        return (self.root / "rules.yaml").read_text(encoding="utf-8")

    def test_edit_and_withdraw_from_the_command_line_leave_a_store_that_validates(self):
        code, out, _ = self.run_main("edit", "--home", "foundation", "--id", "druga", "--dry-run",
                                     "--set", "content=Druga, krócej.")
        self.assertEqual((code, self.store_text()), (0, STORE))
        self.assertIn("dry run", out)
        code, out, _ = self.run_main("edit", "--home", "foundation", "--id", "druga", "--set", "content=Druga, krócej.")
        self.assertEqual(code, 0)
        self.assertIn("doctrine change", out)                     # an accepted rule: name the covering role
        self.assertEqual(by_id(self.store_text())["druga"]["content"], "Druga, krócej.")
        successors = self.root / "nastepcy.yaml"
        successors.write_text(json.dumps(SPLIT, ensure_ascii=False), encoding="utf-8")
        code, out, err = self.run_main("withdraw", "--home", "foundation", "--id", "pokaz-plan",
                                       "--successors", str(successors), "--state", "accepted")
        self.assertEqual(code, 0, err)
        self.assertIn("`pokaz-plan-przed-wysylka` (accepted, counter 5)", out)
        self.assertIn("rules.archive.yaml, new beside the store", out)
        code, out, err = self.run_main("withdraw", "--home", "foundation", "--id", "ostatnia", "--reason", "Bez potrzeby.")
        self.assertEqual(code, 0, err)
        self.assertNotIn("new beside the store", out)
        code, out, err = self.run_main("refuse", "--home", "foundation", "--id", "propozycja")
        self.assertEqual(code, 0, err)
        self.assertIn("foundation/propozycja: refused → the archive rules.archive.yaml", out)
        archive = (self.root / "rules.archive.yaml").read_text(encoding="utf-8")
        self.assertEqual([r["id"] for r in records(archive)], ["pokaz-plan", "ostatnia", "propozycja"])
        self.assertNotIn("propozycja", by_id(self.store_text()))
        checked = subprocess.run([sys.executable, str(HERE / "validate.py"), "--root", str(self.root)],
                                 capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(checked.returncode, 0, checked.stdout)
        self.assertIn("archives: 1, rules: 3", checked.stdout)
        self.assertIn("refused 1 · withdrawn 2", checked.stdout)
        code, _, err = self.run_main("edit", "--home", "foundation", "--id", "ostatnia", "--set", "content=Nowa.")
        self.assertEqual(code, 1)
        self.assertIn("lies in the archive, withdrawn", err)

    def test_a_dry_run_writes_neither_the_store_nor_the_archive(self):
        code, out, err = self.run_main("withdraw", "--home", "foundation", "--id", "druga", "--reason", "x", "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("dry run", out)
        code, _, err = self.run_main("refuse", "--home", "foundation", "--id", "propozycja", "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.store_text(), STORE)
        self.assertFalse((self.root / "rules.archive.yaml").exists())

    def test_a_refusal_writes_nothing_and_a_missing_home_is_exit_2(self):
        code, _, err = self.run_main("edit", "--home", "foundation", "--id", "druga", "--set", "counter=7")
        self.assertEqual((code, self.store_text()), (1, STORE))
        self.assertIn("nothing written", err)
        code, _, err = self.run_main("edit", "--home", "foundation", "--id", "druga", "--set", "content")
        self.assertEqual(code, 1)
        code, _, _ = self.run_main("withdraw", "--home", "nie-ma", "--id", "druga", "--reason", "x")
        self.assertEqual(code, 2)
        code, _, _ = self.run_main("withdraw", "--home", "foundation", "--id", "propozycja", "--reason", "x")
        self.assertEqual((code, self.store_text()), (1, STORE))


if __name__ == "__main__":
    unittest.main()
