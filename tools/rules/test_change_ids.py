"""Tests of change.py with ids a plain YAML scalar would not read back as a string — `on` (a boolean), `123`
(a number), `2026-11-18` (a date). The contract allows every kebab-case id, so the withdrawal writes them quoted and
keeps every other id plain (Codex review of PR 103, round 2).

    tools/py -m unittest tools/rules/test_change_ids.py
"""

from __future__ import annotations

import importlib.util
import sys
import unittest
from datetime import date
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
if "rules_change" in sys.modules:
    change = sys.modules["rules_change"]
else:
    spec = importlib.util.spec_from_file_location("rules_change", HERE / "change.py")
    change = importlib.util.module_from_spec(spec)
    sys.modules["rules_change"] = change
    spec.loader.exec_module(change)

TODAY = date(2026, 11, 18)

STORE = """schema: rule-store/1
home: foundation
covering_role: unsettled
last_updated: 2026-11-01
rules:
  - id: "123"
    content: Reguła o identyfikatorze z samych cyfr.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: incident
      source: test
    home: foundation
    state: accepted
    counter: 4

  - id: zwykla
    content: Reguła o zwykłym identyfikatorze.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: incident
      source: test
    home: foundation
    state: accepted
    counter: 1
"""


def successor(rid: str) -> dict:
    return {"id": rid, "content": f"Następczyni {rid}.", "scope": "Wszędzie.", "anti_scope": "Nigdzie.",
            "exception_path": "Zapytaj osobę."}


def by_id(text: str) -> dict[str, dict]:
    return {r["id"]: r for r in yaml.safe_load(text)["rules"]}


class IdsYamlWouldMisreadTests(unittest.TestCase):
    def test_the_id_quoting_keeps_every_kebab_id_a_string(self):
        for rid in ("on", "off", "yes", "no", "true", "null", "123", "0x1f", "2026-11-18", "stara-regula", "a1"):
            with self.subTest(rid=rid):
                self.assertEqual(yaml.safe_load(f"id: {change._id(rid)}")["id"], rid)
        self.assertEqual(change._id("stara-regula"), "stara-regula")   # a plain id stays plain
        self.assertEqual(change._id("on"), '"on"')

    def test_a_withdrawal_with_such_ids_writes_successors_and_links_that_read_back(self):
        text, archive, written = change.withdrawn_text(STORE, ["123"], successors=[successor("on"),
                                                                                  successor("2026-11-18")], today=TODAY)
        rules, ended = by_id(text), by_id(archive)
        self.assertEqual([w["id"] for w in written], ["on", "2026-11-18"])
        self.assertNotIn("123", rules)                              # the withdrawn rule lies in the archive now
        self.assertEqual(ended["123"]["state"], "withdrawn")
        self.assertEqual(ended["123"]["replaced_by"], ["on", "2026-11-18"])
        for rid in ("on", "2026-11-18"):
            self.assertEqual(rules[rid]["replaces"], ["123"])
            self.assertEqual(rules[rid]["counter"], 4)
        self.assertIn('  - id: "on"\n', text)
        self.assertIn('    replaces: ["123"]\n', text)
        self.assertIn('    replaced_by: ["on", "2026-11-18"]\n', archive)

    def test_a_plain_id_is_still_written_plain(self):
        text, archive, _ = change.withdrawn_text(STORE, ["zwykla"], successors=[successor("nowa-zwykla")], today=TODAY)
        self.assertIn("  - id: nowa-zwykla\n", text)
        self.assertIn("    replaced_by: [nowa-zwykla]\n", archive)
        self.assertIn("    replaces: [zwykla]\n", text)


if __name__ == "__main__":
    unittest.main()
