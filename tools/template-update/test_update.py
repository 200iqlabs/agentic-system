"""Tests for update.py — run with `tools/py -m unittest tools/template-update/test_update.py`.

Every test builds two real git repositories in a temporary directory: a template and a
knowledge base created from it. Nothing is mocked — the tool clones, compares and writes
exactly as it does for a user.
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import update  # noqa: E402
import yaml  # noqa: E402  (update.py needs it too; tools/py puts the bundled copy on the path)

UPDATE_CONFIG = """\
source: https://example.invalid/template
ref: main
paths:
  - tools/
  - skills/
  - .claude/commands/
keep:
  - tools/tasks/schema.yaml
  - tools/lint/config.yaml
  - tools/bridge/config.yaml
  - tools/template-update/config.yaml
compare:
  - CLAUDE.md
"""

TEMPLATE = {
    "CLAUDE.md": "rules v2\n",
    "README.md": "template readme\n",
    "context/projects/EXAMPLE/status.md": "example entity\n",
    "tools/lint/lint.py": "lint v2\n",
    "tools/lint/config.yaml": "a: 1\nb: 2\n",
    "tools/tasks/schema.yaml": "id_prefix: REPO\nowners: [alice]\nnew_key: x\n",
    "tools/tasks/regen.py": "regen v2\n",
    "tools/bridge/bridge.py": "bridge\n",
    "tools/bridge/config.yaml": "targets: []\n",
    "tools/hooks/pre-commit": "hook v1\n",
    "tools/template-update/config.yaml": UPDATE_CONFIG,
    "skills/sa-setup/SKILL.md": "setup skill\n",
    ".claude/commands/lint.md": "lint command\n",
}

# Added to the template only by the tests that need it, so the rest run without it.
TEMPLATE_ATTRIBUTES = """\
# Shell scripts keep LF, or CRLF breaks the shebang.
tools/py text eol=lf
tools/hooks/** text eol=lf
"""

KB = {
    "CLAUDE.md": "rules v1\nmy scope table\n",
    "context/projects/ERP/status.md": "my entity\n",
    "tools/lint/lint.py": "lint v1\n",
    "tools/lint/config.yaml": "a: 1\n",
    "tools/tasks/schema.yaml": "id_prefix: KB\nowners: [me]\n",
    "tools/tasks/regen.py": "regen v2\n",
    "tools/hooks/pre-commit": "hook v1\n",
    "tools/mine/tool.py": "my own tool\n",
}


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-c", "core.autocrlf=false", *args],
        check=True, capture_output=True, text=True, encoding="utf-8").stdout


def link_dir(target: Path, link: Path):
    """A directory link: a symlink where allowed, else a Windows junction, else skip."""
    try:
        os.symlink(target, link, target_is_directory=True)
        return
    except OSError:
        if os.name != "nt":
            raise unittest.SkipTest("cannot create a directory link here")
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


def lines_with(out, action):
    return [ln.strip() for ln in out.splitlines() if ln.strip().startswith(action + " ")]


class UpdateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.tmp.name)
        self.tpl = base / "template"
        self.kb = base / "kb"
        self.make_repo(self.tpl, TEMPLATE)
        self.make_repo(self.kb, KB)

    def tearDown(self):
        self.tmp.cleanup()

    # -- helpers ---------------------------------------------------------------------

    def make_repo(self, root, files):
        root.mkdir(parents=True)
        git(root, "init", "-q", "-b", "main")
        for rel, text in files.items():
            self.write(root, rel, text)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "initial")

    def write(self, root, rel, text):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)

    def read(self, rel):
        return (self.kb / rel).read_bytes().decode("utf-8")

    def commit(self, root, message, files=None, remove=()):
        for rel, text in (files or {}).items():
            self.write(root, rel, text)
        for rel in remove:
            (root / rel).unlink()
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", message)

    def run_update(self, *args):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = update.main(["--source", str(self.tpl), "--target", str(self.kb), *args])
        return code, out.getvalue() + err.getvalue()

    def assert_line(self, out, action, path):
        found = [ln for ln in lines_with(out, action) if path in ln.split()]
        self.assertTrue(found, f"no {action} line for {path} in:\n{out}")
        return found[0]

    def assert_no_line(self, out, action, path):
        found = [ln for ln in lines_with(out, action) if path in ln.split()]
        self.assertFalse(found, f"unexpected {action} line for {path} in:\n{out}")

    # -- plan ------------------------------------------------------------------------

    def test_dry_run_shows_the_plan_and_writes_nothing(self):
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        self.assert_line(out, "UPDATE", "tools/lint/lint.py")
        self.assert_line(out, "ADD", "skills/sa-setup/SKILL.md")
        self.assert_line(out, "ADD", ".claude/commands/lint.md")
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v1\n")
        self.assertFalse((self.kb / "skills").exists())
        self.assertFalse((self.kb / update.STATE_PATH).exists())

    def test_unchanged_file_is_not_listed_as_a_change(self):
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        self.assert_no_line(out, "UPDATE", "tools/tasks/regen.py")
        self.assert_no_line(out, "ADD", "tools/tasks/regen.py")

    def test_line_endings_alone_are_not_a_change(self):
        self.commit(self.kb, "crlf", {"tools/tasks/regen.py": b"regen v2\r\n"})
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        self.assert_no_line(out, "UPDATE", "tools/tasks/regen.py")

    # -- apply -----------------------------------------------------------------------

    def test_apply_writes_tool_files(self):
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v2\n")
        self.assertEqual(self.read("skills/sa-setup/SKILL.md"), "setup skill\n")
        self.assertEqual(self.read(".claude/commands/lint.md"), "lint command\n")

    def test_content_outside_tool_paths_is_never_copied(self):
        self.run_update("--apply")
        self.assertFalse((self.kb / "context/projects/EXAMPLE").exists())
        self.assertFalse((self.kb / "README.md").exists())
        self.assertEqual(self.read("context/projects/ERP/status.md"), "my entity\n")

    def test_claude_md_is_compared_and_never_written(self):
        code, out = self.run_update("--apply")
        self.assert_line(out, "DIFFERS", "CLAUDE.md")
        self.assertEqual(self.read("CLAUDE.md"), "rules v1\nmy scope table\n")

    def test_the_link_block_of_a_station_is_no_difference(self):
        # tools/sync-skills.sh keeps the station's links in .gitignore; the same file around them is no DIFFERS.
        block = ("\n# BEGIN synced-skills (auto-managed by tools/sync-skills.sh — do not edit manually)\n"
                 "*/skills/mine\n# END synced-skills\n")
        self.commit(self.tpl, "ignore", {".gitignore": "/inbox/*\n",
                                         update.CONFIG_PATH: UPDATE_CONFIG + "  - .gitignore\n"})
        self.commit(self.kb, "ignore", {".gitignore": "/inbox/*\r\n" + block})
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        self.assert_no_line(out, "DIFFERS", ".gitignore")
        self.commit(self.kb, "mine", {".gitignore": "/inbox/*\n/mine/\n" + block})
        code, out = self.run_update()
        self.assert_line(out, "DIFFERS", ".gitignore")

    # -- keep ------------------------------------------------------------------------

    def test_configuration_after_setup_is_never_overwritten(self):
        code, out = self.run_update("--apply")
        self.assertEqual(self.read("tools/tasks/schema.yaml"), "id_prefix: KB\nowners: [me]\n")
        line = self.assert_line(out, "KEEP", "tools/tasks/schema.yaml")
        self.assertIn("new_key", line)

    def test_missing_configuration_is_added_from_the_template(self):
        code, out = self.run_update("--apply")
        self.assert_line(out, "ADD", "tools/bridge/config.yaml")
        self.assertEqual(self.read("tools/bridge/config.yaml"), "targets: []\n")

    def test_keep_list_of_the_knowledge_base_is_honoured_too(self):
        self.commit(self.kb, "own keep", {
            "tools/template-update/config.yaml":
                UPDATE_CONFIG.replace("keep:\n", "keep:\n  - tools/lint/lint.py\n")})
        code, out = self.run_update("--apply")
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v1\n")
        self.assert_line(out, "KEEP", "tools/lint/lint.py")

    # -- protection ------------------------------------------------------------------

    def test_file_with_uncommitted_changes_is_skipped(self):
        self.write(self.kb, "tools/lint/lint.py", "lint v1 + my work\n")
        code, out = self.run_update("--apply")
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v1 + my work\n")
        self.assertIn("uncommitted", self.assert_line(out, "SKIP", "tools/lint/lint.py"))
        self.assertEqual(self.read("skills/sa-setup/SKILL.md"), "setup skill\n")

    def test_untracked_file_in_the_way_is_skipped(self):
        self.write(self.kb, "skills/sa-setup/SKILL.md", "my draft\n")
        code, out = self.run_update("--apply")
        self.assertEqual(self.read("skills/sa-setup/SKILL.md"), "my draft\n")
        self.assert_line(out, "SKIP", "skills/sa-setup/SKILL.md")

    def test_own_files_in_tool_directories_are_left_alone(self):
        code, out = self.run_update("--apply")
        self.assertEqual(self.read("tools/mine/tool.py"), "my own tool\n")
        self.assert_line(out, "LOCAL", "tools/mine/tool.py")

    def test_local_edit_after_an_update_is_not_overwritten(self):
        self.run_update("--apply")
        self.commit(self.kb, "update", None)
        self.commit(self.kb, "my fix", {"tools/lint/lint.py": "lint v2 + my fix\n"})
        self.commit(self.tpl, "lint v3", {"tools/lint/lint.py": "lint v3\n"})
        code, out = self.run_update("--apply")
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v2 + my fix\n")
        self.assert_line(out, "CONFLICT", "tools/lint/lint.py")

    # -- selection and removal -------------------------------------------------------

    def test_only_limits_the_run_to_the_given_paths(self):
        code, out = self.run_update("--apply", "--only", "tools/bridge")
        self.assertEqual(self.read("tools/bridge/bridge.py"), "bridge\n")
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v1\n")
        self.assertFalse((self.kb / "skills").exists())
        self.assert_no_line(out, "UPDATE", "tools/lint/lint.py")

    def test_file_dropped_from_the_template_is_removed_with_evidence(self):
        self.run_update("--apply")
        self.commit(self.kb, "update", None)
        self.commit(self.tpl, "drop bridge", remove=["tools/bridge/bridge.py"])
        code, out = self.run_update("--apply")
        self.assertFalse((self.kb / "tools/bridge/bridge.py").exists())
        self.assert_line(out, "REMOVE", "tools/bridge/bridge.py")

    def test_dropped_file_changed_here_stays(self):
        self.run_update("--apply")
        self.commit(self.kb, "update", None)
        self.commit(self.kb, "mine now", {"tools/bridge/bridge.py": "bridge, mine\n"})
        self.commit(self.tpl, "drop bridge", remove=["tools/bridge/bridge.py"])
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("tools/bridge/bridge.py"), "bridge, mine\n")
        self.assert_no_line(out, "REMOVE", "tools/bridge/bridge.py")

    def test_file_never_recorded_is_not_removed(self):
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.kb / "tools/mine/tool.py").exists())
        self.assert_no_line(out, "REMOVE", "tools/mine/tool.py")

    # -- state and report ------------------------------------------------------------

    def test_apply_records_the_template_commit_and_fingerprints(self):
        self.run_update("--apply")
        state = json.loads((self.kb / update.STATE_PATH).read_text(encoding="utf-8"))
        head = git(self.tpl, "rev-parse", "HEAD").strip()
        self.assertEqual(state["commit"], head)
        self.assertIn("tools/lint/lint.py", state["files"])
        self.assertNotIn("tools/tasks/schema.yaml", state["files"])

    def test_changes_since_the_last_update_are_listed(self):
        self.run_update("--apply")
        self.commit(self.kb, "update", None)
        self.commit(self.tpl, "feat: lint learns a new check", {"tools/lint/lint.py": "lint v3\n"})
        code, out = self.run_update()
        self.assertIn("feat: lint learns a new check", out)

    def test_hook_change_needs_no_reinstall(self):
        # The installed hook runs the file of the tree being committed.
        self.commit(self.tpl, "hook v2", {"tools/hooks/pre-commit": "hook v2\n"})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertNotIn("tools/hooks/install.sh", out)

    def test_installer_change_asks_for_a_reinstall(self):
        self.commit(self.tpl, "installer", {"tools/hooks/install.sh": "installer v2\n"})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("run `bash tools/hooks/install.sh` again", out)

    def test_target_outside_git_is_refused(self):
        plain = Path(self.tmp.name) / "plain"
        plain.mkdir()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = update.main(["--source", str(self.tpl), "--target", str(plain)])
        self.assertEqual(code, 2, out.getvalue())

    # -- configuration that cannot be read -------------------------------------------

    def assert_refused_untouched(self, code, out):
        self.assertEqual(code, 2, out)
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v1\n")
        self.assertFalse((self.kb / "skills").exists())

    def test_malformed_config_here_is_refused(self):
        self.commit(self.kb, "broken", {"tools/template-update/config.yaml": "keep: [unclosed\n"})
        self.assert_refused_untouched(*self.run_update("--apply"))

    def test_config_that_is_not_a_mapping_is_refused(self):
        self.commit(self.kb, "list", {"tools/template-update/config.yaml": "- tools/\n"})
        self.assert_refused_untouched(*self.run_update("--apply"))

    def test_config_list_written_as_one_string_is_refused(self):
        self.commit(self.kb, "string", {"tools/template-update/config.yaml": "keep: tools/lint/lint.py\n"})
        self.assert_refused_untouched(*self.run_update("--apply"))

    def test_malformed_config_in_the_template_is_refused(self):
        self.commit(self.tpl, "broken", {"tools/template-update/config.yaml": "paths: {\n"})
        self.assert_refused_untouched(*self.run_update("--apply"))

    # -- links -----------------------------------------------------------------------

    def test_directory_link_here_is_not_followed(self):
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        link_dir(outside, self.kb / "skills")
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertFalse((outside / "setup" / "SKILL.md").exists())
        self.assertIn("link", self.assert_line(out, "SKIP", "skills/sa-setup/SKILL.md"))
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v2\n")

    def test_symbolic_link_in_the_template_is_not_copied(self):
        try:
            os.symlink("../../CLAUDE.md", self.tpl / "tools/lint/rules.md")
        except OSError:
            self.skipTest("cannot create a symbolic link here")
        self.commit(self.tpl, "link", None)
        code, out = self.run_update("--apply")
        self.assertFalse(os.path.lexists(self.kb / "tools/lint/rules.md"))
        self.assert_line(out, "SKIP", "tools/lint/rules.md")

    def test_state_file_behind_a_link_stops_the_run(self):
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        link_dir(outside, self.kb / "tools/template-update")
        code, out = self.run_update("--apply")
        self.assertEqual(code, 2, out)
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v1\n")
        self.assertFalse((outside / "synced.json").exists())

    # -- second review round -----------------------------------------------------------

    def test_paths_reaching_into_knowledge_are_refused(self):
        for bad in ("context/", ".", "departments/X", "CLAUDE.md", "../elsewhere/", ".git/"):
            with self.subTest(path=bad):
                cfg = UPDATE_CONFIG.replace("paths:\n", f"paths:\n  - {bad}\n")
                self.commit(self.kb, f"paths {bad}", {"tools/template-update/config.yaml": cfg})
                code, out = self.run_update("--apply")
                self.assertEqual(code, 2, out)
                self.assertEqual(self.read("context/projects/ERP/status.md"), "my entity\n")
                self.assertEqual(self.read("tools/lint/lint.py"), "lint v1\n")

    def test_the_two_readmes_beside_the_tools_are_allowed_paths(self):
        """The inbox README lies outside the tool roots, yet the foundation ships it
        (task example-department-9774): exactly this file passes, a sibling in the same folder does not."""
        update.check_paths(["inbox/README.md"])
        for bad in ("inbox/", "inbox/other.md"):
            with self.subTest(path=bad):
                with self.assertRaises(update.UpdateError):
                    update.check_paths([bad])

    def test_config_that_is_a_directory_is_refused(self):
        self.commit(self.kb, "dir", {"tools/template-update/config.yaml/notes.txt": "x\n"})
        self.assert_refused_untouched(*self.run_update("--apply"))

    def test_config_that_is_not_utf8_is_refused(self):
        self.commit(self.kb, "bytes", {"tools/template-update/config.yaml": b"keep: [\xff]\n"})
        self.assert_refused_untouched(*self.run_update("--apply"))

    def test_ignored_file_in_the_way_is_skipped(self):
        self.commit(self.kb, "ignore", {".gitignore": "skills/\n"})
        self.write(self.kb, "skills/sa-setup/SKILL.md", "my ignored notes\n")
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("skills/sa-setup/SKILL.md"), "my ignored notes\n")
        self.assert_line(out, "SKIP", "skills/sa-setup/SKILL.md")

    def test_directory_where_the_template_has_a_file_is_skipped(self):
        self.commit(self.kb, "dir", {"skills/sa-setup/SKILL.md/notes.txt": "mine\n"})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("skills/sa-setup/SKILL.md/notes.txt"), "mine\n")
        self.assert_line(out, "SKIP", "skills/sa-setup/SKILL.md")

    def test_file_where_the_template_needs_a_directory_is_skipped(self):
        self.commit(self.kb, "file", {"skills": "a file, not a folder\n"})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("skills"), "a file, not a folder\n")
        self.assert_line(out, "SKIP", "skills/sa-setup/SKILL.md")

    def test_file_changed_between_plan_and_apply_is_not_overwritten(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            clone = Path(tmp) / "template"
            commit = update.fetch(str(self.tpl), "main", clone)
            settings = update.effective_settings(update.load_config(clone, "the template"), {})
            files = update.ls_files(clone)
            plan = update.build_plan(self.kb, clone, files, settings, None, [])
            self.assert_line_in_plan(plan, "UPDATE", "tools/lint/lint.py")
            self.write(self.kb, "tools/lint/lint.py", "edited after the plan\n")
            with self.assertRaises(update.UpdateError):
                update.apply(self.kb, clone, files, plan, settings, None, [], commit, "src", "main")
        self.assertEqual(self.read("tools/lint/lint.py"), "edited after the plan\n")
        self.assertFalse((self.kb / "skills").exists())
        self.assertFalse((self.kb / update.STATE_PATH).exists())

    def assert_line_in_plan(self, plan, action, path):
        self.assertIn(path, [i.path for i in plan.of(action)])

    # -- file mode --------------------------------------------------------------------

    def make_executable(self, root, rel, message):
        git(root, "update-index", "--chmod=+x", rel)
        # The file on disk too: where git reads the executable bit (macOS, Linux), a mode set
        # only in the index reads as an uncommitted change, and the update tool rightly skips
        # a file carrying one — a different case from the one these tests are about.
        path = root / rel
        path.chmod(path.stat().st_mode | 0o111)
        git(root, "commit", "-q", "-m", message)

    def test_mode_only_change_in_the_template_is_an_update(self):
        self.make_executable(self.tpl, "tools/hooks/pre-commit", "hook executable")
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        self.assertIn("100755", self.assert_line(out, "UPDATE", "tools/hooks/pre-commit"))

    def test_mode_change_here_since_the_last_update_is_a_local_change(self):
        self.run_update("--apply")
        self.commit(self.kb, "update", None)
        self.make_executable(self.kb, "tools/hooks/pre-commit", "mine executable")
        self.commit(self.tpl, "hook v2", {"tools/hooks/pre-commit": "hook v2\n"})
        code, out = self.run_update("--apply")
        self.assertEqual(self.read("tools/hooks/pre-commit"), "hook v1\n")
        self.assert_line(out, "CONFLICT", "tools/hooks/pre-commit")

    def test_state_written_before_modes_were_recorded_still_works(self):
        self.run_update("--apply")
        state_file = self.kb / update.STATE_PATH
        state = json.loads(state_file.read_text(encoding="utf-8"))
        state["files"] = {p: v.split(":")[0] for p, v in state["files"].items()}
        state_file.write_text(json.dumps(state), encoding="utf-8")
        self.commit(self.kb, "update, old state format", None)
        self.commit(self.tpl, "lint v3", {"tools/lint/lint.py": "lint v3\n"})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assert_line(out, "UPDATE", "tools/lint/lint.py")
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v3\n")

    def test_executable_file_where_git_ignores_modes_asks_for_chmod(self):
        git(self.kb, "config", "core.fileMode", "false")
        self.make_executable(self.tpl, "tools/hooks/pre-commit", "hook executable")
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("git add --chmod=+x", out)
        self.assertIn("tools/hooks/pre-commit", out)

    def test_mode_staged_as_asked_is_not_a_conflict_later(self):
        git(self.kb, "config", "core.fileMode", "false")
        self.make_executable(self.tpl, "tools/hooks/pre-commit", "hook executable")
        self.run_update("--apply")
        git(self.kb, "add", "--chmod=+x", "tools/hooks/pre-commit")
        self.commit(self.kb, "update, mode staged as the report asked", None)
        self.commit(self.tpl, "hook v2", {"tools/hooks/pre-commit": "hook v2\n"})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assert_no_line(out, "CONFLICT", "tools/hooks/pre-commit")
        self.assertEqual(self.read("tools/hooks/pre-commit"), "hook v2\n")

    def test_mode_not_staged_yet_is_asked_again_not_a_conflict(self):
        git(self.kb, "config", "core.fileMode", "false")
        self.make_executable(self.tpl, "tools/hooks/pre-commit", "hook executable")
        self.run_update("--apply")
        self.commit(self.kb, "update, mode not staged", None)
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assert_no_line(out, "CONFLICT", "tools/hooks/pre-commit")
        self.assertIn("100755", self.assert_line(out, "UPDATE", "tools/hooks/pre-commit"))
        self.assertIn("git add --chmod=+x", out)

    @unittest.skipIf(os.name == "nt", "the file system does not carry the executable bit")
    def test_executable_file_is_written_executable(self):
        self.make_executable(self.tpl, "tools/hooks/pre-commit", "hook executable")
        self.run_update("--apply")
        self.assertTrue(os.access(self.kb / "tools/hooks/pre-commit", os.X_OK))

    # -- fifth review round ------------------------------------------------------------

    def test_paths_outside_the_tool_roots_are_refused(self):
        for bad in (".gitignore", "README.md", "docs/", ".claude/", ".claude/settings.json"):
            with self.subTest(path=bad):
                cfg = UPDATE_CONFIG.replace("paths:\n", f"paths:\n  - {bad}\n")
                self.commit(self.kb, f"paths {bad}", {"tools/template-update/config.yaml": cfg})
                code, out = self.run_update("--apply")
                self.assertEqual(code, 2, out)
                self.assertEqual(self.read("tools/lint/lint.py"), "lint v1\n")

    def test_narrower_paths_inside_the_tool_roots_are_accepted(self):
        cfg = UPDATE_CONFIG.replace("paths:\n", "paths:\n  - tools/lint/\n  - .claude/commands/lint.md\n")
        self.commit(self.kb, "narrow", {"tools/template-update/config.yaml": cfg})
        code, out = self.run_update()
        self.assertEqual(code, 0, out)

    def test_state_does_not_record_a_file_reached_through_a_link(self):
        outside = Path(self.tmp.name) / "outside"
        self.write(outside, "setup/SKILL.md", "setup skill\n")  # identical to the template's
        link_dir(outside, self.kb / "skills")
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        state = json.loads((self.kb / update.STATE_PATH).read_text(encoding="utf-8"))
        self.assertNotIn("skills/sa-setup/SKILL.md", state["files"])

    def test_credentials_in_a_source_url_are_redacted(self):
        self.assertEqual(update.redact("https://user:ghp_token@github.com/org/repo"),
                         "https://github.com/org/repo")
        self.assertEqual(update.redact("https://ghp_token@github.com/org/repo.git"),
                         "https://github.com/org/repo.git")
        self.assertEqual(update.redact("git@github.com:org/repo.git"), "git@github.com:org/repo.git")
        self.assertEqual(update.redact("../kb-template"), "../kb-template")

    def test_a_reported_ignored_directory_covers_the_files_under_it(self):
        dirty = update.DirtySet({"skills/"})
        self.assertIn("skills/sa-setup/SKILL.md", dirty)
        self.assertNotIn("skillset/a.md", dirty)
        self.assertNotIn("tools/lint/lint.py", dirty)

    # -- holistic review --------------------------------------------------------------

    def case_insensitive(self):
        probe = self.kb / "CaseProbe.txt"
        probe.write_text("x", encoding="utf-8")
        try:
            return (self.kb / "caseprobe.txt").exists()
        finally:
            probe.unlink()

    def test_own_file_differing_only_in_case_is_not_overwritten(self):
        if not self.case_insensitive():
            self.skipTest("the file system tells letter case apart")
        self.commit(self.kb, "own skill", {"skills/Research/SKILL.md": "my research skill\n"})
        self.write(self.kb, "skills/Research/SKILL.md", "my research skill, unsaved edit\n")
        self.commit(self.tpl, "research", {"skills/research/SKILL.md": "template research skill\n"})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("skills/Research/SKILL.md"), "my research skill, unsaved edit\n")
        self.assert_line(out, "SKIP", "skills/research/SKILL.md")

    def test_case_only_rename_in_the_template_removes_nothing(self):
        if not self.case_insensitive():
            self.skipTest("the file system tells letter case apart")
        self.run_update("--apply")
        self.commit(self.kb, "update", None)
        git(self.tpl, "mv", "skills/sa-setup/SKILL.md", "skills/sa-setup/skill.md")
        self.commit(self.tpl, "rename by case", None)
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("skills/sa-setup/SKILL.md"), "setup skill\n")
        self.assert_no_line(out, "REMOVE", "skills/sa-setup/SKILL.md")
        self.assert_line(out, "SKIP", "skills/sa-setup/skill.md")

    def test_added_executable_not_staged_is_not_a_conflict_later(self):
        git(self.kb, "config", "core.fileMode", "false")
        self.commit(self.tpl, "new hook", {"tools/hooks/post-merge": "post-merge v1\n"})
        self.make_executable(self.tpl, "tools/hooks/post-merge", "new hook executable")
        self.run_update("--apply")
        self.commit(self.kb, "update, mode not staged", None)
        self.commit(self.tpl, "post-merge v2", {"tools/hooks/post-merge": "post-merge v2\n"})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assert_no_line(out, "CONFLICT", "tools/hooks/post-merge")
        self.assertEqual(self.read("tools/hooks/post-merge"), "post-merge v2\n")

    def add_index_entry(self, root, mode, sha, rel, message):
        git(root, "update-index", "--add", "--cacheinfo", f"{mode},{sha},{rel}")
        git(root, "commit", "-q", "-m", message)

    def test_submodule_entry_in_the_template_is_skipped_without_a_partial_update(self):
        head = git(self.tpl, "rev-parse", "HEAD").strip()
        self.add_index_entry(self.tpl, "160000", head, "skills/shared", "gitlink")
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assert_line(out, "SKIP", "skills/shared")
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v2\n")
        self.assertTrue((self.kb / update.STATE_PATH).exists())

    def test_symbolic_link_entry_is_skipped_even_when_checked_out_as_a_file(self):
        blob = subprocess.run(["git", "-C", str(self.tpl), "hash-object", "-w", "--stdin"],
                              input=b"../../CLAUDE.md", capture_output=True, check=True)
        self.add_index_entry(self.tpl, "120000", blob.stdout.decode().strip(),
                             "tools/lint/rules.md", "link entry")
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.lexists(self.kb / "tools/lint/rules.md"))
        self.assert_line(out, "SKIP", "tools/lint/rules.md")

    def test_keep_entries_are_matched_like_paths(self):
        for entry in ("./tools/lint/lint.py", "tools\\lint\\lint.py", "tools/lint/"):
            with self.subTest(keep=entry):
                cfg = UPDATE_CONFIG.replace("keep:\n", f"keep:\n  - {entry}\n")
                self.commit(self.kb, f"keep {entry}", {"tools/template-update/config.yaml": cfg})
                code, out = self.run_update("--apply")
                self.assertEqual(code, 0, out)
                self.assertEqual(self.read("tools/lint/lint.py"), "lint v1\n")

    def test_keep_file_not_in_utf8_does_not_crash_the_plan(self):
        self.commit(self.kb, "cp1250", {"tools/tasks/schema.yaml": "owners: [Łucja]\n".encode("cp1250")})
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        self.assert_line(out, "KEEP", "tools/tasks/schema.yaml")

    def test_repository_that_publishes_the_template_is_refused(self):
        self.commit(self.kb, "source of the template",
                    {"tools/template-update/source-repository.md": "the marker\n"})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 2, out)
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v1\n")

    def test_missing_revision_is_refused(self):
        code, out = self.run_update("--ref", "no-such-branch")
        self.assertEqual(code, 2, out)

    # -- .gitattributes ----------------------------------------------------------------

    def with_template_attributes(self):
        self.commit(self.tpl, "attributes", {".gitattributes": TEMPLATE_ATTRIBUTES})

    def attributes_here(self):
        return (self.kb / ".gitattributes").read_bytes()

    def test_gitattributes_missing_here_is_created_from_the_template_lines(self):
        self.with_template_attributes()
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        line = self.assert_line(out, "APPEND", ".gitattributes")
        self.assertIn("tools/py text eol=lf", line)
        self.assertIn("tools/hooks/** text eol=lf", line)
        text = self.attributes_here().decode("utf-8")
        self.assertIn("tools/py text eol=lf\n", text)
        self.assertIn("tools/hooks/** text eol=lf\n", text)
        self.assertIn("# Shell scripts keep LF", text)  # the reason travels with the lines

    def test_gitattributes_dry_run_writes_nothing(self):
        self.with_template_attributes()
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        self.assert_line(out, "APPEND", ".gitattributes")
        self.assertFalse((self.kb / ".gitattributes").exists())

    def test_gitattributes_own_lines_are_kept_in_place_and_only_missing_ones_appended(self):
        self.with_template_attributes()
        own = "# mine\n*.png binary\ntools/hooks/**   text   eol=lf\n*.sh text eol=lf\n"
        self.commit(self.kb, "own attributes", {".gitattributes": own})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        text = self.attributes_here().decode("utf-8")
        self.assertTrue(text.startswith(own), text)
        self.assertIn("tools/py text eol=lf\n", text[len(own):])
        self.assertNotIn("tools/hooks/**", text[len(own):])
        line = self.assert_line(out, "APPEND", ".gitattributes")
        self.assertNotIn("tools/hooks/**", line)

    def test_gitattributes_with_every_line_present_is_left_alone(self):
        self.with_template_attributes()
        own = "tools/hooks/** eol=lf text\n*.png binary\ntools/py text eol=lf\n"
        self.commit(self.kb, "own attributes", {".gitattributes": own})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.attributes_here(), own.encode("utf-8"))
        self.assertFalse([ln for ln in out.splitlines() if ".gitattributes" in ln], out)

    def test_gitattributes_second_run_changes_nothing(self):
        self.with_template_attributes()
        self.commit(self.kb, "own attributes", {".gitattributes": "*.png binary\n"})
        self.run_update("--apply")
        after_first = self.attributes_here()
        code, out = self.run_update("--apply")  # the first run's change is not committed yet
        self.assertEqual(code, 0, out)
        self.assertEqual(self.attributes_here(), after_first)
        self.assertFalse([ln for ln in out.splitlines() if ".gitattributes" in ln], out)

    def test_gitattributes_line_for_the_same_pattern_with_other_attributes_is_kept(self):
        self.with_template_attributes()
        own = "tools/py -text\n"
        self.commit(self.kb, "own attributes", {".gitattributes": own})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        text = self.attributes_here().decode("utf-8")
        self.assertTrue(text.startswith(own), text)
        self.assertNotIn("tools/py text eol=lf", text)
        self.assertIn("tools/hooks/** text eol=lf", text)
        self.assertIn("tools/py -text", self.assert_line(out, "DIFFERS", ".gitattributes"))

    def test_gitattributes_with_uncommitted_changes_is_skipped(self):
        self.with_template_attributes()
        self.commit(self.kb, "own attributes", {".gitattributes": "*.png binary\n"})
        self.write(self.kb, ".gitattributes", "*.png binary\n*.jpg binary\n")
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.attributes_here(), b"*.png binary\n*.jpg binary\n")
        self.assertIn("uncommitted", self.assert_line(out, "SKIP", ".gitattributes"))

    def test_gitattributes_with_crlf_gets_crlf_lines(self):
        self.with_template_attributes()
        own = b"*.png binary\r\n*.jpg binary"  # CRLF, and no newline at the end
        self.commit(self.kb, "own attributes", {".gitattributes": own})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        data = self.attributes_here()
        self.assertTrue(data.startswith(own + b"\r\n"), data)
        self.assertIn(b"tools/py text eol=lf\r\n", data)
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))

    def test_gitattributes_is_left_alone_by_a_run_limited_to_other_paths(self):
        self.with_template_attributes()
        code, out = self.run_update("--apply", "--only", "tools/bridge")
        self.assertEqual(code, 0, out)
        self.assertFalse((self.kb / ".gitattributes").exists())
        self.assert_no_line(out, "APPEND", ".gitattributes")

    def test_file_the_template_pins_to_lf_checked_out_with_crlf_is_rewritten(self):
        self.with_template_attributes()
        self.commit(self.kb, "crlf checkout", {"tools/hooks/pre-commit": b"hook v1\r\n",
                                               "tools/tasks/regen.py": b"regen v2\r\n"})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("line endings", self.assert_line(out, "UPDATE", "tools/hooks/pre-commit"))
        self.assertEqual((self.kb / "tools/hooks/pre-commit").read_bytes(), b"hook v1\n")
        # The installed hook runs the rewritten file itself, so nothing needs reinstalling.
        self.assertNotIn("tools/hooks/install.sh", out)
        # Not pinned by the template: CRLF there is still no change.
        self.assert_no_line(out, "UPDATE", "tools/tasks/regen.py")
        self.assertEqual((self.kb / "tools/tasks/regen.py").read_bytes(), b"regen v2\r\n")

    def test_the_foundation_version_is_the_commit_and_date_the_last_apply_recorded(self):
        self.assertIsNone(update.foundation_version(self.kb))  # no update taken yet
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        commit = subprocess.run(["git", "-C", str(self.tpl), "rev-parse", "HEAD"],
                                capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()
        state = json.loads(self.read(update.STATE_PATH))
        self.assertEqual(update.foundation_version(self.kb), f"{commit[:12]} ({state['date']})")

    def test_an_unreadable_record_gives_no_foundation_version_and_no_error(self):
        for text in ("{not json", "[]", '{"files": {}}', '{"commit": "", "files": {}}'):
            with self.subTest(text=text):
                self.write(self.kb, update.STATE_PATH, text)
                self.assertIsNone(update.foundation_version(self.kb))
                self.assertIsNone(update.foundation_release(self.kb))

    # -- a path the template no longer keeps (LABS-1163, gap L10) ---------------------

    def stop_keeping_lint(self):
        """This repository's config keeps tools/lint/, as a copy taken from an older release would; the template
        moves it to `no_longer_kept`."""
        self.commit(self.kb, "own keep", {
            "tools/template-update/config.yaml": UPDATE_CONFIG.replace("  - tools/lint/config.yaml\n",
                                                                       "  - tools/lint/\n")})
        self.commit(self.tpl, "no longer kept", {
            "tools/template-update/config.yaml": UPDATE_CONFIG.replace(
                "  - tools/lint/config.yaml\n", "").replace("compare:\n", "no_longer_kept:\n  - tools/lint/\ncompare:\n")})

    def test_a_path_the_template_no_longer_keeps_is_updated_although_this_config_keeps_it(self):
        self.stop_keeping_lint()
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v2\n")
        self.assertEqual(self.read("tools/lint/config.yaml"), "a: 1\nb: 2\n")
        self.assertIn("kept until now", self.assert_line(out, "UPDATE", "tools/lint/lint.py"))
        self.assertIn("still names tools/lint/", self.assert_line(out, "KEEP", update.CONFIG_PATH))
        self.assertIn("tools/lint/lint.py", json.loads(self.read(update.STATE_PATH))["files"])

    def test_a_file_left_under_a_path_no_longer_kept_is_named_not_removed(self):
        self.commit(self.kb, "an old name", {"tools/lint/old-name.yaml": "renamed in the template\n"})
        self.stop_keeping_lint()
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.kb / "tools/lint/old-name.yaml").exists())
        self.assertIn("no longer keeps", self.assert_line(out, "LOCAL", "tools/lint/old-name.yaml"))

    def test_a_file_renamed_under_a_path_no_longer_kept_goes_once_an_update_recorded_it(self):
        self.stop_keeping_lint()
        self.run_update("--apply")
        self.commit(self.kb, "update", None)
        self.commit(self.tpl, "rename the config", {"tools/lint/settings.yaml": "a: 1\nb: 2\n"},
                    remove=["tools/lint/config.yaml"])
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertFalse((self.kb / "tools/lint/config.yaml").exists())
        self.assert_line(out, "REMOVE", "tools/lint/config.yaml")
        self.assert_line(out, "ADD", "tools/lint/settings.yaml")
        self.assert_no_line(out, "UPDATE", "tools/lint/lint.py")  # recorded now: no note, no change

    def test_a_template_that_keeps_on_keeping_changes_nothing(self):
        self.commit(self.kb, "own keep", {
            "tools/template-update/config.yaml": UPDATE_CONFIG.replace("keep:\n", "keep:\n  - tools/lint/\n")})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v1\n")
        self.assert_line(out, "KEEP", "tools/lint/lint.py")

    def test_no_longer_kept_written_as_one_string_is_refused(self):
        self.commit(self.tpl, "a string", {
            "tools/template-update/config.yaml": UPDATE_CONFIG + "no_longer_kept: tools/lint/\n"})
        code, out = self.run_update()
        self.assertEqual(code, 2, out)
        self.assertIn("no_longer_kept", out)

    # -- the one update station (gap L13) ----------------------------------

    def name_station(self, wanted, here=None):
        self.commit(self.kb, "update station", {update.DEPLOYMENT_FILE: f"update_station: {wanted}\n"})
        if here:  # the station file is the station's own, never committed
            self.write(self.kb, "CLAUDE.local.md", f"person: me\nstation: {here}\n")

    def test_with_no_update_station_named_any_station_writes_and_the_plan_says_so(self):
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("Update station: not named", out)
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v2\n")

    def test_the_update_station_writes(self):
        self.name_station("biuro", here="biuro")
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("Update station: biuro — this station.", out)
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v2\n")

    def test_another_station_sees_the_plan_and_writes_nothing(self):
        self.name_station("biuro", here="laptop")
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        self.assert_line(out, "UPDATE", "tools/lint/lint.py")
        self.assertIn("this station is laptop", out)
        code, out = self.run_update("--apply")
        self.assertEqual(code, 2, out)
        self.assertIn("names biuro as the station that writes the update", out)
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v1\n")
        self.assertFalse((self.kb / update.STATE_PATH).exists())

    def test_a_station_that_names_itself_nowhere_writes_nothing(self):
        self.name_station("biuro")
        code, out = self.run_update("--apply")
        self.assertEqual(code, 2, out)
        self.assertIn("names itself nowhere", out)
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v1\n")

    def test_an_empty_update_station_is_one_not_named(self):
        self.commit(self.kb, "empty", {update.DEPLOYMENT_FILE: "# the station\nupdate_station:\n"})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("Update station: not named", out)

    def test_an_unreadable_deployment_file_stops_the_run(self):
        self.commit(self.kb, "nested", {update.DEPLOYMENT_FILE: "update_station:\n  - biuro\n"})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 2, out)
        self.assertIn(update.DEPLOYMENT_FILE, out)
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v1\n")


# -- the foundation beyond the tools (LABS-887) ----------------------------------------------

FOUNDATION_CONFIG = UPDATE_CONFIG.replace("  - .claude/commands/\n", """\
  - .claude/commands/
  - .githooks/
  - FOUNDATION.md
  - IDENTITY.md
  - rules.yaml
  - .claude/rules/trust.md
""").replace("  - CLAUDE.md\n", "  - CLAUDE.md\n  - AGENTS.md\n")


def store(*rules, role="unsettled", updated="2026-10-20"):
    """A rule store in the shape of `rules.yaml`: (id, text, counter, source) per rule."""
    head = (f"# A store.\n\nschema: rule-store/1\nhome: foundation\ncovering_role: {role}\n"
            f"last_updated: {updated}\n\nrules:\n\n  # ── A section ──\n\n")
    blocks = []
    for rid, text, counter, source in rules:
        blocks.append(f"  - id: {rid}\n    content: >-\n      {text}\n    source_signal:\n"
                      f"      kind: operator-correction\n      source: >-\n        {source}\n"
                      f"    home: foundation\n    state: accepted\n    counter: {counter}\n")
    return head + "\n".join(blocks)


class FoundationTest(unittest.TestCase):
    # The helpers of UpdateTest, without running its tests a second time.
    tearDown = UpdateTest.tearDown
    make_repo, write, read, commit = UpdateTest.make_repo, UpdateTest.write, UpdateTest.read, UpdateTest.commit
    run_update, assert_line = UpdateTest.run_update, UpdateTest.assert_line

    def setUp(self):
        UpdateTest.setUp(self)
        self.commit(self.tpl, "foundation files", {
            "tools/template-update/config.yaml": FOUNDATION_CONFIG,
            "FOUNDATION.md": "core v2\n",
            "IDENTITY.md": "identity v2\n",
            "AGENTS.md": "the vendor's own entry file\n",
            "skills/sa-x/SKILL.md": "role v2\n",
            ".githooks/pre-commit": "starter v2\n",
            ".claude/rules/trust.md": "trust v2\n",
            "rules.yaml": store(("a", "Rule a.", 1, "From a."), ("b", "Rule b.", 2, "From b.")),
        })
        self.commit(self.kb, "foundation files here", {
            "tools/template-update/config.yaml": FOUNDATION_CONFIG,
            "FOUNDATION.md": "core v1\n",
            "IDENTITY.md": "identity v1\n",
            "AGENTS.md": "my company's entry file\n",
            "skills/sa-x/SKILL.md": "role v1\n",
            ".claude/rules/company/finance.md": "my path rule\n",
        })

    def tag(self, name):
        git(self.tpl, "tag", name)

    def test_core_identity_roles_hooks_and_path_rules_are_replaced(self):
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        for rel, text in (("FOUNDATION.md", "core v2\n"), ("IDENTITY.md", "identity v2\n"),
                          ("skills/sa-x/SKILL.md", "role v2\n"), (".githooks/pre-commit", "starter v2\n"),
                          (".claude/rules/trust.md", "trust v2\n")):
            self.assertEqual(self.read(rel), text, rel)
        state = json.loads(self.read(update.STATE_PATH))
        self.assertIn("FOUNDATION.md", state["files"])
        self.assertIn("skills/sa-x/SKILL.md", state["files"])

    def test_the_clients_entry_file_and_path_rules_are_never_written(self):
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("AGENTS.md"), "my company's entry file\n")
        self.assert_line(out, "DIFFERS", "AGENTS.md")
        self.assertEqual(self.read(".claude/rules/company/finance.md"), "my path rule\n")

    def test_paths_reaching_the_clients_files_are_refused(self):
        for bad in ("AGENTS.md", "lessons/", "company/", ".claude/rules/company/", ".claude/rules/company/x.md"):
            with self.subTest(path=bad):
                cfg = FOUNDATION_CONFIG.replace("paths:\n", f"paths:\n  - {bad}\n")
                self.commit(self.kb, f"paths {bad}", {"tools/template-update/config.yaml": cfg})
                code, out = self.run_update("--apply")
                self.assertEqual(code, 2, out)
                self.assertEqual(self.read("FOUNDATION.md"), "core v1\n")

    def test_the_release_tag_is_recorded_and_the_version_keeps_its_shape(self):
        self.tag("wydanie-2026-10-22")
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("release wydanie-2026-10-22", out)
        state = json.loads(self.read(update.STATE_PATH))
        self.assertEqual(state["release"], "wydanie-2026-10-22")
        self.assertEqual(update.foundation_release(self.kb), "wydanie-2026-10-22")
        self.assertEqual(update.foundation_version(self.kb), f"{state['commit'][:12]} ({state['date']})")

    def test_a_commit_without_a_release_tag_records_no_release(self):
        self.tag("v1")  # not a release tag
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertNotIn("release", json.loads(self.read(update.STATE_PATH)))
        self.assertIsNone(update.foundation_release(self.kb))

    # -- the rule store ------------------------------------------------------------------

    def install(self):
        """The first update: the store arrives as the release has it, and is recorded."""
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.commit(self.kb, "update")

    def test_a_counter_raised_here_survives_a_release_that_changes_the_store(self):
        self.install()
        self.commit(self.kb, "counter", {"rules.yaml": store(
            ("a", "Rule a.", 3, "From a. Again 21.10. Again 22.10."), ("b", "Rule b.", 2, "From b."))})
        self.commit(self.tpl, "release 2", {"rules.yaml": store(
            ("a", "Rule a, sharper.", 1, "From a."), ("b", "Rule b.", 2, "From b."),
            ("c", "Rule c.", 1, "From c."), updated="2026-10-22")})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("counter 1 → 3", self.assert_line(out, "MERGE", "rules.yaml"))
        data = yaml.safe_load(self.read("rules.yaml"))
        rules = {r["id"]: r for r in data["rules"]}
        self.assertEqual(rules["a"]["content"], "Rule a, sharper.")
        self.assertEqual(rules["a"]["counter"], 3)
        self.assertEqual(rules["a"]["source_signal"]["source"], "From a. Again 21.10. Again 22.10.")
        self.assertEqual(rules["c"]["counter"], 1)
        self.assertEqual(str(data["last_updated"]), "2026-10-22")
        # Recorded as merged: the next release, with nothing done here, keeps the counter.
        self.commit(self.kb, "update 2")
        self.commit(self.tpl, "release 3", {"rules.yaml": store(
            ("a", "Rule a, sharper.", 1, "From a."), ("b", "Rule b, new.", 2, "From b."),
            ("c", "Rule c.", 1, "From c."), updated="2026-10-23")})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        rules = {r["id"]: r for r in yaml.safe_load(self.read("rules.yaml"))["rules"]}
        self.assertEqual(rules["a"]["counter"], 3)
        self.assertEqual(rules["b"]["content"], "Rule b, new.")

    def test_a_rule_added_here_is_kept_and_named_and_a_dropped_one_goes(self):
        self.install()
        self.commit(self.kb, "own rule", {"rules.yaml": store(
            ("a", "Rule a.", 1, "From a."), ("b", "Rule b.", 2, "From b."), ("mine", "My rule.", 1, "Mine."))})
        self.commit(self.tpl, "release 2", {"rules.yaml": store(("a", "Rule a.", 1, "From a."))})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        line = self.assert_line(out, "MERGE", "rules.yaml")
        self.assertIn("`mine` is only here", line)
        self.assertIn("`b` dropped", line)
        ids = [r["id"] for r in yaml.safe_load(self.read("rules.yaml"))["rules"]]
        self.assertEqual(ids, ["a", "mine"])

    def test_an_edit_of_a_foundation_rule_here_is_named_and_not_carried_over(self):
        self.install()
        self.commit(self.kb, "edit", {"rules.yaml": store(
            ("a", "Rule a, my way.", 1, "From a."), ("b", "Rule b.", 2, "From b."))})
        self.commit(self.tpl, "release 2", {"rules.yaml": store(
            ("a", "Rule a.", 1, "From a."), ("b", "Rule b.", 2, "From b."), ("c", "Rule c.", 1, "From c."))})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("`a` was edited here", self.assert_line(out, "UPDATE", "rules.yaml"))
        rules = {r["id"]: r for r in yaml.safe_load(self.read("rules.yaml"))["rules"]}
        self.assertEqual(rules["a"]["content"], "Rule a.")

    def test_the_covering_role_set_here_stays(self):
        self.install()
        self.commit(self.kb, "role", {"rules.yaml": store(
            ("a", "Rule a.", 1, "From a."), ("b", "Rule b.", 2, "From b."), role="CEO (jan)")})
        self.commit(self.tpl, "release 2", {"rules.yaml": store(
            ("a", "Rule a.", 1, "From a."), ("b", "Rule b.", 2, "From b."), ("c", "Rule c.", 1, "From c."))})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(yaml.safe_load(self.read("rules.yaml"))["covering_role"], "CEO (jan)")

    def test_a_store_that_cannot_be_read_is_a_conflict_and_left_alone(self):
        self.install()
        self.commit(self.kb, "broken", {"rules.yaml": "rules: [\n"})
        self.commit(self.tpl, "release 2", {"rules.yaml": store(("a", "Rule a.", 1, "From a."))})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assert_line(out, "CONFLICT", "rules.yaml")
        self.assertEqual(self.read("rules.yaml"), "rules: [\n")

    def test_without_the_previous_release_the_higher_counter_is_kept(self):
        here = store(("a", "Rule a.", 4, "From a. Again."), ("b", "Rule b.", 2, "From b."))
        theirs = store(("a", "Rule a.", 1, "From a."), ("b", "Rule b.", 5, "From b."))
        text, notes = update.merge_rule_store(None, here, theirs)
        rules = {r["id"]: r for r in yaml.safe_load(text)["rules"]}
        self.assertEqual((rules["a"]["counter"], rules["b"]["counter"]), (4, 5))
        self.assertEqual(rules["a"]["source_signal"]["source"], "From a. Again.")

    # -- after the update ------------------------------------------------------------------


if __name__ == "__main__":
    unittest.main()
