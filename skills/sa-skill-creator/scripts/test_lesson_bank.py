"""Tests of the lesson bank script.

    tools/py -m unittest template/skills/sa-skill-creator/scripts/test_lesson_bank.py   (from a consuming repository)
    tools/py -m unittest skills/sa-skill-creator/scripts/test_lesson_bank.py            (from the template's own root)
"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lesson_bank  # noqa: E402


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = lesson_bank.main(list(argv))
        except SystemExit as exc:          # argparse refusing an argument
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class BankCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.skill = Path(self._tmp.name) / "sales-day"
        self.skill.mkdir()
        (self.skill / "SKILL.md").write_text("---\nname: sales-day\ndescription: x\n---\n", encoding="utf-8")
        self.assertEqual(run("init", str(self.skill))[0], 0)
        # The labels are the script's own here, whatever repository the tests run in.
        found, lesson_bank.default_config = lesson_bank.default_config, lambda start=None: None
        self.addCleanup(setattr, lesson_bank, "default_config", found)
        self._default_config = found

    # helpers ---------------------------------------------------------------
    def doc(self) -> dict:
        return lesson_bank.load(self.skill)

    def add_case(self, signal: str = "rejected", what: str = "The person turned the draft down.") -> str:
        code, out, err = run("case", str(self.skill), "--signal", signal, "--what", what,
                             "--evidence", "session:abc", "--who", "alice", "--date", "2026-03-04")
        self.assertEqual(code, 0, err)
        return out.strip()

    def propose(self, lesson_id: str = "quote-the-source", *, case: str, kind: str = "rule",
                extra: tuple[str, ...] = ()) -> tuple[int, str, str]:
        return run("propose", str(self.skill), "--id", lesson_id, "--kind", kind,
                   "--observed", "The draft quoted a figure with no source.",
                   "--lesson", "Quote the source next to every figure.",
                   "--applies-to", "Every draft that carries a figure.",
                   "--does-not-apply-to", "Figures the person typed themselves.",
                   "--loosens", "nothing", "--case", case, "--date", "2026-03-04", *extra)

    def errors(self, doc: dict | None = None, **kwargs) -> list[str]:
        return lesson_bank.check(doc or self.doc(), self.skill.name, **kwargs)[0]


class Shape(BankCase):
    def test_an_empty_bank_is_valid(self):
        self.assertEqual(self.errors(), [])
        self.assertEqual(self.doc()["schema"], lesson_bank.SCHEMA)

    def test_init_leaves_an_existing_bank_alone(self):
        self.add_case()
        before = lesson_bank.bank_path(self.skill).read_bytes()
        self.assertEqual(run("init", str(self.skill))[0], 0)
        self.assertEqual(lesson_bank.bank_path(self.skill).read_bytes(), before)

    def test_init_refuses_a_folder_that_is_no_skill(self):
        other = Path(self._tmp.name) / "empty"
        other.mkdir()
        self.assertEqual(run("init", str(other))[0], 2)

    def test_the_file_must_name_the_folder_it_lies_in(self):
        doc = self.doc()
        doc["skill"] = "another"
        self.assertTrue(any("lies in" in e for e in self.errors(doc)))

    def test_an_unknown_key_is_an_error(self):
        doc = self.doc()
        doc["notes"] = "free text"
        self.assertTrue(any("unknown key `notes`" in e for e in self.errors(doc)))


class Cases(BankCase):
    def test_case_ids_carry_date_and_person_and_count_up(self):
        self.assertEqual(self.add_case(), "2026-03-04-alice-1")
        self.assertEqual(self.add_case(), "2026-03-04-alice-2")

    def test_success_is_not_a_signal(self):
        code, _, err = run("case", str(self.skill), "--signal", "succeeded", "--what", "It worked.",
                           "--evidence", "session:abc")
        self.assertEqual(code, 2)
        self.assertIn("invalid choice", err)
        doc = self.doc()
        doc["cases"].append({"id": "2026-03-04-alice-1", "date": "2026-03-04", "signal": "success",
                             "what": "It worked.", "evidence": ["session:abc"], "recorded_by": "agent"})
        self.assertTrue(any("not a case" in e for e in self.errors(doc)))

    def test_a_record_that_is_an_account_instead_of_a_sentence_is_refused(self):
        code, _, err = run("case", str(self.skill), "--signal", "rejected", "--what", "x" * 301,
                           "--evidence", "session:abc", "--who", "alice")
        self.assertEqual(code, 1)
        self.assertIn("`what` has 301 characters, the limit is 300", err)
        self.assertEqual(self.doc()["cases"], [])
        cid = self.add_case()
        code, _, err = run("propose", str(self.skill), "--id", "long", "--kind", "rule", "--observed", "o",
                           "--lesson", "y" * 201, "--applies-to", "a", "--does-not-apply-to", "d",
                           "--loosens", "nothing", "--case", cid)
        self.assertEqual(code, 1)
        self.assertIn("`lesson` has 201 characters, the limit is 200", err)

    def test_case_help_gives_the_signals_with_their_meaning_and_the_limits(self):
        # A client's onboarding (29.10–1.11) learned both from refusals: `correction` is no signal, and `what`
        # has a limit. The help of `case` says both before the call, from the script's own lists.
        code, out, _ = run("case", "--help")
        self.assertEqual(code, 0)
        flat = " ".join(out.split())
        for signal, meaning in lesson_bank.SIGNALS.items():
            with self.subTest(signal):
                self.assertIn(f"{signal} {meaning}", flat)
        self.assertIn(f"at most {lesson_bank.LIMITS['what']} characters", flat)
        self.assertIn(f"at most {lesson_bank.LIMITS['evidence']} characters", flat)
        self.assertIn("case <skill folder> --signal overridden", flat)

    def test_the_calls_met_in_onboarding_are_refused_naming_the_shape_and_the_right_one_is_written(self):
        code, _, err = run("case", str(self.skill), "--signal", "correction", "--what", "The person fixed a date.",
                           "--evidence", "session:abc", "--who", "alice")
        self.assertEqual(code, 2)
        self.assertIn("invalid choice: 'correction'", err)
        self.assertRegex(err, r"choose from [^\n]*overridden")
        code, _, err = run("case", str(self.skill), "--signal", "overridden", "--what", "w" * 301,
                           "--evidence", "session:abc", "--who", "alice")
        problems = [line for line in err.splitlines() if line.startswith("  - ")]
        self.assertEqual((code, len(problems)), (1, 1), err)
        self.assertIn("the limit is 300", problems[0])
        self.assertEqual(self.doc()["cases"], [])
        self.assertEqual(self.add_case(signal="overridden", what="The person kept the draft and fixed its date."),
                         "2026-03-04-alice-1")

    def test_a_case_needs_a_pointer_to_its_trace(self):
        doc = self.doc()
        doc["cases"].append({"id": "2026-03-04-alice-1", "date": "2026-03-04", "signal": "failed",
                             "what": "A gate stopped the run.", "evidence": [], "recorded_by": "agent"})
        self.assertTrue(any("evidence" in e for e in self.errors(doc)))

    def test_a_case_that_teaches_nothing_is_closed_with_a_reason(self):
        cid = self.add_case()
        self.assertEqual(len(lesson_bank.pending(self.doc())["cases"]), 1)
        self.assertEqual(run("no-lesson", str(self.skill), cid, "--why", "A typo in the request, nothing to learn.")[0], 0)
        self.assertEqual(lesson_bank.pending(self.doc())["cases"], [])

    def test_a_case_is_closed_or_cited_never_both(self):
        cid = self.add_case()
        self.assertEqual(self.propose(case=cid)[0], 0)
        code, _, err = run("no-lesson", str(self.skill), cid, "--why", "Nothing.")
        self.assertEqual(code, 1)
        self.assertIn("one or the other", err)


class Lessons(BankCase):
    def test_a_lesson_is_distilled_from_a_case(self):
        code, _, err = self.propose(case="2026-03-04-alice-9")
        self.assertEqual(code, 1)
        self.assertIn("does not hold", err)
        doc = self.doc()
        doc["lessons"].append({"id": "x", "kind": "rule", "observed": "o", "lesson": "l", "applies_to": "a",
                               "does_not_apply_to": "d", "loosens": "nothing", "cases": [], "state": "proposed",
                               "proposed_on": "2026-03-04"})
        self.assertTrue(any("at least one case" in e for e in self.errors(doc)))

    def test_propose_prints_the_review_format(self):
        cid = self.add_case()
        code, out, _ = self.propose(case=cid)
        self.assertEqual(code, 0)
        for label in ("Observed", "Lesson", "Applies to", "Does not apply to", "Loosens", "Cases (1)"):
            self.assertIn(f"**{label}:**", out)
        self.assertIn(cid, out)
        self.assertNotIn("⚠", out)

    def test_a_lesson_that_loosens_something_is_marked(self):
        cid = self.add_case()
        code, out, _ = run("propose", str(self.skill), "--id", "skip-the-check", "--kind", "rule",
                           "--observed", "o", "--lesson", "l", "--applies-to", "a", "--does-not-apply-to", "d",
                           "--loosens", "The draft is sent without the address check.", "--case", cid)
        self.assertEqual(code, 0)
        self.assertIn("⚠", out)

    def test_what_a_lesson_loosens_is_required(self):
        cid = self.add_case()
        self.assertEqual(self.propose(case=cid)[0], 0)
        doc = self.doc()
        del doc["lessons"][0]["loosens"]
        self.assertTrue(any("`loosens` is missing" in e for e in self.errors(doc)))

    def test_an_exclusion_carries_its_reason(self):
        cid = self.add_case()
        code, _, err = self.propose("no-foreign-invoices", case=cid, kind="exclusion")
        self.assertEqual(code, 1)
        self.assertIn("reason", err)
        self.assertEqual(self.propose("no-foreign-invoices", case=cid, kind="exclusion",
                                      extra=("--reason", "Two a year; a person does them faster."))[0], 0)

    def test_a_reason_belongs_to_an_exclusion_only(self):
        cid = self.add_case()
        code, _, err = self.propose(case=cid, extra=("--reason", "because"))
        self.assertEqual(code, 1)
        self.assertIn("belongs to an exclusion", err)

    def test_the_same_lesson_is_not_proposed_twice(self):
        cid = self.add_case()
        self.assertEqual(self.propose(case=cid)[0], 0)
        code, _, err = self.propose(case=cid)
        self.assertEqual(code, 1)
        self.assertIn("already in the bank", err)

    def test_one_more_case_is_added_to_the_lesson_it_belongs_to(self):
        first, second = self.add_case(), self.add_case()
        self.assertEqual(self.propose(case=first)[0], 0)
        self.assertEqual(run("add-case", str(self.skill), "quote-the-source", second)[0], 0)
        self.assertEqual(self.doc()["lessons"][0]["cases"], [first, second])
        self.assertEqual(lesson_bank.pending(self.doc())["cases"], [])


class Decisions(BankCase):
    def setUp(self):
        super().setUp()
        self.cid = self.add_case()
        self.assertEqual(self.propose(case=self.cid)[0], 0)

    def decide(self, *flags: str, by: str = "human:alice") -> tuple[int, str, str]:
        return run("decide", str(self.skill), "quote-the-source", *flags, "--by", by, "--words", "yes, take it",
                   "--date", "2026-03-05")

    def test_a_proposal_does_not_bind_a_run(self):
        self.assertEqual(lesson_bank.binding(self.doc()), [])
        self.assertIn("No accepted lessons", run("view", str(self.skill))[1])

    def test_an_accepted_lesson_binds_and_names_who_decided(self):
        self.assertEqual(self.decide("--accept")[0], 0)
        lesson = self.doc()["lessons"][0]
        self.assertEqual((lesson["state"], lesson["decided_by"], lesson["words"]),
                         ("accepted", "human:alice", "yes, take it"))
        self.assertIn("Quote the source next to every figure.", run("view", str(self.skill))[1])

    def test_only_a_person_decides(self):
        code, _, err = self.decide("--accept", by="agent")
        self.assertEqual(code, 1)
        self.assertIn("human:<id>", err)
        self.assertEqual(self.doc()["lessons"][0]["state"], "proposed")

    def test_a_refused_write_leaves_the_file_byte_for_byte(self):
        before = lesson_bank.bank_path(self.skill).read_bytes()
        self.decide("--accept", by="agent")
        self.assertEqual(lesson_bank.bank_path(self.skill).read_bytes(), before)
        self.assertEqual([p.name for p in self.skill.iterdir() if p.name.startswith(".experience-")], [])

    def test_a_refusal_is_final_and_stays_as_its_trace(self):
        self.assertEqual(self.decide("--reject")[0], 0)
        code, _, err = self.decide("--accept")
        self.assertEqual(code, 1)
        self.assertIn("cannot move", err)
        code, _, err = self.propose(case=self.cid)
        self.assertEqual(code, 1)
        self.assertIn("was refused on 2026-03-05 by human:alice", err)
        code, _, err = run("add-case", str(self.skill), "quote-the-source", self.add_case())
        self.assertEqual(code, 1)
        self.assertIn("does not reopen", err)

    def test_an_accepted_lesson_can_be_withdrawn(self):
        self.assertEqual(self.decide("--accept")[0], 0)
        self.assertEqual(self.decide("--reject")[0], 0)
        self.assertEqual(lesson_bank.binding(self.doc()), [])

    def test_a_folded_lesson_no_longer_binds_from_the_bank(self):
        code, _, err = run("fold", str(self.skill), "quote-the-source")
        self.assertEqual(code, 1)
        self.assertIn("only an accepted lesson", err)
        self.assertEqual(self.decide("--accept")[0], 0)
        self.assertEqual(run("fold", str(self.skill), "quote-the-source", "--date", "2026-03-20")[0], 0)
        lesson = self.doc()["lessons"][0]
        self.assertEqual((lesson["state"], lesson["folded_on"]), ("folded", "2026-03-20"))
        self.assertEqual(lesson_bank.binding(self.doc()), [])
        self.assertEqual(self.errors(), [])

    def test_a_decision_keeps_an_accepted_lesson_unfolded_and_it_still_binds(self):
        # The fold listing offered every week a lesson a person's decision had kept in force unfolded — the lesson
        # now carries the decision, written by `keep` (example-department-3981).
        code, _, err = run("keep", str(self.skill), "quote-the-source", "--decision", "sales-D7")
        self.assertEqual(code, 1)
        self.assertIn("only an accepted lesson", err)
        self.assertEqual(self.decide("--accept")[0], 0)
        code, _, err = run("keep", str(self.skill), "quote-the-source", "--decision", "the meeting on Monday")
        self.assertEqual(code, 1)
        self.assertIn("no decision id", err)
        self.assertEqual(run("keep", str(self.skill), "quote-the-source", "--decision", "example-department-D9838")[0], 0)
        lesson = self.doc()["lessons"][0]
        self.assertEqual((lesson["state"], lesson["stays_unfolded"]), ("accepted", "example-department-D9838"))
        self.assertEqual([l["id"] for l in lesson_bank.binding(self.doc())], ["quote-the-source"])
        self.assertEqual(self.errors(), [])
        self.assertIn("stays unfolded by example-department-D9838", run("lessons", str(self.skill))[1])
        # Folded after all, or withdrawn: the pointer goes with the state it belongs to.
        self.assertEqual(run("fold", str(self.skill), "quote-the-source")[0], 0)
        self.assertNotIn("stays_unfolded", self.doc()["lessons"][0])

    def test_stays_unfolded_belongs_to_an_accepted_lesson_and_names_a_decision(self):
        self.assertEqual(self.decide("--accept")[0], 0)
        doc = self.doc()
        doc["lessons"][0]["stays_unfolded"] = "D7"
        self.assertEqual(self.errors(doc), [])
        doc["lessons"][0]["stays_unfolded"] = "kept"
        self.assertTrue(any("`stays_unfolded` is 'kept'" in e for e in self.errors(doc)))
        doc["lessons"][0].update({"stays_unfolded": "D7", "state": "rejected"})
        self.assertTrue(any("`stays_unfolded` belongs to the state `accepted`" in e for e in self.errors(doc)))
        self.assertEqual(self.decide("--reject")[0], 0)
        self.assertEqual(run("keep", str(self.skill), "quote-the-source", "--decision", "D7")[0], 1)

    def test_the_view_gives_a_run_one_line_a_lesson(self):
        self.assertEqual(self.decide("--accept")[0], 0)
        out = run("view", str(self.skill))[1].strip().splitlines()
        self.assertEqual(len(out), 5)          # heading, blank, group label, blank, one lesson
        self.assertEqual(out[2], "**For everyone**")
        self.assertTrue(out[4].startswith("- **Do:** Quote the source next to every figure. · Applies to: "))
        self.assertNotIn("human:alice", out[4])
        self.assertNotIn(self.cid, out[4])

    def test_an_accepted_lesson_without_the_persons_words_is_an_error(self):
        self.assertEqual(self.decide("--accept")[0], 0)
        doc = self.doc()
        del doc["lessons"][0]["words"]
        self.assertTrue(any("`words`" in e for e in self.errors(doc)))


class Compare(BankCase):
    def setUp(self):
        super().setUp()
        self.cid = self.add_case()
        self.assertEqual(self.propose(case=self.cid)[0], 0)
        self.old = self.doc()

    def test_a_record_is_never_deleted(self):
        new = self.doc()
        new["lessons"] = []
        new["cases"] = []
        messages = lesson_bank.compare(self.old, new)
        self.assertTrue(any("case `2026-03-04-alice-1` was removed" in m for m in messages))
        self.assertTrue(any("lesson `quote-the-source` was removed" in m for m in messages))

    def test_a_state_moves_forward_only(self):
        new = self.doc()
        new["lessons"][0]["state"] = "accepted"
        self.assertEqual(lesson_bank.compare(self.old, new), [])
        refused = self.doc()
        refused["lessons"][0]["state"] = "rejected"
        self.assertTrue(any("from `rejected` to `accepted`" in m for m in lesson_bank.compare(refused, new)))

    def test_a_lesson_accepted_and_folded_in_one_turn_passes_one_commit(self):
        folded = self.doc()
        folded["lessons"][0].update(state="folded", decided_by="human:alice", decided_on="2026-03-05",
                                    words="yes, take it", folded_on="2026-03-05")
        self.assertEqual(lesson_bank.compare(self.old, folded), [])
        self.assertFalse(any("folded" in e for e in self.errors(folded)))
        unsigned = self.doc()
        unsigned["lessons"][0].update(state="folded", folded_on="2026-03-05")
        self.assertTrue(any("`decided_by: human:<id>`" in e for e in self.errors(unsigned)))


class Review(BankCase):
    def test_pending_counts_and_shows_what_waits(self):
        first, second = self.add_case(), self.add_case("bypassed", "Done by hand around the skill.")
        self.assertEqual(self.propose(case=first)[0], 0)
        code, out, _ = run("pending", str(self.skill))
        self.assertEqual(code, 0)
        self.assertIn("skills=1 open_cases=1 proposed_lessons=1", out)
        self.assertIn("quote-the-source", out)
        self.assertIn(second, out)

    def test_nothing_pending_says_so(self):
        code, out, _ = run("pending", str(self.skill))
        self.assertIn("Nothing waits for a person.", out)
        self.assertIn("skills=1 open_cases=0 proposed_lessons=0", out)

    def test_what_waits_past_the_review_cadence_is_a_warning(self):
        self.add_case()
        day = dt.date(2026, 3, 4)
        self.assertEqual(lesson_bank.check(self.doc(), self.skill.name, today=day + dt.timedelta(days=7))[1], [])
        warnings = lesson_bank.check(self.doc(), self.skill.name, today=day + dt.timedelta(days=8))[1]
        self.assertEqual(len(warnings), 1)
        self.assertIn("last reviewed never", warnings[0])
        self.assertEqual(run("reviewed", str(self.skill), "--date", "2026-03-11")[0], 0)
        self.assertEqual(lesson_bank.check(self.doc(), self.skill.name, today=day + dt.timedelta(days=8))[1], [])

    def test_labels_come_from_the_configuration(self):
        config = Path(self._tmp.name) / "config.yaml"
        config.write_text("labels:\n  observed: Zaobserwowano\n  lesson: Reguła\n", encoding="utf-8")
        cid = self.add_case()
        code, out, _ = self.propose(case=cid, extra=("--config", str(config)))
        self.assertEqual(code, 0)
        self.assertIn("**Zaobserwowano:**", out)
        self.assertIn("**Reguła:**", out)
        config.write_text("labels:\n  observd: typo\n", encoding="utf-8")
        self.assertEqual(run("view", str(self.skill), "--config", str(config))[0], 2)

    def test_every_lesson_is_listed_whatever_its_state(self):
        first, second = self.add_case(), self.add_case()
        self.assertEqual(self.propose("quote-the-source", case=first)[0], 0)
        self.assertEqual(self.propose("skip-small-orders", case=second)[0], 0)
        self.assertEqual(run("decide", str(self.skill), "skip-small-orders", "--reject", "--by", "human:alice",
                             "--words", "no", "--date", "2026-03-05")[0], 0)
        code, out, _ = run("lessons", str(self.skill))
        self.assertEqual(code, 0)
        self.assertIn("`quote-the-source` · rule · for everyone · proposed — Quote the source", out)
        self.assertIn("`skip-small-orders` · rule · for everyone · rejected by human:alice on 2026-03-05", out)
        self.assertIn("lessons=2 proposed=1 accepted=0 rejected=1 folded=0", out)

    def test_the_configuration_is_the_one_of_the_skills_repository(self):
        # Wherever the command is run from, a skill outside any repository has no configuration to pick up.
        self.assertIsNone(self._default_config(self.skill))

    def test_a_rewrite_keeps_dates_as_text_and_keys_in_order(self):
        cid = self.add_case()
        self.assertEqual(self.propose(case=cid)[0], 0)
        text = lesson_bank.bank_path(self.skill).read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Lesson bank of the skill `sales-day`"))
        self.assertLess(text.index("cases:"), text.index("lessons:"))
        self.assertEqual(lesson_bank.dump(lesson_bank.parse(text)), text)


class ScopeCase(BankCase):
    """A bank on a station named by `self.here`: (the station's person, the station's name)."""

    def setUp(self):
        super().setUp()
        self.here = ("alice", "alpha-mac")            # (the station's person, the station's name)
        found, lesson_bank.station_context = lesson_bank.station_context, lambda start: self.here
        self.addCleanup(setattr, lesson_bank, "station_context", found)

    def lesson(self, lesson_id: str, scope: str | None, *, text: str | None = None,
               accept_by: str | None = "default") -> None:
        cid = self.add_case()
        extra = ("--for", scope) if scope else ()
        code, _, err = run("propose", str(self.skill), "--id", lesson_id, "--kind", "rule", "--observed", "o",
                           "--lesson", text or f"Lesson {lesson_id}.", "--applies-to", "a", "--does-not-apply-to", "d",
                           "--loosens", "nothing", "--case", cid, "--date", "2026-03-04", *extra)
        self.assertEqual(code, 0, err)
        if accept_by is None:
            return
        if accept_by == "default":
            kind, _, name = (scope or "everyone").partition(":")
            accept_by = f"human:{name}" if kind == "person" else f"human:{self.here[0]}"
        code, _, err = run("decide", str(self.skill), lesson_id, "--accept", "--by", accept_by, "--words", "yes",
                           "--date", "2026-03-05")
        self.assertEqual(code, 0, err)


class Scopes(ScopeCase):
    """Whom a lesson is for — everyone, one person, one station — and what a run on this station is shown."""

    def test_everyone_is_the_default_and_writes_no_field(self):
        self.lesson("for-all", None, accept_by=None)
        self.lesson("for-all-explicit", "everyone", accept_by=None)
        self.lesson("for-bob", "person:bob", accept_by=None)
        lessons = {l["id"]: l for l in self.doc()["lessons"]}
        self.assertNotIn("for", lessons["for-all"])
        self.assertNotIn("for", lessons["for-all-explicit"])
        self.assertEqual(lessons["for-bob"]["for"], "person:bob")
        self.assertEqual(self.errors(), [])
        text = lesson_bank.bank_path(self.skill).read_text(encoding="utf-8")
        self.assertLess(text.index("for: person:bob"), text.index("kind: rule", text.index("id: for-bob")))

    def test_an_unknown_scope_is_refused(self):
        cid = self.add_case()
        before = lesson_bank.bank_path(self.skill).read_bytes()
        code, _, err = self.propose(case=cid, extra=("--for", "team:sales"))
        self.assertEqual(code, 1)
        self.assertIn("`for` is 'team:sales'", err)
        self.assertEqual(lesson_bank.bank_path(self.skill).read_bytes(), before)

    def test_a_bank_written_before_scopes_reads_as_everyone(self):
        self.lesson("old-lesson", None)
        doc = self.doc()
        self.assertNotIn("for", doc["lessons"][0])
        self.assertEqual(lesson_bank.scope_of(doc["lessons"][0]), "everyone")
        self.assertIn("Lesson old-lesson.", run("view", str(self.skill))[1])

    def test_the_view_shows_three_groups_and_counts_the_others(self):
        self.lesson("for-all", None)
        self.lesson("for-alice", "person:alice")
        self.lesson("for-this-mac", "station:alpha-mac")
        self.lesson("for-bob", "person:bob", text="Bob's own lesson.")
        self.lesson("for-other-mac", "station:beta-mac", accept_by=None)    # a proposal is never counted
        out = run("view", str(self.skill))[1]
        for expected in ("**For everyone**", "**For you (alice)**", "**For this station (alpha-mac)**",
                         "Lesson for-all.", "Lesson for-alice.", "Lesson for-this-mac."):
            self.assertIn(expected, out)
        self.assertNotIn("Bob's own lesson.", out)
        self.assertIn("Not shown: 1 accepted lesson(s) for other people or stations", out)
        self.assertIn("lessons", out.splitlines()[-1])
        self.assertIn("--others", out.splitlines()[-1])
        self.assertLess(out.index("For everyone"), out.index("For you"))
        self.assertLess(out.index("For you"), out.index("For this station"))

    def test_a_station_lesson_does_not_reach_another_station(self):
        self.lesson("for-this-mac", "station:alpha-mac", text="Copy the note to /Volumes/Team.")
        self.here = ("alice", "beta-mac")
        out = run("view", str(self.skill))[1]
        self.assertNotIn("/Volumes/Team", out)
        self.assertIn("No accepted lessons", out)
        self.assertIn("Not shown: 1", out)

    def test_a_station_with_no_name_is_told_how_to_name_itself(self):
        self.lesson("for-all", None)
        self.lesson("for-this-mac", "station:alpha-mac", text="Copy the note to /Volumes/Team.")
        self.here = ("alice", None)
        out = run("view", str(self.skill))[1]
        self.assertIn("Lesson for-all.", out)
        self.assertNotIn("/Volumes/Team", out)
        self.assertIn("`station: <name>`", out)
        self.assertNotIn("`person: <id>`", out)

    def test_the_list_carries_every_scope_and_others_leaves_out_what_binds_here(self):
        self.lesson("for-all", None)
        self.lesson("for-alice", "person:alice")
        self.lesson("for-bob", "person:bob")
        self.lesson("for-other-mac", "station:beta-mac", accept_by=None)
        out = run("lessons", str(self.skill))[1]
        self.assertIn("`for-bob` · rule · for person:bob · accepted by human:bob", out)
        self.assertIn("lessons=4 ", out)
        out = run("lessons", str(self.skill), "--others")[1]
        self.assertIn("`for-bob`", out)
        self.assertIn("`for-other-mac` · rule · for station:beta-mac · proposed", out)
        self.assertNotIn("`for-all`", out)
        self.assertNotIn("`for-alice`", out)
        self.assertIn("lessons=2 proposed=1 accepted=1", out)

    def test_the_review_names_whom_the_lesson_is_for(self):
        cid = self.add_case()
        code, out, _ = self.propose(case=cid, extra=("--for", "station:alpha-mac"))
        self.assertEqual(code, 0)
        self.assertIn("— rule, for the station alpha-mac, proposed 2026-03-04", out.splitlines()[0])
        code, out, _ = self.propose("for-all", case=cid)
        self.assertIn("— rule, for everyone, proposed", out.splitlines()[0])

    def test_a_lesson_for_one_person_is_decided_by_that_person(self):
        self.lesson("for-bob", "person:bob", accept_by=None)
        code, _, err = run("decide", str(self.skill), "for-bob", "--accept", "--by", "human:alice", "--words", "ok")
        self.assertEqual(code, 1)
        self.assertIn("decided by bob", err)
        self.assertEqual(run("decide", str(self.skill), "for-bob", "--accept", "--by", "human:bob",
                             "--words", "ok")[0], 0)
        doc = self.doc()
        doc["lessons"][0]["decided_by"] = "human:alice"
        self.assertTrue(any("a lesson for bob is decided by bob" in e for e in self.errors(doc)))

    def test_a_lesson_for_one_station_is_decided_on_it_by_its_person(self):
        self.lesson("for-this-mac", "station:alpha-mac", accept_by=None)
        decide = ("decide", str(self.skill), "for-this-mac", "--accept", "--words", "ok", "--by")
        self.here = ("alice", "beta-mac")
        code, _, err = run(*decide, "human:alice")
        self.assertEqual(code, 1)
        self.assertIn("this is beta-mac", err)
        self.here = ("alice", None)
        self.assertIn("this station has no name", run(*decide, "human:alice")[2])
        self.here = ("alice", "alpha-mac")
        self.assertIn("decided by its person", run(*decide, "human:bob")[2])
        self.assertEqual(run(*decide, "human:alice")[0], 0)

    def test_a_lesson_for_everyone_is_decided_by_any_person(self):
        self.lesson("for-all", None, accept_by="human:bob")
        self.assertEqual(self.doc()["lessons"][0]["state"], "accepted")


class Rescope(ScopeCase):
    def rescope(self, lesson_id: str, scope: str, by: str) -> tuple[int, str, str]:
        return run("rescope", str(self.skill), lesson_id, "--for", scope, "--by", by, "--words", "make it so",
                   "--date", "2026-03-10")

    def test_a_change_of_scope_is_kept_in_the_lessons_history(self):
        self.lesson("for-alice", "person:alice")
        before = self.doc()
        self.assertEqual(self.rescope("for-alice", "everyone", "human:alice")[0], 0)
        lesson = self.doc()["lessons"][0]
        self.assertNotIn("for", lesson)
        self.assertEqual(lesson["rescoped"], [{"from": "person:alice", "to": "everyone", "by": "human:alice",
                                               "on": "2026-03-10", "words": "make it so"}])
        self.assertEqual(lesson["state"], "accepted")
        self.assertEqual(self.errors(), [])
        self.assertEqual(lesson_bank.compare(before, self.doc()), [])
        self.assertEqual(self.rescope("for-alice", "station:alpha-mac", "human:alice")[0], 0)
        self.assertEqual([e["to"] for e in self.doc()["lessons"][0]["rescoped"]], ["everyone", "station:alpha-mac"])
        self.assertEqual(self.errors(), [])

    def test_a_change_of_scope_is_decided_by_whoever_could_decide_both_sides(self):
        self.lesson("for-alice", "person:alice")
        code, _, err = self.rescope("for-alice", "everyone", "human:bob")
        self.assertEqual(code, 1)
        self.assertIn("decided by alice", err)
        code, _, err = self.rescope("for-alice", "person:bob", "human:alice")
        self.assertEqual(code, 1)
        self.assertIn("decided by bob", err)
        self.lesson("for-all", None)
        self.assertEqual(self.rescope("for-all", "person:bob", "human:bob")[0], 0)
        self.assertEqual(self.errors(), [])
        self.assertEqual(run("rescope", str(self.skill), "for-all", "--for", "agent", "--by", "human:bob",
                             "--words", "x")[0], 1)

    def test_a_refused_or_folded_lesson_keeps_its_scope(self):
        self.lesson("refused", None)
        self.assertEqual(run("decide", str(self.skill), "refused", "--reject", "--by", "human:alice",
                             "--words", "no")[0], 0)
        self.assertIn("a refusal is final", self.rescope("refused", "person:alice", "human:alice")[2])
        self.lesson("folded", None)
        self.assertEqual(run("fold", str(self.skill), "folded")[0], 0)
        self.assertIn("lives in the skill", self.rescope("folded", "person:alice", "human:alice")[2])

    def test_a_scope_changed_by_hand_or_a_history_rewritten_is_caught(self):
        self.lesson("for-all", None)
        old = self.doc()
        by_hand = self.doc()
        by_hand["lessons"][0]["for"] = "person:alice"
        self.assertTrue(any("without a recorded change" in m for m in lesson_bank.compare(old, by_hand)))
        self.assertEqual(self.rescope("for-all", "person:alice", "human:alice")[0], 0)
        old = self.doc()
        rewritten = self.doc()
        rewritten["lessons"][0]["rescoped"][0]["words"] = "something else"
        self.assertTrue(any("never rewritten" in m for m in lesson_bank.compare(old, rewritten)))
        broken = self.doc()
        broken["lessons"][0]["for"] = "person:bob"
        self.assertTrue(any("the last change of scope ends at" in e for e in self.errors(broken)))


class FoundationRepo(unittest.TestCase):
    """A git repository with one foundation skill, `skills/sa-alpha`."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.skill = self.make("skills/sa-alpha")
        found, lesson_bank.default_config = lesson_bank.default_config, lambda start=None: None
        self.addCleanup(setattr, lesson_bank, "default_config", found)
        self.target = self.root / "lessons" / "sa-alpha.yaml"

    def make(self, rel: str) -> Path:
        folder = self.root / rel
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {folder.name}\ndescription: x\n---\n", encoding="utf-8")
        return folder

    def add_case(self, skill: Path | None = None) -> tuple[int, str, str]:
        return run("case", str(skill or self.skill), "--signal", "rejected", "--what", "The person turned it down.",
                   "--evidence", "session:abc", "--who", "alice", "--date", "2026-03-04")



class FoundationBank(FoundationRepo):
    """A foundation skill's bank lies at the repository root, outside the folder whose files an update overwrites."""

    def test_the_bank_lies_at_the_root_under_the_skills_name(self):
        self.assertEqual(lesson_bank.bank_path(self.skill), self.target)
        code, out, _ = run("where", str(self.skill))
        self.assertEqual((code, out.strip()), (0, str(self.target)))

    def test_no_file_is_an_empty_bank_and_init_writes_nothing(self):
        code, out, _ = run("init", str(self.skill))
        self.assertEqual(code, 0)
        self.assertIn("created with its first record", out)
        self.assertFalse(self.target.exists())
        self.assertFalse((self.skill / "lessons.yaml").exists())
        self.assertEqual(lesson_bank.load(self.skill), lesson_bank.empty("sa-alpha"))
        self.assertEqual(run("view", str(self.skill))[0], 0)
        self.assertEqual(run("check", str(self.skill))[0], 0)

    def test_the_first_record_creates_the_file_at_the_root_and_nothing_in_the_folder(self):
        code, out, err = self.add_case()
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "2026-03-04-alice-1")
        self.assertTrue(self.target.is_file())
        self.assertEqual(sorted(p.name for p in self.skill.iterdir()), ["SKILL.md"])
        self.assertEqual(lesson_bank.load(self.skill)["skill"], "sa-alpha")

    def test_a_link_to_the_skill_is_the_skill(self):
        editors = self.root / ".claude" / "skills"
        editors.mkdir(parents=True)
        link = editors / "sa-alpha"
        try:
            os.symlink(Path("..") / ".." / "skills" / "sa-alpha", link, target_is_directory=True)
        except OSError:
            self.skipTest("this station cannot make a symbolic link")
        self.assertEqual(self.add_case(link)[0], 0)
        self.assertEqual(lesson_bank.bank_path(link), self.target)
        self.assertTrue(self.target.is_file())

    def test_a_bank_with_records_left_in_the_folder_is_an_error_under_either_name(self):
        doc = lesson_bank.empty("sa-alpha")
        doc["cases"].append({"id": "2026-03-04-alice-1", "date": "2026-03-04", "signal": "rejected",
                             "what": "x", "evidence": ["session:abc"], "recorded_by": "agent"})
        for name in ("lessons.yaml", "experience.yaml"):
            with self.subTest(name=name):
                stray = self.skill / name
                stray.write_text(lesson_bank.dump(doc), encoding="utf-8")
                code, out, _ = run("check", str(self.skill))
                self.assertEqual(code, 1)
                self.assertIn(f"`{name}` in the foundation skill's folder holds 1 record(s)", out)
                self.assertIn("`lessons/sa-alpha.yaml`", out)
                stray.unlink()

    def test_an_empty_bank_left_in_the_folder_is_a_warning(self):
        (self.skill / "lessons.yaml").write_text(lesson_bank.dump(lesson_bank.empty("sa-alpha")), encoding="utf-8")
        code, out, _ = run("check", str(self.skill))
        self.assertEqual(code, 0)
        self.assertIn("WARN", out)
        self.assertIn("empty and never read", out)

    def test_a_skill_outside_the_foundation_keeps_its_bank_beside(self):
        other = self.make("departments/SALES/skills/sales-day")
        self.assertEqual(lesson_bank.bank_path(other), other / "lessons.yaml")
        self.assertEqual(run("init", str(other))[0], 0)
        self.assertTrue((other / "lessons.yaml").is_file())
        self.assertFalse((self.root / "lessons").exists())

    def test_the_foundation_source_comes_from_the_configuration(self):
        moved = self.make("template/skills/sa-beta")
        config = self.root / "tools" / "skills" / "config.yaml"
        config.parent.mkdir(parents=True)
        config.write_text("foundation: template/skills\n", encoding="utf-8")
        lesson_bank.default_config = lambda start=None: str(config)
        self.assertEqual(lesson_bank.bank_path(moved), self.root / "lessons" / "sa-beta.yaml")
        self.assertEqual(lesson_bank.bank_path(self.skill), self.skill / "lessons.yaml")


class Hook(FoundationRepo):
    """`hook` hands a starting skill's accepted lessons to the run, and is silent for everything else."""

    def accept_a_lesson(self) -> None:
        code, cid, err = self.add_case()
        self.assertEqual(code, 0, err)
        self.assertEqual(run("propose", str(self.skill), "--id", "quote-the-source", "--kind", "rule",
                             "--observed", "A figure had no source.", "--lesson", "Quote the source of every figure.",
                             "--applies-to", "Every figure.", "--does-not-apply-to", "Figures the person typed.",
                             "--loosens", "nothing", "--case", cid.strip(), "--date", "2026-03-04")[0], 0)
        self.assertEqual(run("decide", str(self.skill), "quote-the-source", "--accept", "--by", "human:alice",
                             "--words", "yes", "--date", "2026-03-05")[0], 0)

    def hook(self, event: dict) -> tuple[int, str]:
        event.setdefault("cwd", str(self.root))
        stdin, sys.stdin = sys.stdin, io.StringIO(json.dumps(event))
        try:
            code, out, _ = run("hook")
        finally:
            sys.stdin = stdin
        return code, out

    def test_a_started_skill_gets_its_accepted_lessons_as_context(self):
        self.accept_a_lesson()
        for event in ({"hook_event_name": "PostToolUse", "tool_name": "Skill", "tool_input": {"skill": "sa-alpha"}},
                      {"hook_event_name": "UserPromptSubmit", "prompt": "/sa-alpha the quarterly figures"}):
            with self.subTest(event=event["hook_event_name"]):
                code, out = self.hook(event)
                self.assertEqual(code, 0)
                given = json.loads(out)["hookSpecificOutput"]
                self.assertEqual(given["hookEventName"], event["hook_event_name"])
                self.assertIn("Quote the source of every figure.", given["additionalContext"])

    def test_it_is_silent_for_everything_else_and_never_fails(self):
        self.accept_a_lesson()
        for event in ({"hook_event_name": "UserPromptSubmit", "prompt": "write the quarterly figures"},
                      {"hook_event_name": "PostToolUse", "tool_name": "Read", "tool_input": {"file_path": "x"}},
                      {"hook_event_name": "PostToolUse", "tool_name": "Skill", "tool_input": {"skill": "ss:decisions"}},
                      {"hook_event_name": "PostToolUse", "tool_name": "Skill", "tool_input": {"skill": "sa-missing"}}):
            with self.subTest(event=event):
                self.assertEqual(self.hook(event), (0, ""))
        stdin, sys.stdin = sys.stdin, io.StringIO("not json")
        try:
            self.assertEqual(run("hook")[:2], (0, ""))
        finally:
            sys.stdin = stdin

    def test_a_proposal_or_an_empty_bank_adds_nothing(self):
        event = {"hook_event_name": "PostToolUse", "tool_name": "Skill", "tool_input": {"skill": "sa-alpha"}}
        self.assertEqual(self.hook(dict(event)), (0, ""))
        self.add_case()
        self.assertEqual(self.hook(dict(event)), (0, ""))

    def test_the_hook_filters_by_the_station_file_as_the_view_does(self):
        station_file = self.root / "CLAUDE.local.md"
        self.accept_a_lesson()
        code, cid, err = self.add_case()
        self.assertEqual(code, 0, err)
        self.assertEqual(run("propose", str(self.skill), "--id", "team-drive-path", "--kind", "rule",
                             "--observed", "The team drive is mounted elsewhere on one machine.",
                             "--lesson", "Copy the note to /Volumes/TeamDrive/notes.", "--applies-to", "Every note.",
                             "--does-not-apply-to", "nothing", "--loosens", "nothing", "--case", cid.strip(),
                             "--for", "station:beta-mac", "--date", "2026-03-04")[0], 0)
        station_file.write_text("person: alice\nstation: beta-mac\n", encoding="utf-8")
        self.assertEqual(run("decide", str(self.skill), "team-drive-path", "--accept", "--by", "human:alice",
                             "--words", "yes, on this machine", "--date", "2026-03-05")[0], 0)
        event = {"hook_event_name": "PostToolUse", "tool_name": "Skill", "tool_input": {"skill": "sa-alpha"}}
        given = json.loads(self.hook(dict(event))[1])["hookSpecificOutput"]["additionalContext"]
        self.assertIn("/Volumes/TeamDrive/notes", given)
        self.assertIn("For this station (beta-mac)", given)
        station_file.write_text("person: alice\nstation: alpha-mac\n", encoding="utf-8")
        given = json.loads(self.hook(dict(event))[1])["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Quote the source of every figure.", given)
        self.assertNotIn("/Volumes/TeamDrive/notes", given)
        self.assertIn("Not shown: 1 accepted lesson(s)", given)
        self.assertIn("lessons skills/sa-alpha --others", given)


class HookOnRead(FoundationRepo):
    """Reading a skill's `SKILL.md` with the file-reading tool opens the skill as surely as the Skill tool does — a
    role routing to skills, a subagent — so the read gets the same lessons, and a read of any other file nothing."""

    accept_a_lesson = Hook.accept_a_lesson
    hook = Hook.hook

    def read(self, path, **extra) -> tuple[int, str]:
        return self.hook({"hook_event_name": "PostToolUse", "tool_name": "Read",
                          "tool_input": {"file_path": str(path)}, **extra})

    def test_reading_a_skills_file_gets_its_accepted_lessons_as_context(self):
        self.accept_a_lesson()
        given_by_skill = json.loads(self.hook({"hook_event_name": "PostToolUse", "tool_name": "Skill",
                                               "tool_input": {"skill": "sa-alpha"}})[1])
        for label, path, extra in (
                ("absolute", self.skill / "SKILL.md", {}),
                ("relative to the session", Path("skills") / "sa-alpha" / "SKILL.md", {}),
                ("a subagent", self.skill / "SKILL.md", {"agent_id": "a1", "agent_type": "general-purpose"})):
            with self.subTest(label):
                code, out = self.read(path, **extra)
                self.assertEqual(code, 0)
                given = json.loads(out)["hookSpecificOutput"]
                self.assertEqual(given["hookEventName"], "PostToolUse")
                self.assertEqual(given["additionalContext"], given_by_skill["hookSpecificOutput"]["additionalContext"])

    def test_a_skill_read_through_the_editors_link_is_the_skill(self):
        self.accept_a_lesson()
        editors = self.root / ".claude" / "skills"
        editors.mkdir(parents=True)
        link = editors / "sa-alpha"
        try:
            os.symlink(Path("..") / ".." / "skills" / "sa-alpha", link, target_is_directory=True)
        except OSError:
            self.skipTest("this station cannot make a symbolic link")
        code, out = self.read(link / "SKILL.md")
        self.assertEqual(code, 0)
        self.assertIn("Quote the source of every figure.", json.loads(out)["hookSpecificOutput"]["additionalContext"])

    def test_a_skill_outside_the_foundation_is_read_with_its_bank_beside_it(self):
        other = self.make("departments/SALES/skills/sales-day")
        self.assertEqual(run("init", str(other))[0], 0)
        code, cid, err = self.add_case(other)
        self.assertEqual(code, 0, err)
        self.assertEqual(run("propose", str(other), "--id", "name-the-price-list", "--kind", "rule",
                             "--observed", "A price came from an old message.", "--lesson",
                             "Take every price from the price list.", "--applies-to", "Every price.",
                             "--does-not-apply-to", "Prices the customer quoted.", "--loosens", "nothing",
                             "--case", cid.strip(), "--date", "2026-03-04")[0], 0)
        self.assertEqual(self.read(other / "SKILL.md"), (0, ""))           # a proposal binds nothing
        self.assertEqual(run("decide", str(other), "name-the-price-list", "--accept", "--by", "human:alice",
                             "--words", "yes", "--date", "2026-03-05")[0], 0)
        code, out = self.read(other / "SKILL.md")
        self.assertEqual(code, 0)
        self.assertIn("Take every price from the price list.",
                      json.loads(out)["hookSpecificOutput"]["additionalContext"])

    def test_reading_any_other_file_adds_nothing(self):
        self.accept_a_lesson()
        (self.skill / "notes.md").write_text("x\n", encoding="utf-8")
        (self.root / "SKILL.md").write_text("not a skill of ours\n", encoding="utf-8")
        for path in (self.skill / "notes.md", self.skill / "SKILL.md.bak", self.skill / "skill.md",
                     self.root / "missing" / "SKILL.md", self.root / "SKILL.md", ""):
            with self.subTest(path=str(path)):
                self.assertEqual(self.read(path), (0, ""))
        for event in ({"hook_event_name": "PreToolUse", "tool_name": "Read",
                       "tool_input": {"file_path": str(self.skill / "SKILL.md")}},
                      {"hook_event_name": "PostToolUse", "tool_name": "Edit",
                       "tool_input": {"file_path": str(self.skill / "SKILL.md")}},
                      {"hook_event_name": "PostToolUse", "tool_name": "Read", "tool_input": None}):
            with self.subTest(event=event):
                self.assertEqual(self.hook(event), (0, ""))


class ReadGroupFilter(unittest.TestCase):
    """The foundation source's `Read` group starts the interpreter only for an event that carries a value ending in
    `SKILL.md` — a file is read far more often than a skill is opened."""

    SOURCE = Path(__file__).resolve().parents[3] / "tools" / "settings" / "foundation.json"

    def command(self) -> str:
        if not self.SOURCE.is_file():
            self.skipTest("no foundation source beside this skill")
        source = json.loads(self.SOURCE.read_text(encoding="utf-8"))
        groups = [g for g in source["hooks"].get("PostToolUse", []) if g.get("matcher") == "Read"]
        self.assertEqual(len(groups), 1, "the foundation source holds no single Read group")
        return groups[0]["hooks"][0]["command"]

    def test_the_interpreter_starts_only_for_a_skills_file(self):
        command = self.command()
        if not Path("/bin/sh").exists():
            self.skipTest("no POSIX shell on this station")
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            (project / "tools").mkdir()
            marker = project / "started"
            stub = project / "tools" / "py"           # stands in for the entry point: notes that it was started
            stub.write_text(f"#!/bin/sh\ncat >/dev/null\necho started >> '{marker}'\n", encoding="utf-8")
            stub.chmod(0o755)
            env = dict(os.environ, CLAUDE_PROJECT_DIR=str(project))
            for label, path, started in (("SKILL.md", "/x/skills/sa-alpha/SKILL.md", True),
                                         ("another file", "/x/skills/sa-alpha/notes.md", False),
                                         ("SKILL.md inside the content", "/x/notes.md", False)):
                with self.subTest(label):
                    marker.unlink(missing_ok=True)
                    event = {"hook_event_name": "PostToolUse", "tool_name": "Read", "tool_input": {"file_path": path},
                             "tool_response": {"file": {"content": 'see "skills/sa-alpha/SKILL.md" for more\n'}}}
                    done = subprocess.run(["/bin/sh", "-c", command], input=json.dumps(event), env=env,
                                          capture_output=True, text=True, encoding="utf-8")
                    self.assertEqual(done.returncode, 0, done.stderr)
                    self.assertEqual(marker.exists(), started)


if __name__ == "__main__":
    unittest.main()
