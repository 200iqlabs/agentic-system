"""Tests of tools/cloud-session/links.py against throwaway repositories.

Each case builds a repository with role and skill sources and a stand-in link script that links
them the way tools/sync-skills.sh does, then runs the script as the hook would: a process with the
hook input on stdin. The events writer comes from this repository's ledger, as in the hook.

    tools/py -m unittest discover -s tools/cloud-session/tests
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

# The bash on PATH: a bare "bash" makes Windows start WSL's bash from System32, which sees no Windows paths.
BASH = shutil.which("bash") or "bash"

SCRIPT = Path(__file__).resolve().parents[1] / "links.py"
NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}
GIT_REPO_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                 "GIT_COMMON_DIR", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_PREFIX")
ROLE, OTHER, SKILL = "example-runner", "example-writer", "example-skill"
LINKER = textwrap.dedent("""\
    #!/usr/bin/env bash
    set -e
    cd "$(dirname "$0")/.."
    mkdir -p .claude/agents .claude/skills
    for f in agents/*.md; do [ -e "$f" ] || continue; ln -sfn "../../$f" ".claude/agents/$(basename "$f")"; done
    for d in skills/*/; do [ -d "$d" ] || continue; n=$(basename "$d"); ln -sfn "../../skills/$n" ".claude/skills/$n"; done
    echo "linked"
    """)
STAMP = re.compile(r" \[\d\d:\d\d UTC\]$")


class Repo:
    def __init__(self, base: Path):
        self.base = base
        self.gitconfig = base / "gitconfig"
        self.gitconfig.write_text("[user]\n\tname = Test\n\temail = test@example.test\n"
                                  "[init]\n\tdefaultBranch = master\n", encoding="utf-8")
        self.root = base / "clone"
        self.root.mkdir()
        self.git("init", "-q")
        self.write(f"agents/{ROLE}.md", "---\nname: x\n---\nrole\n")
        self.write(f"agents/{OTHER}.md", "---\nname: y\n---\nrole\n")
        self.write(f"skills/{SKILL}/SKILL.md", "---\nname: s\n---\nskill\n")
        self.write("tools/sync-skills.sh", LINKER)
        self.write(".gitignore", ".claude/agents/\n.claude/skills/\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "first")

    def env(self, **extra: str) -> dict:
        env = {k: v for k, v in os.environ.items()
               if k not in GIT_REPO_VARS and not k.startswith(("CLAUDE_CODE", "CLOUD_SESSION_"))
               and k not in ("EVENTS_WRITER", "STATION_PERSON")}
        env.update(GIT_CONFIG_GLOBAL=str(self.gitconfig), GIT_CONFIG_NOSYSTEM="1", LC_ALL="C")
        # The fixture holds one required role and skill; pin them, whatever the real deployment requires.
        env.update(CLOUD_SESSION_REQUIRED_ROLES=ROLE, CLOUD_SESSION_REQUIRED_SKILLS=SKILL)
        env.update(extra)
        return env

    def git(self, *args: str) -> str:
        r = subprocess.run(["git", *args], cwd=str(self.root), capture_output=True, text=True, encoding="utf-8",
                           env=self.env(), **NO_WINDOW)
        if r.returncode != 0:
            raise AssertionError(f"git {' '.join(args)}: {r.stderr}")
        return r.stdout.strip()

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit_all(self, message: str = "change") -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def linker_also(self, line: str) -> None:
        """The stand-in link script, committed, doing one more thing after linking."""
        self.write("tools/sync-skills.sh", LINKER + line + "\n")
        self.commit_all("linker")

    def link_now(self) -> None:
        subprocess.run([BASH, str(self.root / "tools/sync-skills.sh")], check=True, capture_output=True)

    def hooks(self) -> None:
        for name in ("pre-commit", "post-commit"):
            self.write(f".git/hooks/{name}", "#!/bin/sh\nexit 0\n")

    def run(self, command: str = "start", source: str = "startup", session: str = "s-1",
            cloud: bool = True, **env: str) -> tuple[int, str]:
        extra = dict(env)
        if cloud:
            extra["CLAUDE_CODE_REMOTE"] = "true"
        payload = json.dumps({"session_id": session, "source": source, "hook_event_name": "SessionStart"})
        r = subprocess.run([sys.executable, str(SCRIPT), command, "--root", str(self.root)], input=payload,
                           capture_output=True, text=True, encoding="utf-8", env=self.env(**extra),
                           timeout=60, **NO_WINDOW)
        # A start hook with something required unavailable answers in JSON: the context for the model and
        # one sentence for the person; otherwise a plain line. `out` is what reaches the model either way.
        self.raw, self.alarm, out = r.stdout.strip(), "", r.stdout.strip()
        if out.startswith("{"):
            data = json.loads(out)
            self.alarm = data["systemMessage"]
            if data["hookSpecificOutput"]["hookEventName"] != "SessionStart":
                raise AssertionError(f"not a SessionStart answer: {out}")
            out = data["hookSpecificOutput"]["additionalContext"]
        return r.returncode, out

    def linked(self, name: str) -> bool:
        return (self.root / ".claude/agents" / f"{name}.md").is_file()


class LinksTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="cloud-links-"))
        self.repo = Repo(self.tmp)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_station_does_nothing(self):
        code, out = self.repo.run(cloud=False)
        self.assertEqual((code, out), (0, ""))
        self.assertFalse(self.repo.linked(ROLE))

    def test_fresh_clone_links_and_says_the_role_is_not_there(self):
        code, out = self.repo.run()
        self.assertEqual(code, 0)
        self.assertTrue(self.repo.linked(ROLE) and (self.repo.root / f".claude/skills/{SKILL}/SKILL.md").is_file())
        self.assertIn(f"Rola `{ROLE}` powstała dopiero teraz", out)
        self.assertIn("nie wołasz w zastępstwie agenta ogólnego (`general-purpose`)", out)
        self.assertIn(f"Jeśli narzędzie Agent nie wymienia tego typu", out)
        self.assertIn(f"Skill `{SKILL}` dowiązany teraz — ładuje się w tej sesji.", out)
        self.assertIn(f"Inne role dowiązane dopiero teraz, w tej sesji niedostępne: `{OTHER}`", out)
        self.assertIn("role dowiązane przed startem sesji: 0", out)
        self.assertRegex(out, STAMP)
        alarm = self.repo.alarm
        self.assertIn(f"niedostępne w tej sesji — rola `{ROLE}`. Rola niedostępna → stop", alarm)
        self.assertIn("nie pracuje jako agent ogólny", alarm)
        self.assertNotIn(OTHER, alarm)                       # only what the run requires
        self.assertRegex(alarm, STAMP)

    def test_links_made_before_the_session_are_available(self):
        self.repo.link_now()
        code, out = self.repo.run()
        self.assertEqual(code, 0)
        self.assertIn(f"rola `{ROLE}` i skill `{SKILL}` są (role dowiązane przed startem sesji: 2;", out)
        self.assertNotIn("dopiero teraz", out)
        self.assertNotIn("agenta ogólnego", out)
        self.assertEqual(self.repo.alarm, "")
        self.assertFalse(self.repo.raw.startswith("{"))      # a plain line when all is there

    def test_role_source_missing_is_said_loudly(self):
        (self.repo.root / f"agents/{ROLE}.md").unlink()
        code, out = self.repo.run()
        self.assertEqual(code, 0)
        self.assertIn(f"Roli `{ROLE}` nie ma w tym klonie także po skrypcie dowiązań:", out)
        self.assertIn("nie zastępujesz jej agentem ogólnym ani inną rolą", out)
        self.assertIn(f"niedostępne w tej sesji — rola `{ROLE}`.", self.repo.alarm)

    def test_skill_missing_is_said_loudly(self):
        shutil.rmtree(self.repo.root / f"skills/{SKILL}")
        code, out = self.repo.run()
        self.assertIn(f"Skilla `{SKILL}` nie ma w tym klonie: przebieg, który go wymaga, się nie zaczyna", out)
        self.assertIn(f"skill `{SKILL}`", self.repo.alarm)

    def test_failing_link_script_is_named(self):
        self.repo.write("tools/sync-skills.sh", "#!/usr/bin/env bash\necho 'boom: no python' >&2\nexit 3\n")
        code, out = self.repo.run()
        self.assertEqual(code, 0)
        self.assertIn("skrypt dowiązań zakończył się kodem 3: boom: no python", out)
        self.assertIn(f"Roli `{ROLE}` nie ma w tym klonie także po skrypcie dowiązań (skrypt dowiązań zakończył", out)

    # links.py runs only in a cloud session, a Linux container; on Windows subprocess.run waits after a timeout
    # for the pipes the script's own `sleep` still holds, so the cut-off is measured where the code runs (and on macOS)
    @unittest.skipIf(os.name == "nt", "cloud-only code: the cut-off of a child's children is POSIX behaviour")
    def test_slow_link_script_is_cut_off(self):
        self.repo.write("tools/sync-skills.sh", "#!/usr/bin/env bash\nsleep 20\n")
        started = time.monotonic()
        code, out = self.repo.run(CLOUD_SESSION_LINKS_TIMEOUT="1")
        self.assertEqual(code, 0)
        self.assertLess(time.monotonic() - started, 15)
        self.assertIn("skrypt dowiązań przerwany po 1 s", out)

    def test_absent_link_script_is_named(self):
        code, out = self.repo.run(CLOUD_SESSION_LINKS_SCRIPT="tools/none.sh")
        self.assertIn("brak skryptu dowiązań `tools/none.sh`", out)
        self.assertFalse(self.repo.linked(ROLE))

    def test_link_script_change_to_a_listed_tracked_file_is_restored(self):
        self.repo.linker_also("printf '# trimmed by the linker\\n' >> .gitignore")
        code, out = self.repo.run()
        self.assertEqual(code, 0)
        self.assertEqual(self.repo.git("status", "--porcelain", "-uno"), "")
        self.assertIn("Skrypt dowiązań zmienił plik śledzony `.gitignore` — przywrócony z HEAD", out)

    def test_listed_file_changed_before_the_script_is_left_alone(self):
        self.repo.linker_also("printf '# trimmed by the linker\\n' >> .gitignore")
        with (self.repo.root / ".gitignore").open("a", encoding="utf-8") as f:
            f.write("# the person's own line\n")
        _, out = self.repo.run()
        text = (self.repo.root / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("# the person's own line", text)
        self.assertIn("# trimmed by the linker", text)
        self.assertNotIn("Skrypt dowiązań zmienił", out)

    def test_other_tracked_file_changed_by_the_script_is_named_not_restored(self):
        self.repo.write("notes.md", "a\n")
        self.repo.write("sessions/s-1.md", "entry\n")
        self.repo.commit_all()
        self.repo.linker_also("echo b >> notes.md; echo rewritten >> sessions/s-1.md")
        _, out = self.repo.run(session="s-1")
        self.assertIn("Skrypt dowiązań zmienił pliki śledzone `notes.md` — zostawione", out)
        self.assertNotIn("sessions/s-1.md", out)                     # this session's own file: not the script's
        self.assertIn("b", (self.repo.root / "notes.md").read_text(encoding="utf-8"))

    def test_git_hooks_are_reported(self):
        _, out = self.repo.run()
        self.assertIn("Haki gita: brak — commit tej sesji nie przeliczy indeksu rejestru zadań", out)
        self.assertIn("`bash tools/hooks/install.sh`", out)
        self.repo.hooks()
        _, out = self.repo.run()
        self.assertIn("Haki gita: zainstalowane.", out)

    def test_events_writer_is_reported(self):
        _, out = self.repo.run(EVENTS_WRITER="bob")
        self.assertIn("Dziennik zdarzeń: piszący `bob`.", out)
        _, out = self.repo.run()
        self.assertIn("Dziennik zdarzeń: piszący nieustalony (dziennik nie wie, kto pisze)", out)
        self.assertIn("ustaw `STATION_PERSON` w środowisku chmury", out)
        _, out = self.repo.run(STATION_PERSON="bob")
        self.assertIn("Dziennik zdarzeń: piszący `bob`.", out, "the station's person reaches the ledger")

    def test_compaction_repeats_only_a_kept_warning(self):
        self.repo.run(session="s-1")
        code, out = self.repo.run(source="compact", session="s-1")
        self.assertEqual(code, 0)
        self.assertIn("(przypomnienie po kompaktowaniu)", out)
        self.assertEqual(self.repo.alarm, "")                # the person saw it at the start
        self.assertIn(f"Rola `{ROLE}` powstała dopiero teraz", out)
        self.assertNotIn("Haki gita", out)
        self.assertEqual(self.repo.run(source="compact", session="s-2")[1], "")
        self.repo.run(source="resume", session="s-1")       # links now there before the start
        self.assertEqual(self.repo.run(source="compact", session="s-1")[1], "")

    def test_resume_after_linking_finds_the_role(self):
        self.repo.run(session="s-1")
        _, out = self.repo.run(source="resume", session="s-1")
        self.assertIn(f"rola `{ROLE}` i skill `{SKILL}` są", out)
        self.assertNotIn("dopiero teraz", out)

    def test_check_reports_without_linking(self):
        code, out = self.repo.run(command="check", cloud=False)
        self.assertEqual(code, 0)
        self.assertFalse(self.repo.linked(ROLE))
        self.assertIn("role dowiązane: 0; bez uruchamiania skryptu dowiązań", out)
        self.assertIn(f"Roli `{ROLE}` nie ma w tym klonie: zadanie", out)
        self.assertFalse(self.repo.raw.startswith("{"))      # `check` is read by a person: always a line
        self.repo.link_now()
        _, out = self.repo.run(command="check", cloud=False)
        self.assertIn(f"rola `{ROLE}` i skill `{SKILL}` są (role dowiązane: 2;", out)

    def test_outside_git_still_reports(self):
        def writable(func, target, _error):   # git's object files are read-only, which Windows refuses to delete
            os.chmod(target, stat.S_IWRITE)
            func(target)
        shutil.rmtree(self.repo.root / ".git",
                      **({"onexc": writable} if sys.version_info >= (3, 12) else {"onerror": writable}))
        code, out = self.repo.run()
        self.assertEqual(code, 0)
        self.assertNotIn("Haki gita", out)
        self.assertIn(f"Rola `{ROLE}` powstała dopiero teraz", out)


if __name__ == "__main__":
    unittest.main()
