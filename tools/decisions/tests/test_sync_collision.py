"""A collision of decision numbers between two stations, carried through the git synchronisation — run with
`tools/py -m unittest tools/decisions/tests/test_sync_collision.py`.

Two stations clone one origin. Each writes a decision with `decisions.py new` before seeing the other's, so
both take the same next number (D4); station B pushes first. Station A then goes through the mechanical part
of the sync skill (`skills/sa-sync-git/SKILL.md`, steps 3, 4, 5b and 5c) with the real tools: the forecast of
collisions, the merge with origin, the view's conflict resolved from origin's side (`resolve.py auto`), the
renumbering of our numbers (`counters.py plan` and `rewrite --apply`), the views regenerated
(`decisions.py view --all`) and the final checks. What a person relies on: origin's decision keeps D4, ours
becomes D5 in its file and in every reference we wrote, the view shows both under their numbers, nothing is
left for a person, and station B, pulling the result, finds every view in step.

The tools are copied from this repository into the throwaway origin, with a declaration of numbered
registers that names only the decision register; hooks are off in every clone, as in the sync's worktree. The
deployment reader comes along with its file, because the decision number reads the main branch from it, and the
origin starts on that branch.
"""

import importlib.util
import re
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[3]
ENTITY = "departments/EXAMPLE_DEPARTMENT"
VIEW = f"{ENTITY}/data/rejestr-decyzji.md"
FOLDER = f"{ENTITY}/decisions"
# The series register — every decision of the repository; the sync counts its rows (LABS-773).
SERIES = "registry/decisions/_index.md"
TOOLS = ("tools/decisions", "tools/sync-git", "tools/decision-number", "tools/deployment")
INTRO = ("---\ndescription: Widok rejestru decyzji (symulacja).\n---\n\n# Rejestr decyzji (widok generowany)\n\n"
         "<!-- AUTO:START -->\n<!-- AUTO:END -->\n")
SYNC_CONFIG = {
    "exclude": ["sessions/*", "events/*", "context/tasks/_index.md"],
    "counters": [
        {"name": "decyzje", "registry": SERIES, "entry": r"^\|\s*D(?P<num>\d+)\s*\|", "reference": r"\bD(?P<num>\d+)\b"},
        {"name": "reguly-rejestru-decyzji", "registry": SERIES, "entry": r"^\|\s*R(?P<num>\d+)\s*\|",
         "reference": r"\bR(?P<num>\d+)\b"},
    ],
}


def main_branch() -> str:
    """The main branch the copied tools read — `main_branch` in tools/deployment/deployment.yaml through its reader,
    DEPLOYMENT_MAIN_BRANCH overriding it (env() passes the variable on)."""
    spec = importlib.util.spec_from_file_location("sync_collision_deployment", REPO / "tools/deployment/deployment.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.main_branch()


MAIN = main_branch()


def copy_with_scheme(source: Path, target: Path, scheme: str) -> None:
    """Copy a YAML file of the live configuration (the task contract, the decisions settings) with `id_scheme` stated.
    The live value is the repository's choice, not the test's — `entity-random` here and in a client's repository from
    the start — so every copy made into a throwaway origin goes through this function and says which scheme it tests."""
    data = yaml.safe_load(source.read_text(encoding="utf-8"))
    data["id_scheme"] = scheme
    if isinstance(data.get("origin"), dict):  # the test decisions come before the field, as they did here
        data["origin"]["required_from"] = "D1000"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def env() -> dict:
    out = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    out.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", PYTHONIOENCODING="utf-8",
               GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
    return out


class SyncCollision(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="decisions-sync-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        seed = self.tmp / "seed"
        for rel in TOOLS:
            shutil.copytree(REPO / rel, seed / rel, ignore=shutil.ignore_patterns("__pycache__", "tests"))
        (seed / "tools/sync-git/config.yaml").write_text(yaml.safe_dump(SYNC_CONFIG, allow_unicode=True), encoding="utf-8")
        copy_with_scheme(seed / "tools/decisions/config.yaml", seed / "tools/decisions/config.yaml", "sequential")
        copy_with_scheme(REPO / "tools/tasks/schema.yaml", seed / "tools/tasks/schema.yaml", "sequential")
        self.put(seed, VIEW, INTRO)
        for n, title in ((1, "Pierwsza"), (2, "Druga"), (3, "Trzecia")):
            self.put(seed, f"{FOLDER}/{title.lower()}.md", self.decision(f"D{n}", title))
        self.ok(self.tool(seed, "tools/decisions/decisions.py", "view", "--registry", VIEW))
        self.ok(self.tool(seed, "tools/decisions/decisions.py", "series"))
        self.git(seed, "init", "-q", "-b", MAIN)
        self.git(seed, "add", "-A")
        self.git(seed, "commit", "-qm", "start: D1–D3")
        self.git(self.tmp, "clone", "-q", "--bare", str(seed), str(self.tmp / "origin.git"))
        self.a, self.b = self.tmp / "station-a", self.tmp / "station-b"
        for clone in (self.a, self.b):
            self.git(self.tmp, "clone", "-q", str(self.tmp / "origin.git"), str(clone))
            self.git(clone, "config", "core.hooksPath", os.devnull)

    # --- helpers --------------------------------------------------------------------------------

    @staticmethod
    def decision(decision_id: str, title: str) -> str:
        return (f"---\nid: {decision_id}\ntitle: \"{title}\"\nstatus: accepted\ndate: 2026-10-13\n---\n\n"
                f"## Decision\n\n{title}.\n")

    @staticmethod
    def put(root: Path, rel: str, text: str) -> None:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def git(self, cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        done = subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "merge.conflictstyle=merge", *args],
                              cwd=cwd, capture_output=True, text=True, encoding="utf-8", env=env())
        if check and done.returncode != 0:
            self.fail(f"git {' '.join(args)} in {cwd.name}: {done.stderr}{done.stdout}")
        return done

    def tool(self, cwd: Path, script: str, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(cwd / script), *args], cwd=cwd, capture_output=True, text=True,
                              encoding="utf-8", env=env())

    def ok(self, done: subprocess.CompletedProcess) -> str:
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)
        return done.stdout

    def write_decision(self, station: Path, title: str, note: str) -> str:
        """What a session does: `new`, the sections filled, a note that cites the number, one commit."""
        # An explicit date, so the view rows the test expects do not depend on the day it runs.
        out = self.ok(self.tool(station, "tools/decisions/decisions.py", "new", "--registry", VIEW, "--origin", "direction", "--date", "2026-10-13", "--title", title,
                                "--section", f"Decision={title}.", "--section", "Author=symulacja"))
        path, number = out.splitlines()[0], out.splitlines()[1].split(" written")[0]
        self.put(station, f"{ENTITY}/data/{note}.md", f"# Notatka\n\nRozstrzyga to {number} — {title}.\n")
        self.git(station, "add", "-A")
        self.git(station, "commit", "-qm", f"decyzja {number}: {title}")
        return path

    def header_id(self, station: Path, rel: str) -> str:
        text = (station / rel).read_text(encoding="utf-8")
        return yaml.safe_load(text.split("\n---\n", 1)[0][4:])["id"]

    # --- the run ----------------------------------------------------------------------------------

    def test_two_stations_take_d4_and_the_sync_renumbers_ours_to_d5(self):
        theirs = self.write_decision(self.b, "Decyzja stacji B", "notatka-b")
        self.git(self.b, "push", "-q", "origin", MAIN)
        ours = self.write_decision(self.a, "Decyzja stacji A", "notatka-a")
        self.assertEqual((self.header_id(self.b, theirs), self.header_id(self.a, ours)), ("D4", "D4"))

        # Step 3: the forecast, before the merge — the collision is named.
        self.git(self.a, "fetch", "-q", "origin")
        old_head = self.git(self.a, "rev-parse", "HEAD").stdout.strip()
        forecast = self.tool(self.a, "tools/sync-git/counters.py", "collisions", "--against", f"origin/{MAIN}")
        self.assertIn("D4", forecast.stdout + forecast.stderr)

        # Step 4 and 5b: the merge; the view conflicts and is resolved from origin's side, the merge committed.
        merged = self.git(self.a, "merge", "--no-edit", f"origin/{MAIN}", check=False)
        self.assertNotEqual(merged.returncode, 0, "both stations added a row at the same place of the view")
        conflicted = self.git(self.a, "diff", "--name-only", "--diff-filter=U").stdout.split()
        self.assertEqual(sorted(conflicted), sorted([VIEW, SERIES]), "the view and the series register conflict")
        for generated in (VIEW, SERIES):
            self.ok(self.tool(self.a, "tools/sync-git/resolve.py", "auto", generated))
            self.assertNotIn("<<<<<<<", (self.a / generated).read_text(encoding="utf-8"))
        self.git(self.a, "add", VIEW, SERIES)
        self.git(self.a, "commit", "-q", "--no-edit")
        check = self.tool(self.a, "tools/decisions/decisions.py", "check", "--all")
        self.assertEqual(check.returncode, 1)
        self.assertIn("id D4 also in", check.stdout)  # two files hold D4 until the renumbering

        # Step 5c: our number gives way, in the file and in the note; origin's stays.
        plan = self.ok(self.tool(self.a, "tools/sync-git/counters.py", "plan", "--upstream", f"origin/{MAIN}",
                                 "--old", old_head))
        self.assertIn("D5", plan)
        self.ok(self.tool(self.a, "tools/sync-git/counters.py", "rewrite", "--upstream", f"origin/{MAIN}",
                          "--old", old_head, "--apply"))
        self.assertEqual((self.header_id(self.a, theirs), self.header_id(self.a, ours)), ("D4", "D5"))
        self.assertIn("Rozstrzyga to D5", (self.a / f"{ENTITY}/data/notatka-a.md").read_text(encoding="utf-8"))
        self.assertIn("Rozstrzyga to D4", (self.a / f"{ENTITY}/data/notatka-b.md").read_text(encoding="utf-8"))

        # The line the skill adds after the renumbering: the views regenerated, then the final checks.
        check = self.tool(self.a, "tools/decisions/decisions.py", "check", "--all")
        self.assertEqual(check.returncode, 1, check.stdout)
        self.assertIn("run `view`", check.stdout)
        self.ok(self.tool(self.a, "tools/decisions/decisions.py", "view", "--all"))
        view = (self.a / VIEW).read_text(encoding="utf-8")
        self.assertRegex(view, r"\| D4 \| 2026-10-13 \| przyjęta \| \[Decyzja stacji B\]\(\.\./decisions/decyzja-stacji-b\.md\) \|")
        self.assertRegex(view, r"\| D5 \| 2026-10-13 \| przyjęta \| \[Decyzja stacji A\]\(\.\./decisions/decyzja-stacji-a\.md\) \|")
        series = (self.a / SERIES).read_text(encoding="utf-8")
        self.assertIn("| D4 | 2026-10-13 | EXAMPLE_DEPARTMENT | przyjęta | [Decyzja stacji B]", series)
        self.assertIn("| D5 | 2026-10-13 | EXAMPLE_DEPARTMENT | przyjęta | [Decyzja stacji A]", series)
        self.assertEqual(self.tool(self.a, "tools/decisions/decisions.py", "check", "--all").returncode, 0)
        self.ok(self.tool(self.a, "tools/sync-git/counters.py", "verify"))
        self.git(self.a, "add", "-A")
        self.git(self.a, "commit", "-qm", "renumeracja: nasza D4 → D5, widok przeliczony")
        self.git(self.a, "push", "-q", "origin", MAIN)

        # Station B pulls the result: every view in step with its files, at the commit it now holds.
        self.git(self.b, "pull", "-q", "--no-rebase", "origin", MAIN)
        self.assertEqual(self.tool(self.b, "tools/decisions/decisions.py", "check", "--all").returncode, 0)
        self.assertEqual((self.header_id(self.b, theirs), self.header_id(self.b, ours)), ("D4", "D5"))
        number = self.ok(self.tool(self.b, "tools/decision-number/decision_number.py")).splitlines()[0]
        self.assertEqual(number, "next: D6")


COMPANY_VIEW = "company/data/rejestr-decyzji.md"
COMPANY_FOLDER = "company/decisions"
TASK_MODULES = ("tools/tasks/id_alloc.py", "tools/tasks/layout.py", "tools/tasks/task_header.py")
DRAWN_SYNC_CONFIG = {
    **SYNC_CONFIG,
    "counters": [dict(SYNC_CONFIG["counters"][0],
                      drawn_entry=r"^\|\s*(?P<id>[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*-D\d{4})\s*\|",
                      drawn_reference=r"(?<![\w-])(?P<id>[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*-D\d{4})(?![\w-])"),
                 SYNC_CONFIG["counters"][1]],
}


class DrawnSyncCollision(SyncCollision):
    """D943: a client's repository draws `<entity prefix>-D<NNNN>`. Both stations end up with `org-D4821` (forced here
    with --id, as two draws of one number would); station B pushes first. The sync keeps origin's, draws ours again
    in the same prefix — in its file and in every reference we wrote — and the views and the series register come out
    in step on both stations."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="decisions-sync-drawn-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        seed = self.tmp / "seed"
        for rel in TOOLS:
            shutil.copytree(REPO / rel, seed / rel, ignore=shutil.ignore_patterns("__pycache__", "tests"))
        for rel in TASK_MODULES:
            (seed / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, seed / rel)
        copy_with_scheme(REPO / "tools/tasks/schema.yaml", seed / "tools/tasks/schema.yaml", "entity-random")
        (seed / "tools/sync-git/config.yaml").write_text(yaml.safe_dump(DRAWN_SYNC_CONFIG, allow_unicode=True),
                                                         encoding="utf-8")
        copy_with_scheme(seed / "tools/decisions/config.yaml", seed / "tools/decisions/config.yaml", "entity-random")
        self.put(seed, "company/status.md", "# Firma\n")
        self.put(seed, "company/company.yaml", "prefix: org\n")
        self.put(seed, COMPANY_VIEW, INTRO)
        self.put(seed, f"{COMPANY_FOLDER}/pierwsza.md", self.decision("org-D1111", "Pierwsza").replace(
            "date: 2026-10-13\n", "date: 2026-10-13\norigin: direction\n"))
        self.ok(self.tool(seed, "tools/decisions/decisions.py", "view", "--registry", COMPANY_VIEW))
        self.ok(self.tool(seed, "tools/decisions/decisions.py", "series"))
        self.git(seed, "init", "-q", "-b", MAIN)
        self.git(seed, "add", "-A")
        self.git(seed, "commit", "-qm", "start: org-D1111")
        self.git(self.tmp, "clone", "-q", "--bare", str(seed), str(self.tmp / "origin.git"))
        self.a, self.b = self.tmp / "station-a", self.tmp / "station-b"
        for clone in (self.a, self.b):
            self.git(self.tmp, "clone", "-q", str(self.tmp / "origin.git"), str(clone))
            self.git(clone, "config", "core.hooksPath", os.devnull)

    def write_drawn(self, station: Path, title: str, note: str) -> str:
        out = self.ok(self.tool(station, "tools/decisions/decisions.py", "new", "--registry", COMPANY_VIEW, "--origin",
                                "direction", "--date", "2026-10-25", "--id", "org-D4821", "--title", title,
                                "--section", f"Decision={title}."))
        path, number = out.splitlines()[0], out.splitlines()[1].split(" written")[0]
        self.put(station, f"company/data/{note}.md", f"# Notatka\n\nRozstrzyga to {number} — {title}.\n")
        self.git(station, "add", "-A")
        self.git(station, "commit", "-qm", f"decyzja {number}: {title}")
        return path

    # The series case is SyncCollision's own; this class borrows only its helpers.
    test_two_stations_take_d4_and_the_sync_renumbers_ours_to_d5 = None

    def test_two_stations_draw_one_id_and_the_sync_draws_ours_again_in_the_same_prefix(self):
        theirs = self.write_drawn(self.b, "Decyzja stacji B", "notatka-b")
        self.git(self.b, "push", "-q", "origin", MAIN)
        ours = self.write_drawn(self.a, "Decyzja stacji A", "notatka-a")

        self.git(self.a, "fetch", "-q", "origin")
        old_head = self.git(self.a, "rev-parse", "HEAD").stdout.strip()
        forecast = self.tool(self.a, "tools/sync-git/counters.py", "collisions", "--against", f"origin/{MAIN}")
        self.assertIn("kolizje org-D4821", forecast.stdout, forecast.stderr)

        merged = self.git(self.a, "merge", "--no-edit", f"origin/{MAIN}", check=False)
        self.assertNotEqual(merged.returncode, 0)
        for generated in (COMPANY_VIEW, SERIES):
            self.ok(self.tool(self.a, "tools/sync-git/resolve.py", "auto", generated))
        self.git(self.a, "add", COMPANY_VIEW, SERIES)
        self.git(self.a, "commit", "-q", "--no-edit")
        check = self.tool(self.a, "tools/decisions/decisions.py", "check", "--all")
        self.assertEqual(check.returncode, 1)
        self.assertIn("id org-D4821 also in", check.stdout)

        plan = self.ok(self.tool(self.a, "tools/sync-git/counters.py", "plan", "--upstream", f"origin/{MAIN}",
                                 "--old", old_head))
        new = re.search(r"org-D4821→(org-D[1-9]\d{3})", plan).group(1)
        self.ok(self.tool(self.a, "tools/sync-git/counters.py", "rewrite", "--upstream", f"origin/{MAIN}",
                          "--old", old_head, "--apply"))
        self.assertEqual((self.header_id(self.a, theirs), self.header_id(self.a, ours)), ("org-D4821", new))
        self.assertIn(f"Rozstrzyga to {new}", (self.a / "company/data/notatka-a.md").read_text(encoding="utf-8"))
        self.assertIn("Rozstrzyga to org-D4821", (self.a / "company/data/notatka-b.md").read_text(encoding="utf-8"))

        self.ok(self.tool(self.a, "tools/decisions/decisions.py", "view", "--all"))
        view = (self.a / COMPANY_VIEW).read_text(encoding="utf-8")
        self.assertIn("| org-D4821 | 2026-10-25 | przyjęta | [Decyzja stacji B]", view)
        self.assertIn(f"| {new} | 2026-10-25 | przyjęta | [Decyzja stacji A]", view)
        series = (self.a / SERIES).read_text(encoding="utf-8")
        self.assertIn(f"| {new} | 2026-10-25 | company | przyjęta | [Decyzja stacji A]", series)
        self.assertEqual(self.tool(self.a, "tools/decisions/decisions.py", "check", "--all").returncode, 0)
        self.ok(self.tool(self.a, "tools/sync-git/counters.py", "verify"))
        self.git(self.a, "add", "-A")
        self.git(self.a, "commit", "-qm", f"nowe losowanie: nasza org-D4821 → {new}")
        self.git(self.a, "push", "-q", "origin", MAIN)

        self.git(self.b, "pull", "-q", "--no-rebase", "origin", MAIN)
        self.assertEqual(self.tool(self.b, "tools/decisions/decisions.py", "check", "--all").returncode, 0)
        drawn = self.ok(self.tool(self.b, "tools/decision-number/decision_number.py", "--entity", "company"))
        self.assertRegex(drawn.splitlines()[0], r"^next: org-D[1-9]\d{3}$")
        self.assertNotIn(drawn.splitlines()[0][len("next: "):], {"org-D1111", "org-D4821", new})


if __name__ == "__main__":
    unittest.main()
