"""Tests for relink.py — run with `tools/py -m unittest tools/tasks/test_relink.py`."""

import codecs
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import relink  # noqa: E402

TASK = "context/projects/ALPHA/tasks/fix-export.md"
ARCHIVED = "context/projects/ALPHA/tasks/_archive/fix-export.md"


def git(root, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   cwd=root, check=True, capture_output=True)


class RelinkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        git(self.root, "init", "-q")
        self.write(TASK, "Notes: [notes](../data/notes.md)\n")
        self.write("context/projects/ALPHA/tasks/sibling.md",
                   "See [the export task](fix-export.md#done).\n")
        self.write("context/projects/ALPHA/data/notes.md",
                   "Task: [`EX-1`](../tasks/fix-export.md)\n"
                   "Example: `[x](../tasks/fix-export.md)`\n"
                   "```\n[y](../tasks/fix-export.md)\n```\n"
                   "Web: [site](https://example.com/tasks/fix-export.md), [top](#top)\n")
        self.write("context/projects/BETA/status.md",
                   "| 🟢 | [EX-1](../ALPHA/tasks/fix-export.md) | 2026-01-02 |\n")
        self.write("context/projects/ALPHA/communication/2026-01-01-email-client.md",
                   "[sent](../tasks/fix-export.md)\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "init")
        os.makedirs(os.path.join(self.root, os.path.dirname(ARCHIVED)))
        git(self.root, "mv", TASK, ARCHIVED)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def read(self, rel):
        with open(os.path.join(self.root, rel), encoding="utf-8") as fh:
            return fh.read()

    def by_place(self):
        return {(l.path, l.line): l for l in relink.scan(self.root)}

    def test_classifies_both_halves_of_an_archive_move(self):
        links = self.by_place()
        self.assertEqual(links[("context/projects/ALPHA/data/notes.md", 1)].fix,
                         "../tasks/_archive/fix-export.md")
        self.assertEqual(links[("context/projects/ALPHA/tasks/sibling.md", 1)].fix,
                         "_archive/fix-export.md#done")
        self.assertEqual(links[("context/projects/BETA/status.md", 1)].fix,
                         "../ALPHA/tasks/_archive/fix-export.md")
        moved = links[(ARCHIVED, 1)]
        self.assertEqual((moved.kind, moved.fix), ("moved", "../../data/notes.md"))

    def test_code_urls_anchors_and_sealed_material_are_left_alone(self):
        places = set(self.by_place())
        self.assertNotIn(("context/projects/ALPHA/data/notes.md", 2), places)
        self.assertNotIn(("context/projects/ALPHA/data/notes.md", 4), places)
        self.assertNotIn(("context/projects/ALPHA/data/notes.md", 6), places)
        self.assertFalse(any("communication" in p for p, _ in places))

    def test_apply_repairs_and_a_second_run_finds_nothing(self):
        relink.apply(self.root, relink.scan(self.root), own=[])
        self.assertIn("(../tasks/_archive/fix-export.md)",
                      self.read("context/projects/ALPHA/data/notes.md"))
        self.assertIn("(../../data/notes.md)", self.read(ARCHIVED))
        self.assertIn("(../tasks/fix-export.md)", self.read(
            "context/projects/ALPHA/communication/2026-01-01-email-client.md"))
        self.assertEqual(relink.scan(self.root), [])

    def test_somebody_elses_uncommitted_file_is_skipped_until_claimed(self):
        status = "context/projects/BETA/status.md"
        self.write(status, self.read(status) + "| 🔴 | waiting on the client | |\n")
        links = relink.scan(self.root)
        relink.apply(self.root, links, own=[])
        skipped = [l for l in links if l.path == status]
        self.assertTrue(skipped and all(l.skipped for l in skipped))
        self.assertIn("(../ALPHA/tasks/fix-export.md)", self.read(status))
        relink.apply(self.root, relink.scan(self.root), own=["context/projects/BETA"])
        self.assertIn("(../ALPHA/tasks/_archive/fix-export.md)", self.read(status))

    def test_file_being_moved_is_the_callers_own_even_with_edits(self):
        self.write(ARCHIVED, self.read(ARCHIVED) + "closed: 2026-01-02\n")
        relink.apply(self.root, relink.scan(self.root), own=[])
        self.assertIn("(../../data/notes.md)", self.read(ARCHIVED))

    def test_moved_file_linking_a_task_archived_after_it(self):
        self.write("context/projects/BETA/tasks/other.md", "other\n")
        self.write(ARCHIVED, self.read(ARCHIVED) + "Also [other](../../BETA/tasks/other.md)\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "both")
        os.makedirs(os.path.join(self.root, "context/projects/BETA/tasks/_archive"))
        git(self.root, "mv", "context/projects/BETA/tasks/other.md",
            "context/projects/BETA/tasks/_archive/other.md")
        link = self.by_place()[(ARCHIVED, 2)]
        self.assertEqual((link.kind, link.fix), ("moved", "../../../BETA/tasks/_archive/other.md"))

    def test_link_in_a_yaml_text_value_is_repaired_like_one_in_markdown(self):
        # A register row names the task that carries its repair in a text field. Archiving
        # the task left that link dead, because only Markdown was scanned (07.10.2026).
        register = "context/projects/ALPHA/data/register.yaml"
        self.write(register,
                   "rows:\n"
                   "  - id: sync\n"
                   "    repair: \"Run it again — see [the export task](../tasks/fix-export.md#done).\"\n"
                   "  - id: quoted\n"
                   "    quote: 'another file says: [its neighbour](neighbour-of-that-file.md)'\n")
        self.write("context/projects/ALPHA/data/short.yml", "note: [task](../tasks/fix-export.md)\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "register")
        found = sorted((l.path, l.line, l.kind, l.fix) for l in relink.scan(self.root)
                       if l.path.endswith((".yaml", ".yml")))
        self.assertEqual(found, [
            ("context/projects/ALPHA/data/register.yaml", 3, "archived",
             "../tasks/_archive/fix-export.md#done"),
            ("context/projects/ALPHA/data/short.yml", 1, "archived",
             "../tasks/_archive/fix-export.md"),
        ])
        relink.apply(self.root, relink.scan(self.root), own=[])
        text = self.read(register)
        self.assertIn("[the export task](../tasks/_archive/fix-export.md#done).\"\n", text)
        # A quotation resolves from the file it was taken from: dead here, and not reported.
        self.assertIn("[its neighbour](neighbour-of-that-file.md)", text)
        self.assertEqual(relink.scan(self.root), [])

    def test_entries_of_the_sources_header_are_read_as_links(self):
        # A note made from raw material names its originals in `zrodla`; an original that
        # moved leaves the note pointing nowhere, exactly like a link. An intake reference
        # and a URL are not paths, and the same words in the body are not the header.
        kept = "context/projects/ALPHA/archive/2026-10-09-transcript.md"
        self.write(kept, "transcript\n")
        self.write("context/projects/ALPHA/data/findings.md",
                   "---\n"
                   "description: what the call settled\n"
                   "zrodla:\n"
                   f"  - {kept}\n"
                   "  - \"context/projects/ALPHA/archive/gone call.md\"  # moved\n"
                   "  - przyjecie:EV-20261009T101500.000Z-alice-k3x9\n"
                   "  - https://example.com/call\n"
                   "updated: 2026-10-09\n"
                   "---\n"
                   "zrodla:\n"
                   "  - context/projects/ALPHA/archive/not-a-header.md\n")
        self.write("context/projects/ALPHA/data/flow.md",
                   f"---\nzrodla: [{kept}, gone.md]\n---\n")
        self.write("context/projects/ALPHA/data/scalar.md", "---\nzrodla: 'gone-too.md'\n---\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "notes")
        dead = [l for l in relink.scan(self.root, ["context/projects/ALPHA/data"])
                if l.kind == "dead" and l.path != "context/projects/ALPHA/data/notes.md"]
        self.assertEqual(sorted((l.path, l.line, l.target) for l in dead), [
            ("context/projects/ALPHA/data/findings.md", 5,
             "context/projects/ALPHA/archive/gone call.md"),
            ("context/projects/ALPHA/data/flow.md", 2, "gone.md"),
            ("context/projects/ALPHA/data/scalar.md", 2, "gone-too.md"),
        ])
        # The span is the value alone — a repair rewrites it inside its quotes.
        for link in dead:
            line = self.read(link.path).split("\n")[link.line - 1]
            self.assertEqual(line[link.col:link.end], link.target)

    def test_a_sources_entry_is_retargeted_and_led_from_the_repository_root(self):
        # `zrodla` is a path from the repository root — the inbox tool writes it so and its
        # `source` command reads it so — while --retarget wrote it relative to the note, the
        # way it writes a link, and the entry it repaired led `source` nowhere (09.10.2026).
        archive = "context/projects/ALPHA/archive"
        note = "context/projects/ALPHA/data/call.md"
        for name in ("call.md", "call-2.md", "2026/renamed.md"):
            self.write(f"{archive}/{name}", "transcript\n")
        self.write(note, "---\nzrodla:\n"
                         f"  - {archive}/old.md\n"
                         f"  - '{archive}/old-2.md'\n"
                         f"  - {archive}/renamed.md\n"
                         "---\n"
                         "Body: [the call](../archive/old-3.md)\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "call")
        links = relink.scan(self.root, [note])
        lead = [l for l in links if l.target == f"{archive}/renamed.md"][0]
        self.assertEqual(lead.hint, f"the only file named `renamed.md`: `{archive}/2026/renamed.md`")
        relink.retarget(self.root, links, [
            (f"{archive}/old.md", f"{archive}/call.md"),   # NEW given from the root
            (f"{archive}/old-2.md", "../archive/call-2.md"),  # NEW given from the note
            ("../archive/old-3.md", f"{archive}/call.md"),  # a link in the body, as before
            (f"{archive}/renamed.md", "../archive/never.md"),  # refused
        ])
        relink.apply(self.root, links, own=[], kinds=("retargeted",))
        text = self.read(note)
        self.assertIn(f"  - {archive}/call.md\n  - '{archive}/call-2.md'\n", text)
        self.assertIn("[the call](../archive/call.md)", text)
        self.assertIn(f"  - {archive}/renamed.md\n", text)
        self.assertIn("neither from the repository root", lead.skipped)

    def test_apply_keeps_a_sources_entry_written_from_the_root(self):
        note = "context/projects/ALPHA/data/from-task.md"
        self.write(note, f"---\nzrodla:\n  - {TASK}\n---\n")
        git(self.root, "add", note)
        git(self.root, "commit", "-qm", "note")
        link = self.by_place()[(note, 3)]
        self.assertEqual((link.kind, link.fix), ("archived", ARCHIVED))
        relink.apply(self.root, relink.scan(self.root, [note]), own=[])
        self.assertIn(f"  - {ARCHIVED}\n", self.read(note))

    def test_task_moved_back_out_of_the_archive(self):
        self.write("context/projects/ALPHA/tasks/live.md", "live\n")
        self.write("context/projects/ALPHA/data/back.md",
                   "[live](../tasks/_archive/live.md)\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "more")
        link = self.by_place()[("context/projects/ALPHA/data/back.md", 1)]
        self.assertEqual((link.kind, link.fix), ("unarchived", "../tasks/live.md"))

    def test_link_in_a_yaml_value_is_repointed_after_an_archive_move(self):
        # A register keeps Markdown links in its text values; archiving the task one of
        # them points at left the link dead, because only Markdown was scanned.
        register = "data/register.yaml"
        self.write(register,
                   "- id: export-fault\n"
                   "  repair: >-\n"
                   "    Fixed by [the export task](../context/projects/ALPHA/tasks/fix-export.md)"
                   " (EX-1).\n"
                   "  quote: 'per [`contract.md`](contract.md) §0'\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "register")
        links = {(l.path, l.line): l for l in relink.scan(self.root) if l.path == register}
        self.assertEqual([(l.kind, l.fix) for l in links.values()],
                         [("archived", "../context/projects/ALPHA/tasks/_archive/fix-export.md")],
                         "a dead link no move explains is not reported in a data file")
        relink.apply(self.root, relink.scan(self.root), own=[])
        self.assertIn("(../context/projects/ALPHA/tasks/_archive/fix-export.md)",
                      self.read(register))
        self.assertIn("[`contract.md`](contract.md)", self.read(register))
        self.assertFalse([l for l in relink.scan(self.root) if l.path == register])

    def test_dead_link_gets_a_lead_but_no_repair(self):
        self.write("context/projects/ALPHA/tasks/sibling.md",
                   "[board](../BETA/status.md)\n[gone](../data/never-existed.md)\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "dead")
        links = self.by_place()
        wrong_depth = links[("context/projects/ALPHA/tasks/sibling.md", 1)]
        self.assertEqual(wrong_depth.kind, "dead")
        self.assertIn("../../BETA/status.md", wrong_depth.hint)
        self.assertIn("no tracked file",
                      links[("context/projects/ALPHA/tasks/sibling.md", 2)].hint)
        relink.apply(self.root, list(links.values()), own=[])
        self.assertIn("(../BETA/status.md)",
                      self.read("context/projects/ALPHA/tasks/sibling.md"))

    def test_lead_to_the_only_file_of_that_name_is_written_as_a_link_would_be(self):
        # A backslash on Windows made the lead look unlike the link it answers, and a
        # reader comparing the two took the same path for a different one.
        self.write("context/projects/BETA/data/spec.md", "spec\n")
        self.write("context/projects/ALPHA/tasks/sibling.md", "[spec](spec.md)\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "dead")
        link = self.by_place()[("context/projects/ALPHA/tasks/sibling.md", 1)]
        self.assertEqual(link.hint, "the only file named `spec.md`: `../../BETA/data/spec.md`")

    def test_site_paths_ignored_files_and_footnotes_are_not_dead(self):
        self.write(".gitignore", "**/runs/*.json\n")
        self.write("context/projects/ALPHA/data/runs/r1.md",
                   "[quiz](/tools/label-quiz) · [raw](response.json)\n"
                   "[^1]: a footnote, not a link definition\n"
                   "[axis](../osie/<axis>.md) · [run]({run_id}/run.md)\n")
        self.write("context/projects/ALPHA/data/runs/_TEMPLATE.run.md", "[prompt](prompt.txt)\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "runs")
        self.assertFalse([l for l in relink.scan(self.root) if "runs/" in l.path])

    def test_code_span_wrapped_onto_the_next_line_is_not_a_link(self):
        self.write("context/projects/ALPHA/data/example.md",
                   "Write it as `see\n[file](nowhere-path) here` in prose.\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "example")
        self.assertFalse([l for l in relink.scan(self.root) if l.path.endswith("example.md")])

    def test_link_into_an_ignored_directory_absent_from_this_checkout(self):
        self.write(".gitignore", "**/scores/\n")
        self.write("context/projects/ALPHA/data/verdict.md",
                   "[all scores](scores/) · [one sheet](scores/sheet.csv)\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "verdict")
        self.assertFalse([l for l in relink.scan(self.root) if l.path.endswith("verdict.md")])

    def test_build_output_is_checked_at_its_source(self):
        release = "context/projects/ALPHA/deliverables/release"
        self.write(".gitattributes", f"{release}/[0-9][0-9]-*.md linguist-generated=true\n")
        self.write(f"{release}/01-guide.md", "[notes](../data/notes.md)\n")
        self.write(f"{release}/README.md", "[notes](../data/notes.md)\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "release")
        dead = {l.path for l in relink.scan(self.root) if l.kind == "dead"}
        self.assertNotIn(f"{release}/01-guide.md", dead)
        self.assertIn(f"{release}/README.md", dead)

    def test_retarget_carries_out_a_decision_and_checks_it(self):
        self.write("context/projects/ALPHA/data/_index.md", "index\n")
        self.write("context/projects/ALPHA/data/prompts/p1.md",
                   "[i](_index.md) [n](../old-notes.md) [x](gone.md)\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "prompts")
        links = relink.scan(self.root, ["context/projects/ALPHA/data/prompts"])
        relink.retarget(self.root, links, [
            ("_index.md", "../_index.md"),                               # relative
            ("../old-notes.md", "context/projects/ALPHA/data/notes.md"),  # root path
            ("gone.md", "../still-gone.md"),                             # refused
        ])
        relink.apply(self.root, links, own=[], kinds=("retargeted",))
        text = self.read("context/projects/ALPHA/data/prompts/p1.md")
        self.assertIn("[i](../_index.md)", text)
        self.assertIn("[n](../notes.md)", text)
        self.assertIn("[x](gone.md)", text)
        refused = [l for l in links if l.target == "gone.md"][0]
        self.assertEqual(refused.kind, "dead")
        self.assertIn("exists neither", refused.skipped)

    def test_retarget_to_the_last_version_of_a_deleted_file(self):
        log, order = "context/projects/ALPHA/data/log.md", "context/projects/ALPHA/data/order.md"
        self.write(order, "Do the thing.\n")
        self.write(log, "Order: [order.md](order.md) · plan: [plan.md](plan.md)\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "order")
        before = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.root, check=True,
                                capture_output=True, text=True, encoding="utf-8").stdout.strip()
        git(self.root, "rm", "-q", order)
        git(self.root, "commit", "-qm", "carried out")
        blob = f"https://example.com/org/repo/blob/{before}"
        links = relink.scan(self.root, [log])
        relink.retarget(self.root, links, [
            ("order.md", f"{blob}/{order}"),                             # held: written
            ("plan.md", f"{blob}/context/projects/ALPHA/data/plan.md"),  # never held: refused
        ])
        relink.apply(self.root, links, own=[], kinds=("retargeted",))
        text = self.read(log)
        self.assertIn(f"[order.md]({blob}/{order})", text)
        self.assertIn("[plan.md](plan.md)", text)


class OtherArchiveFolderTest(unittest.TestCase):
    """A folder other than `tasks/` archived the same way — its closed files in its own
    `_archive/` — breaks its links the same way, and the same proof repairs them."""

    CHORE = "chores/clean-up.md"
    ARCHIVED = "chores/_archive/clean-up.md"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        git(self.root, "init", "-q")
        self.write("tools/guide.md", "guide\n")
        self.write(self.CHORE, "See [the guide](../tools/guide.md) and [root](tools/guide.md).\n")
        self.write("notes.md", "Chore: [clean-up](chores/clean-up.md)\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "init")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_moved_with_git_both_halves_are_repairs(self):
        os.makedirs(os.path.join(self.root, "chores/_archive"))
        git(self.root, "mv", self.CHORE, self.ARCHIVED)
        links = {(l.path, l.target): l for l in relink.scan(self.root)}
        inbound = links[("notes.md", "chores/clean-up.md")]
        self.assertEqual((inbound.kind, inbound.fix), ("archived", "chores/_archive/clean-up.md"))
        outbound = links[(self.ARCHIVED, "../tools/guide.md")]
        self.assertEqual((outbound.kind, outbound.fix), ("moved", "../../tools/guide.md"))
        self.assertNotIn((self.ARCHIVED, "tools/guide.md"), links)   # read from the root: alive
        self.assertTrue(relink.unread_by_default(self.ARCHIVED))

    def test_a_file_written_into_the_archive_gets_its_links_rewritten_on_the_way(self):
        with open(os.path.join(self.root, self.CHORE), encoding="utf-8") as fh:
            text = fh.read()
        moved, n = relink.moved_text(self.root, self.ARCHIVED, text)
        self.assertEqual(n, 1)
        self.assertEqual(moved, "See [the guide](../../tools/guide.md) and [root](tools/guide.md).\n")
        self.assertEqual(relink.moved_text(self.root, self.ARCHIVED, moved), (moved, 0))

    def test_an_archive_at_the_root_is_not_a_folder_archive(self):
        self.assertFalse(relink.in_archive("_archive/x.md"))
        self.assertFalse(relink.in_archive("a/_archive/_archive/x.md"))
        self.assertTrue(relink.in_archive("a/_archive/x.md"))


class NameTakenInArchiveTest(unittest.TestCase):
    """A task archived under its id because the archive already held its name (the close pass,
    20.11). The archive then holds two files that were once `fix-export.md`, and a dead link to
    that name proves neither: taking the plain name for the place it went points the link at
    the other task. Only the caller that made the move — and says so — proves where it went."""

    OLD = "context/projects/ALPHA/tasks/_archive/fix-export.md"
    TASK = "context/projects/ALPHA/tasks/fix-export.md"
    NEW = "context/projects/ALPHA/tasks/_archive/fix-export-ex-1.md"
    NOTES = "context/projects/ALPHA/data/notes.md"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        git(self.root, "init", "-q")
        self.write(self.OLD, "---\nid: OLD-7\n---\nOld task.\n")
        self.write(self.TASK, "---\nid: EX-1\n---\nNotes: [notes](../data/notes.md)\n")
        self.write(self.NOTES, "Task: [EX-1](../tasks/fix-export.md)\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "init")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def link(self, moves=None, src=None, target="../tasks/fix-export.md"):
        links = {(l.path, l.target): l for l in relink.scan(self.root, moves=moves)}
        return links[(src or self.NOTES, target)]

    def test_the_callers_move_proves_the_new_name(self):
        git(self.root, "mv", self.TASK, self.NEW)
        inbound = self.link(moves={self.TASK: self.NEW})
        self.assertEqual((inbound.kind, inbound.fix), ("archived", "../tasks/_archive/fix-export-ex-1.md"))
        outbound = self.link(moves={self.TASK: self.NEW}, src=self.NEW, target="../data/notes.md")
        self.assertEqual((outbound.kind, outbound.fix), ("moved", "../../data/notes.md"))

    def test_without_the_callers_word_the_plain_name_proves_nothing(self):
        git(self.root, "mv", self.TASK, self.NEW)
        git(self.root, "commit", "-qm", "archived under its id")
        inbound = self.link()
        self.assertEqual(inbound.kind, "dead", "never the other task of that name")
        self.assertIsNone(inbound.lead)
        self.assertIn("fix-export-ex-1.md", inbound.hint)
        self.assertIn("_archive/fix-export.md", inbound.hint)

    def test_a_twin_named_by_the_number_alone_counts_too(self):
        """The two hand repairs of 17.11 and 20.11 put the number of the id alone in the name."""
        twin = "context/projects/ALPHA/tasks/_archive/fix-export-1.md"
        git(self.root, "mv", self.TASK, twin)
        git(self.root, "commit", "-qm", "archived under its number")
        self.assertEqual(self.link().kind, "dead")

    def test_a_file_whose_name_only_starts_alike_is_no_twin(self):
        self.write("context/projects/ALPHA/tasks/_archive/fix-export-later.md", "---\nid: EX-5\n---\n")
        os.remove(os.path.join(self.root, self.OLD))
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "an unrelated task of a similar name")
        git(self.root, "mv", self.TASK, self.OLD)
        inbound = self.link()
        self.assertEqual((inbound.kind, inbound.fix), ("archived", "../tasks/_archive/fix-export.md"))


class MovedIntoSubfolderTest(unittest.TestCase):
    """Files moved with `git mv` one folder down, into an ordinary subfolder — not an archive.

    On 13.10.2026 four notes went from `data/` into `data/rozmowy-walidacyjne/`. `--apply`
    proved nothing (it knew only archive moves), so a script read each dead link's lead out
    of the prose hint — the last backticked token. For "`../x.md` resolves (one `../` more)"
    that token is `../`: eleven links became `](../)`, and the check after the move called
    them alive, because `../` is a folder that exists."""

    DATA = "dept/data"
    NEW = "dept/data/talks"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        git(self.root, "init", "-q")
        self.write(f"{self.DATA}/positioning.md", "positioning\n")
        self.write(f"{self.DATA}/contacts.md",
                   "See [`positioning.md`](positioning.md#icp) and [the talk](talk-1.md).\n")
        self.write(f"{self.DATA}/talk-1.md", "Row: [contacts](contacts.md)\n")
        self.write("dept/tasks/follow-up.md", "List: [contacts](../data/contacts.md)\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "init")
        os.makedirs(os.path.join(self.root, self.NEW))
        git(self.root, "mv", f"{self.DATA}/contacts.md", f"{self.DATA}/talk-1.md", f"{self.NEW}/")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def read(self, rel):
        with open(os.path.join(self.root, rel), encoding="utf-8") as fh:
            return fh.read()

    def test_a_staged_move_is_repaired_on_both_sides(self):
        links = {(l.path, l.target): l for l in relink.scan(self.root)}
        outbound = links[(f"{self.NEW}/contacts.md", "positioning.md#icp")]
        self.assertEqual((outbound.kind, outbound.fix), ("renamed", "../positioning.md#icp"))
        inbound = links[("dept/tasks/follow-up.md", "../data/contacts.md")]
        self.assertEqual((inbound.kind, inbound.fix), ("renamed", "../data/talks/contacts.md"))
        # moved together, the two notes still find each other: nothing to report
        self.assertNotIn((f"{self.NEW}/contacts.md", "talk-1.md"), links)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(relink.main(["--root", self.root, "--apply"]), 0)
        self.assertIn("[`positioning.md`](../positioning.md#icp)", self.read(f"{self.NEW}/contacts.md"))
        self.assertIn("(../data/talks/contacts.md)", self.read("dept/tasks/follow-up.md"))
        self.assertEqual(relink.scan(self.root), [])

    def test_the_automatic_kinds_leave_a_staged_move_alone(self):
        # The close pass writes REPAIRABLE on its own after a commit; somebody's move in
        # progress is not its business, so a staged rename is a kind of its own.
        self.assertNotIn("renamed", relink.REPAIRABLE)

    def test_the_lead_is_a_field_not_only_prose(self):
        git(self.root, "commit", "-qm", "moved")       # committed: no staged rename to prove it
        link = {(l.path, l.target): l for l in relink.scan(self.root)}[
            (f"{self.NEW}/contacts.md", "positioning.md#icp")]
        self.assertEqual((link.kind, link.fix), ("dead", None))
        self.assertEqual(link.lead, "../positioning.md#icp")      # anchor kept, as in `fix`
        self.assertEqual(link.as_dict()["lead"], "../positioning.md#icp")
        # How the 13.10 script read it: the last backticked token of the prose — a bare `../`.
        self.assertEqual(re.findall(r"`([^`]+)`", link.hint)[-1], "../")

    def test_a_link_left_pointing_at_its_own_folder_is_reported(self):
        git(self.root, "commit", "-qm", "moved")
        note = f"{self.NEW}/contacts.md"
        lead = {(l.path, l.target): l for l in relink.scan(self.root)}[(note, "positioning.md#icp")]
        written = re.findall(r"`([^`]+)`", lead.hint)[-1]          # the 13.10 reading
        text = self.read(note).replace("(positioning.md#icp)", f"({written})")
        self.write(note, text + "Folder: [`talks/`](./) · up: [`../`](../) · [data](../)\n"
                                "Talk: [the talk note](../)\n")
        git(self.root, "commit", "-qam", "repaired by the hint")
        dead = {(l.line, l.target): l for l in relink.scan(self.root) if l.path == note}
        # the folder named by the link text, or by the target itself, is a link to a folder
        self.assertEqual(sorted(dead), [(1, "../"), (3, "../")])
        self.assertEqual(dead[(1, "../")].kind, "dead")
        self.assertIn("folder `dept/data/`", dead[(1, "../")].hint)


class PathWithDiacriticsTest(unittest.TestCase):
    """A file under a directory with a space and a diacritic is scanned like any other.

    Git names files in UTF-8; decoded with the system code page instead (cp1250 on a Polish
    Windows), `Baza kontaktów` came back as `Baza kontaktĂłw`, a path that does not exist,
    and the file was silently left out of the scan. The interpreter's UTF-8 mode hides that, so the tool
    runs here without it — with a local encoding other than UTF-8."""

    DIR = "Baza kontaktów"

    def setUp(self):
        self.env = dict(os.environ, PYTHONUTF8="0", PYTHONIOENCODING="utf-8")
        if os.name != "nt":
            self.env.update(LC_ALL="C", PYTHONCOERCECLOCALE="0")
        probe = subprocess.run([sys.executable, "-c", "import locale, sys; print("
                                "locale.getpreferredencoding(False), sys.getfilesystemencoding())"],
                               capture_output=True, text=True, encoding="utf-8", env=self.env)
        local, fs = (codecs.lookup(e).name for e in probe.stdout.split())
        if local == "utf-8" or fs != "utf-8":
            self.skipTest(f"no way to force a local encoding other than UTF-8 over a UTF-8 "
                          f"file system here (local: {local}, file system: {fs})")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        git(self.root, "init", "-q")
        path = os.path.join(self.root, self.DIR, "notes.md")
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("[gone](never-existed.md)\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "init")

    def tearDown(self):
        self.tmp.cleanup()

    def test_dead_link_in_a_file_under_the_path_is_reported(self):
        tool = os.path.join(os.path.dirname(os.path.abspath(__file__)), "relink.py")
        r = subprocess.run([sys.executable, tool, "--json", "--root", self.root],
                           capture_output=True, text=True, encoding="utf-8", env=self.env)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        links = json.loads(r.stdout)["links"]
        self.assertEqual([(l["path"], l["kind"]) for l in links],
                         [(f"{self.DIR}/notes.md", "dead")], r.stderr)


if __name__ == "__main__":
    unittest.main()
