"""Tests for check_staged.py — whether the .gitignore a commit holds ignores the links of what it holds. Run with
`tools/py -m unittest tools/skill-links/test_check_staged.py`.

Each test builds a throwaway repository laid out like one made from the template (the tool in tools/skill-links/,
the foundation's skills in skills/, a department, the company), with the tool, the skill
validator, the layout module and tools/py copied in, and stages what the case needs. The first case runs the real
link.sh there, so the lines link.sh writes and the lines the check expects are compared directly.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

# The bash on PATH: a bare "bash" makes Windows start WSL's bash from System32, which sees no Windows paths.
BASH = shutil.which("bash") or "bash"

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
GITIGNORE = ".env\n"


@unittest.skipIf(shutil.which("git") is None, "the check reads the git index")
class CheckStaged(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        r = self.root
        (r / "tools/skill-links").mkdir(parents=True)
        # link.ps1 too: on Windows link.sh hands the linking to it.
        for name in ("link.sh", "link.ps1", "sources.py", "check_staged.py"):
            shutil.copy2(HERE / name, r / "tools/skill-links" / name)
        (r / "skills/sa-skill-creator/scripts").mkdir(parents=True)
        for name in ("validate.py", "lesson_bank.py"):
            shutil.copy2(REPO / "skills/sa-skill-creator/scripts" / name, r / "skills/sa-skill-creator/scripts" / name)
        (r / "tools/tasks").mkdir(parents=True)
        shutil.copy2(REPO / "tools/tasks/layout.py", r / "tools/tasks/layout.py")
        shutil.copy2(REPO / "tools/py", r / "tools/py")
        os.symlink(REPO / "tools/_vendor", r / "tools/_vendor")
        self.write("tools/tasks/schema.yaml", "departments:\n  roots: [departments]\n  marker: box.yaml\n")
        self.write("departments/MEDIA/box.yaml", "name: MEDIA\nprefix: media\n")
        self.write("company/company.yaml", "prefix: org\n")
        self.skill("skills/sa-tasks")
        self.skill("departments/MEDIA/skills/media-graphics")
        self.skill("company/skills/org-office")
        self.write("departments/MEDIA/agents/media-writer.md", "# role\n")
        self.write("departments/MEDIA/tools/render/run.py", "print(1)\n")
        self.write(".gitignore", GITIGNORE)
        self.git("init", "-q")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def skill(self, rel: str) -> None:
        self.write(f"{rel}/SKILL.md", f"---\nname: {Path(rel).name}\n---\n")

    def git(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True, encoding="utf-8")

    def link(self) -> None:
        done = subprocess.run([BASH, "tools/skill-links/link.sh"], cwd=self.root, capture_output=True, text=True,
                              encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def check(self) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(self.root / "tools/skill-links/check_staged.py"),
                               "--root", str(self.root)], cwd=self.root, capture_output=True, text=True,
                              encoding="utf-8")

    def drop_line(self, line: str) -> None:
        path = self.root / ".gitignore"
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertIn(line, lines)
        path.write_text("\n".join(x for x in lines if x != line) + "\n", encoding="utf-8")

    def test_what_link_sh_writes_is_what_the_check_expects(self):
        self.link()
        self.git("add", "-A", ".")
        done = self.check()
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "", ""))

    def test_a_skill_without_its_line_is_named(self):
        self.link()
        self.drop_line("*/skills/media-graphics")
        self.git("add", "-A", ".")
        done = self.check()
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("lacks 1 line(s)", done.stdout)
        self.assertIn("*/skills/media-graphics    (block synced-skills; departments/MEDIA/skills/media-graphics)",
                      done.stdout)

    def test_only_what_the_commit_holds_counts(self):
        self.link()
        self.drop_line("*/skills/media-graphics")
        self.git("add", "-A", ".")
        self.git("add", ".gitignore")
        self.git("rm", "-q", "--cached", "departments/MEDIA/skills/media-graphics/SKILL.md")
        self.assertEqual(self.check().returncode, 0)   # the skill is only on the disk, not in this commit

    def test_without_the_block_every_line_is_named(self):
        self.git("add", "-A", ".")                      # nothing linked: the .gitignore has no blocks
        done = self.check()
        self.assertEqual(done.returncode, 1)
        for line in ("*/skills/sa-tasks", "*/skills/media-graphics", "*/skills/org-office", "!company/skills/org-office",
                     ".*/agents/media-writer.md", "/tools/render"):
            self.assertIn(f"    {line}    ", done.stdout)
        self.assertIn("lacks 6 line(s)", done.stdout)

    def test_a_working_folder_is_no_skill(self):
        self.link()
        self.skill("departments/MEDIA/skills/media-x-workspace")
        self.git("add", "-A", ".")
        self.assertEqual(self.check().returncode, 0)

    def test_a_name_an_earlier_source_holds_gets_no_re_include(self):
        self.skill("company/skills/sa-tasks")           # the foundation keeps the name; link.sh reports the clash
        subprocess.run([BASH, "tools/skill-links/link.sh"], cwd=self.root, capture_output=True)
        self.git("add", "-A", ".")
        self.assertNotIn("!company/skills/sa-tasks", (self.root / ".gitignore").read_text(encoding="utf-8"))
        done = self.check()
        self.assertEqual((done.returncode, done.stdout), (0, ""))

    def test_a_commit_without_a_gitignore_expects_nothing(self):
        (self.root / ".gitignore").unlink()
        self.git("add", "-A", ".")
        self.assertEqual(self.check().returncode, 0)

    def test_outside_a_git_work_tree_nothing_is_checked(self):
        shutil.rmtree(self.root / ".git")
        done = self.check()
        self.assertEqual(done.returncode, 2)
        self.assertIn("check_staged.py:", done.stderr)


if __name__ == "__main__":
    unittest.main()
