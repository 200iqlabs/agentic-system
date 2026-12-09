"""Tests for check #35, the size of the files an agent reads.
Run with `tools/py -m unittest tools/context-lint/test_file_size_lint.py`.

What is checked: which thing claims a file (an exemption, a kind of file, the general limit, in that
order), the three levels of a finding (over the limit, in the warning band, under it), what a known
exceedance does and does not excuse, that a settings file with a hole in it is an ERROR and not a
clean run, and that the repository's own `file_size.yaml` loads without a single configuration
finding. A check that fails in silence reads exactly like a clean repository.
"""

import os
import sys
import tempfile
import textwrap
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lint  # noqa: E402

REAL_SETTINGS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "file_size.yaml")

KIND = {"id": "index", "files": ["**/_index.md"], "max": 100, "reason": "an index is read whole",
        "cleanup": "split it by round"}
SETTINGS = {
    "kinds": [
        {"id": "registry-index", "files": ["registry/task-index.md"], "max": 1000,
         "reason": "read by a filter", "cleanup": "change the generator"},
        KIND,
        {"id": "task", "files": ["**/tasks/*.md"], "exclude": ["**/tasks/_archive/**", "**/tasks/_*.md"],
         "max": 100, "reason": "read whole", "cleanup": "move the log to data/"},
    ],
    "exempt": [{"files": ["**/archive/**", "outputs/**"], "reason": "sealed or not context"}],
    "catch_all": {"id": "catch-all", "max": 200, "extensions": [".md", ".yaml"],
                  "long_by_nature": ".claude/rules/long-files.md", "reason": "a file the agent opens",
                  "cleanup": "split it into a note and details"},
}
SELF = '  - "file_size.yaml"\n'   # the settings are a .yaml of the temporary repository too
DEFAULT_LONG_FILES = '---\npaths:\n' + SELF + '---\n# long\n'
LONG_FILES = '---\npaths:\n' + SELF + '  - "data/registers/**"\n  - "rules.yaml"\n---\n# long\n'


class FileSize(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self._saved_root = lint.REPO_ROOT
        lint.REPO_ROOT = self.root
        self.addCleanup(setattr, lint, "REPO_ROOT", self._saved_root)
        self.write(".claude/rules/long-files.md", DEFAULT_LONG_FILES)

    def write(self, rel, text="", binary=None):
        path = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if binary is not None:
            with open(path, "wb") as fh:
                fh.write(binary)
        else:
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)

    def settings(self, **overrides):
        import copy
        import yaml
        body = copy.deepcopy(SETTINGS)
        body.update(overrides)
        body = {k: v for k, v in body.items() if v is not None}
        self.write("file_size.yaml", yaml.safe_dump(body, allow_unicode=True))
        return {"file_size": "file_size.yaml"}

    def run_check(self, config=None, scope=None, **overrides):
        findings = []
        if config is None:
            config = self.settings(**overrides)
        scope_abs = os.path.join(self.root, *scope.split("/")) if scope else None
        lint.check_file_size(config, scope_abs, findings)
        for f in findings:
            self.assertEqual(f.check, "file-size")
        return findings

    def by_path(self, findings):
        return {f.path: f for f in findings}

    # --- levels -------------------------------------------------------------------

    def test_silent_when_the_config_has_no_pointer(self):
        self.write("a/_index.md", "x" * 500)
        self.assertEqual(self.run_check(config={}), [])

    def test_file_over_its_limit_is_an_error_with_the_numbers_the_target_and_the_way(self):
        self.write("a/_index.md", "x" * 130)
        [f] = self.run_check()
        self.assertEqual((f.level, f.path), ("ERROR", "a/_index.md"))
        for part in ("130 bytes > 100 (index)", "an index is read whole", "clean down to 70 bytes",
                     "not just under the limit", "split it by round"):
            self.assertIn(part, f.message)

    def test_file_at_the_limit_is_not_over_it_and_one_byte_under_ninety_percent_is_clean(self):
        self.write("a/_index.md", "x" * 100)
        self.write("b/_index.md", "x" * 90)
        found = self.by_path(self.run_check())
        self.assertEqual(found["a/_index.md"].level, "WARN")
        self.assertNotIn("b/_index.md", found)

    def test_file_in_the_warning_band_is_a_warn_that_names_the_share(self):
        self.write("a/_index.md", "x" * 95)
        [f] = self.run_check()
        self.assertEqual(f.level, "WARN")
        self.assertIn("95 bytes is 95% of the 100 limit (index)", f.message)
        self.assertIn("down to 70 bytes", f.message)

    def test_a_kind_can_be_a_warn_only(self):
        kinds = [dict(KIND, level="WARN")]
        self.write("a/_index.md", "x" * 130)
        [f] = self.run_check(kinds=kinds)
        self.assertEqual(f.level, "WARN")

    def test_clean_to_and_warn_at_are_settings(self):
        self.write("a/_index.md", "x" * 60)
        self.assertEqual(self.run_check(), [])
        [f] = self.run_check(warn_at=0.5, clean_to=0.4)
        self.assertIn("down to 40 bytes", f.message)

    def test_a_ratio_outside_zero_to_one_is_an_error_and_the_default_applies(self):
        self.write("a/_index.md", "x" * 130)
        findings = self.run_check(clean_to=1.5)
        config = [f for f in findings if f.path == "file_size.yaml"]
        self.assertEqual([f.level for f in config], ["ERROR"])
        self.assertIn("`clean_to`", config[0].message)
        self.assertIn("clean down to 70 bytes", self.by_path(findings)["a/_index.md"].message)

    def test_crlf_counts_as_one_line_break(self):
        self.write("a/_index.md", binary=b"x" * 40 + b"\r\n" + b"x" * 40 + b"\r\n")
        self.assertEqual(self.run_check(), [])
        self.write("b/_index.md", binary=b"x" * 40 + b"\r\n" + b"x" * 50 + b"\r\n")
        self.assertEqual([f.path for f in self.run_check()], ["b/_index.md"])

    # --- what claims a file ---------------------------------------------------------

    def test_the_first_kind_that_matches_takes_the_file(self):
        self.write("registry/task-index.md", "x" * 500)
        self.write("departments/D/_index.md", "x" * 500)
        found = self.by_path(self.run_check())
        self.assertNotIn("registry/task-index.md", found)
        self.assertIn("(index)", found["departments/D/_index.md"].message)

    def test_generated_and_archived_task_files_are_not_tasks(self):
        self.write("d/tasks/live.md", "x" * 150)
        self.write("d/tasks/_today.md", "x" * 150)
        self.write("d/tasks/_archive/old.md", "x" * 150)
        found = self.by_path(self.run_check())
        self.assertEqual(sorted(found), ["d/tasks/live.md"])
        self.assertIn("(task)", found["d/tasks/live.md"].message)

    def test_an_exemption_is_judged_before_a_kind_and_before_the_general_limit(self):
        self.write("d/archive/_index.md", "x" * 500)
        self.write("outputs/analysis.md", "x" * 500)
        self.assertEqual(self.run_check(), [])

    def test_general_limit_takes_a_readable_text_file_without_a_kind(self):
        self.write("d/data/note.md", "x" * 250)
        self.write("d/data/export.json", "x" * 250)
        self.write("d/data/table.csv", "x" * 250)
        [f] = self.run_check()
        self.assertEqual((f.level, f.path), ("ERROR", "d/data/note.md"))
        self.assertIn("250 bytes > 200 (catch-all)", f.message)

    def test_a_file_on_the_list_of_long_files_is_outside_the_general_limit(self):
        self.write(".claude/rules/long-files.md", LONG_FILES)
        self.write("data/registers/big.md", "x" * 500)
        self.write("rules.yaml", "x" * 500)
        self.write("d/data/note.md", "x" * 500)
        self.assertEqual([f.path for f in self.run_check()], ["d/data/note.md"])

    def test_a_deployment_lists_its_own_long_files_in_a_namesake_in_a_subfolder(self):
        self.write(".claude/rules/company/long-files.md", '---\npaths:\n  - "dept/data/big.yaml"\n---\n# ours\n')
        self.write("dept/data/big.yaml", "x" * 500)
        self.write("dept/data/other.yaml", "x" * 500)
        self.assertEqual([f.path for f in self.run_check()], ["dept/data/other.yaml"])

    def test_a_namesake_in_a_subfolder_without_paths_is_a_warn_and_lists_nothing(self):
        self.write(".claude/rules/company/long-files.md", "# no header\n")
        self.write("dept/data/big.yaml", "x" * 500)
        findings = self.run_check()
        self.assertEqual(sorted((f.level, f.path) for f in findings),
                         [("ERROR", "dept/data/big.yaml"), ("WARN", ".claude/rules/company/long-files.md")])

    def test_a_kind_still_applies_to_a_file_on_the_list_of_long_files(self):
        self.write(".claude/rules/long-files.md", '---\npaths:\n' + SELF + '  - "**/_index.md"\n---\n')
        self.write("a/_index.md", "x" * 130)
        self.assertEqual([f.path for f in self.run_check()], ["a/_index.md"])

    def test_list_of_long_files_that_cannot_be_read_is_a_warn_and_nothing_is_taken_as_long(self):
        os.remove(os.path.join(self.root, ".claude", "rules", "long-files.md"))
        self.write("rules.yaml", "x" * 500)
        findings = self.run_check()
        self.assertEqual(sorted((f.level, f.path) for f in findings),
                         [("ERROR", "file_size.yaml"), ("ERROR", "rules.yaml"), ("WARN", "file_size.yaml")])

    def test_no_general_limit_means_no_file_without_a_kind_is_measured(self):
        self.write("d/data/note.md", "x" * 5000)
        self.assertEqual(self.run_check(catch_all=None), [])

    # --- known exceedances ---------------------------------------------------------

    KNOWN = [{"task": "REPO-952", "reason": "the generator is changed in its task",
              "paths": ["registry/task-index.md", "a/_index.md"]}]

    def test_known_exceedance_is_a_terse_warn_with_its_task_and_its_numbers(self):
        self.write("a/_index.md", "x" * 130)
        [f] = [f for f in self.run_check(known_exceedances=self.KNOWN) if f.path == "a/_index.md"]
        self.assertEqual((f.level, f.path), ("WARN", "a/_index.md"))
        self.assertEqual(f.message, "known exceedance (REPO-952): 130 bytes > 100 (index)")

    def test_known_exceedance_does_not_hide_a_neighbour(self):
        self.write("a/_index.md", "x" * 130)
        self.write("b/_index.md", "x" * 130)
        found = self.by_path(self.run_check(known_exceedances=self.KNOWN))
        self.assertEqual((found["a/_index.md"].level, found["b/_index.md"].level), ("WARN", "ERROR"))

    def test_known_exceedance_whose_file_fits_now_is_reported_to_be_dropped(self):
        self.write("a/_index.md", "x" * 50)
        [f] = [f for f in self.run_check(known_exceedances=self.KNOWN) if "fits its limit" in f.message]
        self.assertEqual((f.level, f.path), ("WARN", "file_size.yaml"))
        self.assertIn("`a/_index.md`", f.message)

    def test_known_exceedance_that_names_no_file_is_reported(self):
        messages = [f.message for f in self.run_check(known_exceedances=self.KNOWN)]
        self.assertTrue(any("`a/_index.md` names no file" in m for m in messages))

    def test_known_exceedance_with_no_task_or_no_reason_excuses_nothing(self):
        self.write("a/_index.md", "x" * 130)
        for broken in ({"reason": "r", "paths": ["a/_index.md"]},
                       {"task": "REPO-1", "paths": ["a/_index.md"]}):
            findings = self.run_check(known_exceedances=[broken])
            self.assertEqual(sorted((f.level, f.path) for f in findings),
                             [("ERROR", "a/_index.md"), ("WARN", "file_size.yaml")])

    # --- the README of a tool: a limit in characters ---------------------------

    README = {"id": "tool-readme", "unit": "chars", "max": 100,
              "files": ["tools/*/README.md", "departments/*/tools/*/README.md", "company/tools/*/README.md"],
              "exclude": ["tools/_*/README.md", "departments/*/tools/_*/README.md", "company/tools/_*/README.md"],
              "reason": "four parts, the rest in the specification", "cleanup": "move the rest to SPEC.md"}
    README_KNOWN = [{"task": "T-2196", "reason": "found over the limit on the day the limit came in",
                     "paths": ["tools/old/README.md"]}]

    def readme_kinds(self):
        return [self.README] + SETTINGS["kinds"]

    def test_tool_readme_under_its_limit_is_clean(self):
        self.write("tools/a/README.md", "x" * 90)
        self.assertEqual(self.run_check(kinds=self.readme_kinds()), [])

    def test_tool_readme_over_its_limit_is_an_error_in_characters(self):
        self.write("tools/a/README.md", "x" * 130)
        [f] = self.run_check(kinds=self.readme_kinds())
        self.assertEqual((f.level, f.path), ("ERROR", "tools/a/README.md"))
        for part in ("130 characters > 100 (tool-readme)", "clean down to 70 characters", "move the rest to SPEC.md"):
            self.assertIn(part, f.message)
        self.assertNotIn("bytes", f.message)

    def test_tool_readme_in_the_warning_band_names_characters(self):
        self.write("tools/a/README.md", "x" * 95)
        [f] = self.run_check(kinds=self.readme_kinds())
        self.assertEqual(f.level, "WARN")
        self.assertIn("95 characters is 95% of the 100 limit (tool-readme)", f.message)
        self.assertIn("down to 70 characters", f.message)

    def test_tool_readme_on_the_inventory_is_a_warn_with_its_numbers_and_a_new_one_is_an_error(self):
        self.write("tools/old/README.md", "x" * 130)
        self.write("tools/new/README.md", "x" * 130)
        found = self.by_path(self.run_check(kinds=self.readme_kinds(), known_exceedances=self.README_KNOWN))
        self.assertEqual(found["tools/old/README.md"].level, "WARN")
        self.assertEqual(found["tools/old/README.md"].message,
                         "known exceedance (T-2196): 130 characters > 100 (tool-readme)")
        self.assertEqual(found["tools/new/README.md"].level, "ERROR")

    def test_tool_readme_on_the_inventory_that_fits_now_is_reported_to_be_dropped(self):
        self.write("tools/old/README.md", "x" * 50)
        [f] = self.run_check(kinds=self.readme_kinds(), known_exceedances=self.README_KNOWN)
        self.assertEqual((f.level, f.path), ("WARN", "file_size.yaml"))
        self.assertIn("`tools/old/README.md` fits its limit now", f.message)

    def test_polish_text_is_counted_in_characters_not_in_bytes(self):
        text = "żółć" * 20                       # 80 characters, 160 bytes
        self.assertEqual((len(text), len(text.encode("utf-8"))), (80, 160))
        self.write("tools/a/README.md", text)
        self.write("departments/D/tools/b/README.md", "żółć" * 30)   # 120 characters, 240 bytes
        found = self.by_path(self.run_check(kinds=self.readme_kinds(), catch_all=None))
        self.assertNotIn("tools/a/README.md", found)
        self.assertIn("120 characters > 100 (tool-readme)", found["departments/D/tools/b/README.md"].message)

    def test_a_kind_in_characters_counts_crlf_as_one_and_the_header_too(self):
        self.write("tools/a/README.md", "---\nd: ż\n---\n" + "x" * 88)          # 13 of the header + 88 = 101
        [f] = self.run_check(kinds=self.readme_kinds())
        self.assertIn("101 characters > 100 (tool-readme)", f.message)
        os.remove(os.path.join(self.root, "tools", "a", "README.md"))
        self.write("tools/b/README.md", binary=b"x" * 49 + b"\r\n" + b"x" * 49 + b"\r\n")
        self.write("tools/c/README.md", binary=b"x" * 49 + b"\r\n" + b"x" * 50 + b"\r\n")
        found = self.by_path(self.run_check(kinds=self.readme_kinds()))
        self.assertEqual(found["tools/b/README.md"].level, "WARN")              # 100: at the limit
        self.assertEqual(found["tools/c/README.md"].level, "ERROR")             # 101

    def test_bytes_that_are_not_text_do_not_stop_a_kind_in_characters(self):
        self.write("tools/a/README.md", binary=b"\xff\xfe" + b"x" * 200)
        [f] = self.run_check(kinds=self.readme_kinds())
        self.assertIn("202 characters > 100 (tool-readme)", f.message)

    def test_the_other_kinds_still_count_bytes_beside_a_kind_in_characters(self):
        self.write("a/_index.md", "ż" * 60)        # 60 characters, 120 bytes
        [f] = self.run_check(kinds=self.readme_kinds())
        self.assertIn("120 bytes > 100 (index)", f.message)

    def test_tool_readme_is_the_readme_in_the_folder_of_the_tool_itself(self):
        for claimed in ("tools/a/README.md", "departments/D/tools/b/README.md", "company/tools/c/README.md"):
            self.write(claimed, "x" * 130)
        for general in ("tools/README.md", "company/tools/README.md", "departments/D/tools/README.md",
                        "tools/a/harness/README.md", "tools/_client/README.md", "tools/_client/sub/README.md",
                        "departments/D/tools/_vendor/README.md", "departments/D/data/tools/x/README.md"):
            self.write(general, "x" * 130)         # under the general limit of 200
        found = self.by_path(self.run_check(kinds=self.readme_kinds()))
        self.assertEqual(sorted(found), ["company/tools/c/README.md", "departments/D/tools/b/README.md",
                                         "tools/a/README.md"])

    def test_a_readme_in_a_tools_folder_called_tasks_is_a_tool_readme_not_a_task(self):
        self.write("tools/tasks/README.md", "x" * 95)
        [f] = self.run_check(kinds=self.readme_kinds())
        self.assertIn("(tool-readme)", f.message)

    def test_a_unit_that_is_not_bytes_or_chars_is_an_error_and_the_kind_is_skipped(self):
        self.write("tools/a/README.md", "x" * 130)
        [f] = self.run_check(kinds=[dict(self.README, unit="words")], catch_all=None)
        self.assertEqual((f.level, f.path), ("ERROR", "file_size.yaml"))
        self.assertIn("`unit` 'words' is not bytes or chars", f.message)

    # --- a settings file with a hole in it -------------------------------------------

    def test_a_kind_without_a_cleanup_or_with_a_bad_max_is_an_error_and_is_skipped(self):
        self.write("a/_index.md", "x" * 130)
        bad = [{"id": "index", "files": ["**/_index.md"], "max": 100, "reason": "r"},
               {"id": "other", "files": ["**/*.md"], "max": "big", "reason": "r", "cleanup": "c"}]
        findings = self.run_check(kinds=bad, catch_all=None)
        self.assertEqual(sorted(f.level for f in findings), ["ERROR", "ERROR"])
        self.assertTrue(all(f.path == "file_size.yaml" for f in findings))
        joined = " ".join(f.message for f in findings)
        self.assertIn("no `cleanup`", joined)
        self.assertIn("not a positive whole number", joined)

    def test_a_kind_without_files_is_an_error_and_is_skipped(self):
        [f] = self.run_check(kinds=[{"id": "index", "max": 100, "reason": "r", "cleanup": "c"}], catch_all=None)
        self.assertIn("kind `index` has no `files`", f.message)

    def test_an_exemption_without_a_reason_is_ignored_and_reported(self):
        self.write("outputs/analysis.md", "x" * 500)
        findings = self.run_check(exempt=[{"files": ["outputs/**"]}])
        self.assertEqual(sorted((f.level, f.path) for f in findings),
                         [("ERROR", "outputs/analysis.md"), ("WARN", "file_size.yaml")])

    def test_settings_that_cannot_be_read_are_one_error_and_not_a_clean_run(self):
        self.write("file_size.yaml", "kinds: [unclosed\n")
        [f] = self.run_check(config={"file_size": "file_size.yaml"})
        self.assertEqual((f.level, f.path), ("ERROR", "file_size.yaml"))
        self.assertIn("could not be read", f.message)
        [f] = self.run_check(config={"file_size": "missing.yaml"})
        self.assertEqual((f.level, f.path), ("ERROR", "missing.yaml"))

    def test_settings_that_are_not_a_mapping_are_an_error(self):
        self.write("file_size.yaml", "- a\n- b\n")
        [f] = self.run_check(config={"file_size": "file_size.yaml"})
        self.assertIn("not a mapping", f.message)

    # --- scope -----------------------------------------------------------------------

    def test_a_scoped_run_reports_only_its_own_files_and_the_settings_only_when_it_covers_them(self):
        self.write("a/_index.md", "x" * 130)
        self.write("b/_index.md", "x" * 130)
        findings = self.run_check(scope="a", known_exceedances=[
            {"task": "REPO-1", "reason": "r", "paths": ["b/_index.md", "gone/_index.md"]}])
        self.assertEqual([(f.level, f.path) for f in findings], [("ERROR", "a/_index.md")])

    # --- the repository's own settings -----------------------------------------------

    def test_the_repositorys_settings_load_without_a_configuration_finding(self):
        findings = self.run_check(config={"file_size": REAL_SETTINGS})
        self.assertEqual([f.message for f in findings if f.path == lint.rel(REAL_SETTINGS)
                          and "names no file" not in f.message], [])

    @unittest.skip("(b) sprawdza wzorce limitów rozmiaru naszego repozytorium (rodzaj `tool-readme`, nasze foldery); tu konfiguracja jest startowa")
    def test_every_pattern_of_the_repositorys_settings_matches_what_it_was_written_for(self):
        import yaml
        with open(REAL_SETTINGS, encoding="utf-8") as fh:
            settings = yaml.safe_load(fh)
        kinds = {k["id"]: lint._glob_matcher(k["files"]) for k in settings["kinds"]}
        exclude = {k["id"]: lint._glob_matcher(k.get("exclude")) for k in settings["kinds"]}
        self.assertTrue(kinds["index"]("departments/D/projects/P/data/x/_index.md"))
        self.assertTrue(kinds["index"]("_index.md"))
        self.assertTrue(kinds["catalog"]("departments/D/catalog.md"))
        self.assertTrue(kinds["decision-register-view"]("departments/D/data/rejestr-decyzji.md"))
        self.assertTrue(kinds["registry-index"]("registry/task-index.md"))
        self.assertFalse(kinds["registry-index"]("registry/decisions/_index.md"), "the series index is read by scripts only (REPO-952)")
        self.assertTrue(kinds["status"]("departments/D/projects/P/status.md"))
        self.assertTrue(kinds["task"]("departments/D/tasks/x.md"))
        self.assertTrue(exclude["task"]("departments/D/tasks/_today.md"))
        self.assertTrue(exclude["task"]("departments/D/tasks/_archive/old.md"))
        self.assertFalse(kinds["task"]("departments/D/tasks/sub/deeper.md"))
        readme = lambda path: kinds["tool-readme"](path) and not exclude["tool-readme"](path)  # noqa: E731
        for tool in ("tools/context-lint/README.md", "tools/tasks/README.md",
                     "departments/SALES/tools/crm/README.md", "company/tools/budget/README.md"):
            self.assertTrue(readme(tool), tool)
        for other in ("tools/README.md", "company/tools/README.md", "departments/FABRYKA/tools/README.md",
                      "tools/_client/README.md", "tools/_neutral/README.md", "tools/_vendor/README.md",
                      "tools/_client/brudnopis/README.md",
                      "tools/template-update/migrations/README.md", "tools/context-lint/SPEC.md",
                      "departments/D/projects/P/tools/x/README.md"):
            self.assertFalse(readme(other), other)
        ids = [k["id"] for k in settings["kinds"]]
        self.assertLess(ids.index("tool-readme"), ids.index("task"),
                        "`tools/tasks/README.md` matches `**/tasks/*.md` too, and the first kind takes the file")
        [kind] = [k for k in settings["kinds"] if k["id"] == "tool-readme"]
        self.assertEqual((kind["unit"], kind["max"]), ("chars", 6000), "decision D5526: 6000 characters")
        exempt = [lint._glob_matcher(e["files"]) for e in settings["exempt"]]
        for sealed in ("departments/D/output/x.md", "departments/D/archive/x.md",
                       "departments/D/communication/x.md", "outputs/business/x.md",
                       "departments/D/status_archive.md", "company/meetings/2026-01-01-x-transkrypt.md",
                       "departments/D/projects/P/data/zrodla/x.txt", "departments/D/.template/tools/x.md",
                       "registry/decisions/_index.md"):
            self.assertTrue(any(m(sealed) for m in exempt), sealed)


class GlobRegex(unittest.TestCase):
    def test_double_star_slash_is_any_depth_including_none(self):
        m = lint._glob_matcher(["**/_index.md"])
        self.assertTrue(m("_index.md") and m("a/_index.md") and m("a/b/c/_index.md"))
        self.assertFalse(m("a/_index.mdx") or m("a/x_index.md"))

    def test_single_star_stays_inside_one_name(self):
        m = lint._glob_matcher(["**/tasks/*.md"])
        self.assertTrue(m("d/tasks/x.md"))
        self.assertFalse(m("d/tasks/sub/x.md"))

    def test_a_dot_and_other_regex_characters_are_literal(self):
        m = lint._glob_matcher(["a+b/c.md"])
        self.assertTrue(m("a+b/c.md"))
        self.assertFalse(m("aab/cxmd"))

    def test_double_star_at_the_end_takes_everything_below(self):
        m = lint._glob_matcher(["outputs/**"])
        self.assertTrue(m("outputs/a/b.md") and m("outputs/a.md"))
        self.assertFalse(m("other/outputs/a.md"))


if __name__ == "__main__":
    unittest.main()
