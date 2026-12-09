"""counters.py na prawdziwych repozytoriach próbnych: rebase z konfliktem, blame, zapis.

    tools/py -m unittest discover -s tools/sync-git/tests
"""
import os, re, subprocess, sys, tempfile, textwrap, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(os.path.dirname(HERE), "counters.py")

CONFIG = textwrap.dedent("""\
    exclude:
      - "sessions/*"
    counters:
      - name: decyzje
        registry: rejestr.md
        entry: '^\\|\\s*D(?P<num>\\d+)\\s*\\|'
        reference: '\\bD(?P<num>\\d+)\\b'
      - name: sprawdzenia
        registry: lint/README.md
        entry: '^\\|\\s*(?P<num>\\d+)\\s*\\|\\s*`(?P<key>[a-z0-9-]+)`'
        reference: '#(?P<num>\\d+)\\b'
        not_context: '(?i)(\\bPR|=\\s*["'']?)\\s*$'
        keyed: '^\\s*(?:\\|\\s*)?(?P<num>\\d+)(?:\\s*\\||\\.\\s)'
    """)


class GitRepo(unittest.TestCase):
    # Konfiguracja lokalna repozytorium próbnego, więc obejmuje też gita wołanego przez
    # narzędzie. Bez niej core.autocrlf=true z konfiguracji systemowej gita na Windowsie
    # (04.10.2026) dawał po checkoucie CRLF i asercje na `\n` padały niezależnie od kodu.
    autocrlf = "false"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.git("init", "-q", "-b", "main")
        self.git("config", "core.autocrlf", self.autocrlf)
        self.write("sync.yaml", CONFIG)

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *a, ok=True):
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                   GIT_COMMITTER_EMAIL="t@t", GIT_EDITOR="true")
        r = subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *a],
                           cwd=self.root, capture_output=True, text=True, encoding="utf-8", env=env)
        if ok and r.returncode:
            raise AssertionError(f"git {a}: {r.stdout}{r.stderr}")
        return r

    def write(self, path, text):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def read(self, path):
        with open(os.path.join(self.root, path), encoding="utf-8", newline="") as f:
            return f.read()

    def commit(self, msg, **files):
        for p, t in files.items():
            self.write(p.replace("__", "/"), t)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", msg)
        return self.git("rev-parse", "HEAD").stdout.strip()

    def run_tool(self, *a):
        return subprocess.run([sys.executable, TOOL, *a, "--config", os.path.join(self.root, "sync.yaml")],
                              cwd=self.root, capture_output=True, text=True, encoding="utf-8")

    def rebase_resolving(self, onto, resolutions):
        """Rebase z rozwiązywaniem konfliktów: {ścieżka: treść po rozwiązaniu}."""
        r = self.git("rebase", onto, ok=False)
        while r.returncode:
            conflicted = self.git("diff", "--name-only", "--diff-filter=U").stdout.split()
            self.assertTrue(conflicted, r.stdout + r.stderr)
            for p in conflicted:
                self.write(p, resolutions[p])
                self.git("add", p)
            r = self.git("-c", "core.editor=true", "rebase", "--continue", ok=False)


REG_BASE = "| # | Data | Decyzja |\n|---|---|---|\n| D1 | 2026-09-01 | pierwsza |\n| D2 | 2026-09-02 | druga |\n"
ROW_THEIRS = "| D3 | 2026-09-29 | ich trzecia |\n"
ROWS_OURS = "| D3 | 2026-09-29 | nasza trzecia |\n| D4 | 2026-09-29 | nasza czwarta, rozwija D3 |\n"
LINT_BASE = "| # | Check | Level |\n|---|---|---|\n| 1 | `first` | ERROR |\n| 2 | `second` | WARN |\n"


class Decisions(GitRepo):
    """Obie stacje nadały D3; nasza dołożyła D4. Origin zostaje przy D3, nasze → D4, D5."""

    def build(self):
        self.commit("base", **{"rejestr.md": REG_BASE, "shared.md": "Wstęp.\n", "lint__README.md": LINT_BASE})
        self.git("branch", "upstream")
        self.git("checkout", "-q", "upstream")
        self.upstream_mixed = "Alice settled the retention question in D3 yesterday afternoon."
        self.commit("ich decyzja", **{"rejestr.md": REG_BASE + ROW_THEIRS,
                                      "ich.md": "Kopia transkryptów — D3.\n",
                                      "shared.md": "Wstęp.\n" + self.upstream_mixed + "\n"})
        self.git("checkout", "-q", "main")
        self.ours_mixed = "We settled the sales state field in D3 this very morning."
        self.commit("nasze decyzje", **{"rejestr.md": REG_BASE + ROWS_OURS,
                                        "shared.md": "Wstęp.\n" + self.ours_mixed + "\n"})
        self.commit("notatka", **{
            "notatka.md": "Pole stanu (D3) i playbook (D4); łańcuch w jednej linii: D3 potem D4.\n"
                          "<!-- AUTO:START -->\n| D3 w sekcji generowanej |\n<!-- AUTO:END -->\n",
            "sessions__s1.md": "Sesja dotknęła D3 i D4.\n"})
        self.git("tag", "old")
        self.rebase_resolving("upstream", {
            "rejestr.md": REG_BASE + ROW_THEIRS + ROWS_OURS,
            "shared.md": "Wstęp.\n" + self.upstream_mixed + " " + self.ours_mixed + "\n"})

    def test_collisions_before_rebase(self):
        self.commit("base", **{"rejestr.md": REG_BASE, "lint__README.md": LINT_BASE})
        self.git("branch", "upstream")
        self.git("checkout", "-q", "upstream")
        self.commit("ich", **{"rejestr.md": REG_BASE + ROW_THEIRS})
        self.git("checkout", "-q", "main")
        self.commit("nasze", **{"rejestr.md": REG_BASE + ROWS_OURS})
        r = self.run_tool("collisions", "--against", "upstream")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("decyzje: kolizje D3; po scaleniu nasze D3→D4, D4→D5", r.stdout)
        self.assertIn("sprawdzenia: brak kolizji", r.stdout)
        self.assertIn("1 kolizji zapowiedzianych", r.stdout)

    def test_no_collision_without_theirs(self):
        self.commit("base", **{"rejestr.md": REG_BASE})
        self.git("branch", "upstream")
        self.commit("nasze", **{"rejestr.md": REG_BASE + ROWS_OURS})
        r = self.run_tool("collisions", "--against", "upstream")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_plan_splits_ours_theirs_mixed(self):
        self.build()
        r = self.run_tool("plan", "--upstream", "upstream", "--old", "old")
        out = r.stdout
        self.assertEqual(r.returncode, 1, out + r.stderr)  # 1: jest wiersz mieszany do ręki
        self.assertIn("mapa naszych: D3→D4, D4→D5", out)
        self.assertIn("nasze   rejestr.md:6  D3→D4", out)
        self.assertIn("nasze   rejestr.md:7  D3→D4", out)  # „rozwija D3” w naszym wierszu
        self.assertIn("nasze   rejestr.md:7  D4→D5", out)
        self.assertNotIn("nasze   rejestr.md:5", out)  # wiersz originu
        self.assertIn("cudze zostają 2", out)  # wiersz rejestru originu i ich.md
        self.assertIn("mieszane 2", out)
        self.assertIn("shared.md:2  D3→D4 jeśli nasze · podpowiedź: cudze", out)
        self.assertIn("shared.md:2  D3→D4 jeśli nasze · podpowiedź: nasze", out)
        self.assertIn("sessions/s1.md (2)", out)

    def test_rewrite_applies_ours_only_in_one_pass(self):
        self.build()
        r = self.run_tool("rewrite", "--upstream", "upstream", "--old", "old", "--apply")
        self.assertIn("[+] przepisano", r.stdout, r.stderr)
        self.assertEqual(self.read("rejestr.md"), REG_BASE + ROW_THEIRS
                         + "| D4 | 2026-09-29 | nasza trzecia |\n| D5 | 2026-09-29 | nasza czwarta, rozwija D4 |\n")
        nota = self.read("notatka.md")
        # jednym przebiegiem: D3→D4 i D4→D5, a nie łańcuchem D3→D4→D5
        self.assertIn("Pole stanu (D4) i playbook (D5); łańcuch w jednej linii: D4 potem D5.", nota)
        self.assertIn("| D3 w sekcji generowanej |", nota)  # sekcja AUTO — przepisze generator
        self.assertEqual(self.read("ich.md"), "Kopia transkryptów — D3.\n")
        self.assertEqual(self.read("sessions/s1.md"), "Sesja dotknęła D3 i D4.\n")
        self.assertIn(self.upstream_mixed + " " + self.ours_mixed, self.read("shared.md"))  # do ręki
        v = self.run_tool("verify")
        self.assertEqual(v.returncode, 0, v.stdout)

    def test_uncommitted_line_is_not_guessed(self):
        self.build()
        self.write("notatka.md", self.read("notatka.md").replace("Pole stanu", "Pole stanu dnia"))
        r = self.run_tool("plan", "--upstream", "upstream", "--old", "old")
        self.assertIn("NIEPEWNE notatka.md:1  D3 — zmiana niezacommitowana", r.stdout)

    def test_verify_reports_duplicates(self):
        self.build()
        v = self.run_tool("verify")
        self.assertEqual(v.returncode, 1)
        self.assertIn("decyzje: wpisów 5, duplikatów 1 — D3", v.stdout)


class LintChecks(GitRepo):
    """Numer sprawdzenia lintera: `#N` w treści i goła liczba tylko obok klucza sprawdzenia."""

    def test_hash_form_and_keyed_bare_number(self):
        self.commit("base", **{"rejestr.md": REG_BASE, "lint__README.md": LINT_BASE,
                               "triage.md": "| # | Film |\n|---|---|\n"})
        self.git("branch", "upstream")
        self.git("checkout", "-q", "upstream")
        self.commit("ich check", **{"lint__README.md": LINT_BASE + "| 3 | `interpreter-by-name` | ERROR |\n"})
        self.git("checkout", "-q", "main")
        self.commit("nasz check", **{
            "lint__README.md": LINT_BASE + "| 3 | `rules-size` | WARN |\n",
            "spec.md": "3. **długość pliku reguł** (`rules-size`) — check #3.\n",
            "zadanie.md": "Linter kończy się błędami #3; test PR #3 przeszedł; kolor bg=\"#3\".\n",
            "triage.md": "| # | Film |\n|---|---|\n| 3 | film o agentach |\n"})
        self.git("tag", "old")
        self.rebase_resolving("upstream", {
            "lint/README.md": LINT_BASE + "| 3 | `interpreter-by-name` | ERROR |\n| 3 | `rules-size` | WARN |\n"})
        r = self.run_tool("rewrite", "--upstream", "upstream", "--old", "old", "--apply")
        self.assertIn("mapa naszych: #3→#4", r.stdout, r.stderr)
        self.assertEqual(self.read("lint/README.md"),
                         LINT_BASE + "| 3 | `interpreter-by-name` | ERROR |\n| 4 | `rules-size` | WARN |\n")
        self.assertEqual(self.read("spec.md"), "4. **długość pliku reguł** (`rules-size`) — check #4.\n")
        self.assertEqual(self.read("zadanie.md"),
                         "Linter kończy się błędami #4; test PR #3 przeszedł; kolor bg=\"#3\".\n")
        self.assertIn("| 3 | film o agentach |", self.read("triage.md"))





DRAWN_CONFIG = CONFIG.replace(
    "    reference: '\\bD(?P<num>\\d+)\\b'\n",
    "    reference: '\\bD(?P<num>\\d+)\\b'\n"
    "    drawn_entry: '^\\|\\s*(?P<id>[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*-D\\d{4})\\s*\\|'\n"
    "    drawn_reference: '(?<![\\w-])(?P<id>[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*-D\\d{4})(?![\\w-])'\n", 1)
DRAWN_BASE = "| # | Data | Decyzja |\n|---|---|---|\n| D1 | 2026-09-01 | pierwsza |\n| org-D1111 | 2026-10-20 | wylosowana |\n"
DRAWN_THEIRS = "| org-D4821 | 2026-10-25 | ich |\n"
DRAWN_OURS = "| org-D4821 | 2026-10-25 | nasza |\n| alpha-D4821 | 2026-10-25 | działu |\n"


class DrawnDecisions(GitRepo):
    """Identyfikator wylosowany: obie stacje wylosowały ten sam `org-` identyfikator. Origin zostaje przy swojej; nasza dostaje nowe losowanie w tym samym
    prefiksie — wszędzie, gdzie ją zapisaliśmy, jednym przebiegiem; identyfikator z innym prefiksem to inny identyfikator i stoi."""

    def setUp(self):
        super().setUp()
        self.assertIn("drawn_entry", DRAWN_CONFIG)
        self.write("sync.yaml", DRAWN_CONFIG)

    def build(self):
        self.commit("base", **{"rejestr.md": DRAWN_BASE})
        self.git("branch", "upstream")
        self.git("checkout", "-q", "upstream")
        self.commit("ich", **{"rejestr.md": DRAWN_BASE + DRAWN_THEIRS, "ich.md": "Rozstrzyga org-D4821.\n"})
        self.git("checkout", "-q", "main")
        self.commit("nasze", **{"rejestr.md": DRAWN_BASE + DRAWN_OURS,
                                "notatka.md": "Nasza org-D4821 (i alpha-D4821); id: org-D4821; D4821 to nie ona.\n"})
        self.git("tag", "old")
        self.rebase_resolving("upstream", {"rejestr.md": DRAWN_BASE + DRAWN_THEIRS + DRAWN_OURS})

    def test_collisions_name_the_drawn_id(self):
        self.commit("base", **{"rejestr.md": DRAWN_BASE})
        self.git("branch", "upstream")
        self.git("checkout", "-q", "upstream")
        self.commit("ich", **{"rejestr.md": DRAWN_BASE + DRAWN_THEIRS})
        self.git("checkout", "-q", "main")
        self.commit("nasze", **{"rejestr.md": DRAWN_BASE + DRAWN_OURS})
        r = self.run_tool("collisions", "--against", "upstream")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"decyzje: kolizje org-D4821; po scaleniu nasze org-D4821→org-D[1-9]\d{3}\n")

    def test_ours_is_drawn_again_in_the_same_prefix_and_plan_and_rewrite_agree(self):
        self.build()
        plan = self.run_tool("plan", "--upstream", "upstream", "--old", "old")
        found = re.search(r"mapa naszych: org-D4821→(org-D[1-9]\d{3})\n", plan.stdout)
        self.assertTrue(found, plan.stdout + plan.stderr)
        new = found.group(1)
        self.assertNotIn(new, {"org-D4821", "org-D1111"})
        r = self.run_tool("rewrite", "--upstream", "upstream", "--old", "old", "--apply")
        self.assertIn(f"org-D4821→{new}", r.stdout, r.stderr)
        self.assertEqual(self.read("rejestr.md"), DRAWN_BASE + DRAWN_THEIRS
                         + f"| {new} | 2026-10-25 | nasza |\n| alpha-D4821 | 2026-10-25 | działu |\n")
        self.assertEqual(self.read("notatka.md"), f"Nasza {new} (i alpha-D4821); id: {new}; D4821 to nie ona.\n")
        self.assertEqual(self.read("ich.md"), "Rozstrzyga org-D4821.\n")
        v = self.run_tool("verify")
        self.assertEqual(v.returncode, 0, v.stdout)

    def test_verify_reports_a_drawn_id_twice(self):
        self.build()
        v = self.run_tool("verify")
        self.assertEqual(v.returncode, 1)
        self.assertIn("duplikatów 1 — org-D4821", v.stdout)

    def test_a_number_of_the_series_inside_a_drawn_id_is_no_reference(self):
        sys.path.insert(0, os.path.dirname(TOOL))
        import counters  # noqa: PLC0415
        path = os.path.join(self.root, "sync.yaml")
        counter = counters.load_config(path)["counters"][0]
        lines = ["org-D4821 i D4821, a także alpha-D4821."]
        self.assertEqual(counters.candidates(counter, {4821: 4822}, {}, lines), [(1, 13, 17, 4821)])
        self.assertEqual(counters.candidates(counter, {"org-D4821": "org-D5000"}, {}, lines),
                         [(1, 0, 9, "org-D4821")])


class CrlfCheckout(GitRepo):
    """Stacja Windows: core.autocrlf=true, więc checkout przy rebasie pisze pliki z CRLF,
    a `git show` drzewa sprzed rebase'u daje LF. Wiersz z dysku z `\\r` na końcu nie
    pasował do żadnego wiersza sprzed rebase'u i każdy nasz szedł do mieszanych (04.10.2026)."""
    autocrlf = "true"
    build = Decisions.build

    def test_ours_are_found_and_line_endings_kept(self):
        self.build()
        self.assertIn("\r\n", self.read("notatka.md"))  # checkout naprawdę dał CRLF
        r = self.run_tool("rewrite", "--upstream", "upstream", "--old", "old", "--apply")
        self.assertIn("mieszane 2", r.stdout, r.stderr)
        self.assertIn("nasze   notatka.md:1  D3→D4", r.stdout)
        self.assertEqual(self.read("notatka.md"),
                         "Pole stanu (D4) i playbook (D5); łańcuch w jednej linii: D4 potem D5.\r\n"
                         "<!-- AUTO:START -->\r\n| D3 w sekcji generowanej |\r\n<!-- AUTO:END -->\r\n")
        self.assertEqual(self.read("ich.md"), "Kopia transkryptów — D3.\r\n")
        v = self.run_tool("verify")
        self.assertEqual(v.returncode, 0, v.stdout)


OS_CONFIG = textwrap.dedent("""\
    exclude:
      - "sessions/*"
    counters:
      - name: decyzje
        registry: rejestr.md
        entry: '^\\|\\s*D(?P<num>\\d+)\\s*\\|'
        reference: '\\bD(?P<num>\\d+)\\b'
      - name: taski-os
        registry: work-notes
        per_file: true
        entry: '^id:\\s*OS-(?P<num>\\d+)\\s*$'
        reference: '\\bOS-(?P<num>\\d+)\\b'
        renumber: draw
    """)
OURS_TASK_PATH = "work-notes/nowe-brzmienie-strategii-4821.md"
THEIRS_TASK_PATH = "work-notes/przeniesienie-wiedzy-4821.md"
NOTE_A = ("Robi to OS-4821.\n"
          "Szczegóły: [task](work-notes/nowe-brzmienie-strategii-4821.md).\n"
          "OS-37 bez zmian.\n")
NOTE_B = "Robi to OS-4821.\n"


def os_task(num, title):
    return f"---\nid: OS-{num}\ntitle: \"{title}\"\nstatus: open\n---\n\n# {title}\n"


def import_counters():
    tool_dir = os.path.dirname(TOOL)
    if tool_dir not in sys.path:
        sys.path.insert(0, tool_dir)
    import counters  # noqa: PLC0415
    return counters


class OsTasksTwoClones(unittest.TestCase):
    """LABS-824: dwie stacje, jeden origin, dwa różne taski OS z numerem OS-4821. Origin zostaje przy swoim;
    nasz dostaje nowe losowanie, a jego plik końcówkę nowego numeru razem z linkami do starej nazwy."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        top = self.tmp.name
        seed, self.origin = os.path.join(top, "seed"), os.path.join(top, "origin.git")
        self.a, self.b = os.path.join(top, "a"), os.path.join(top, "b")
        os.makedirs(seed)
        self.git(seed, "init", "-q", "-b", "main")
        self.git(seed, "config", "core.autocrlf", "false")
        self.commit(seed, "zaczyn", {
            "sync.yaml": OS_CONFIG,
            "rejestr.md": REG_BASE,
            "work-notes/stary-task.md": os_task(37, "stary task"),
            "work-notes/_archive/zamkniety-1111.md": os_task(1111, "zamknięty task")})
        self.git(top, "clone", "-q", "--bare", seed, self.origin)
        for clone in (self.a, self.b):
            # --config działa przed checkoutem, więc core.autocrlf=true stacji nie da CRLF już w zaczynie
            self.git(top, "clone", "-q", "--config", "core.autocrlf=false",
                     "--config", f"core.hooksPath={os.devnull}", self.origin, clone)

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, cwd, *a, ok=True):
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                   GIT_COMMITTER_EMAIL="t@t", GIT_EDITOR="true")
        r = subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", f"core.hooksPath={os.devnull}", *a],
                           cwd=cwd, capture_output=True, text=True, encoding="utf-8", env=env)
        if ok and r.returncode:
            raise AssertionError(f"git {a}: {r.stdout}{r.stderr}")
        return r

    def write(self, cwd, path, text):
        full = os.path.join(cwd, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def read(self, cwd, path):
        with open(os.path.join(cwd, path), encoding="utf-8", newline="") as f:
            return f.read()

    def commit(self, cwd, msg, files):
        for p, t in files.items():
            self.write(cwd, p, t)
        self.git(cwd, "add", "--", *files)
        self.git(cwd, "commit", "-q", "-m", msg)

    def run_tool(self, cwd, *a):
        return subprocess.run([sys.executable, TOOL, *a, "--config", os.path.join(cwd, "sync.yaml")],
                              cwd=cwd, capture_output=True, text=True, encoding="utf-8")

    def station_b_pushes(self, files):
        self.commit(self.b, "stacja B", files)
        self.git(self.b, "push", "-q", "origin", "main")

    def station_a_commits(self, files):
        """Stacja A nie zna pracy B: commit, tag `old`, dopiero potem fetch."""
        self.commit(self.a, "stacja A", files)
        self.git(self.a, "tag", "old")
        self.git(self.a, "fetch", "-q", "origin")

    def build_collision(self):
        self.station_b_pushes({THEIRS_TASK_PATH: os_task(4821, "przeniesienie wiedzy"), "notatka-b.md": NOTE_B})
        self.station_a_commits({OURS_TASK_PATH: os_task(4821, "nowe brzmienie strategii"), "notatka-a.md": NOTE_A})

    def test_collisions_announced_before_merge(self):
        self.build_collision()
        r = self.run_tool(self.a, "collisions", "--against", "origin/main")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"taski-os: kolizje OS-4821; po scaleniu nasze OS-4821→OS-[1-9]\d{3}\n")
        self.assertIn("decyzje: brak kolizji", r.stdout)

    def test_rewrite_renumbers_ours_renames_file_and_keeps_theirs(self):
        self.build_collision()
        c = self.run_tool(self.a, "collisions", "--against", "origin/main")
        announced = re.search(r"nasze OS-4821→(OS-\d{4})\n", c.stdout)
        self.assertTrue(announced, c.stdout + c.stderr)
        self.git(self.a, "merge", "--no-edit", "origin/main")
        plan = self.run_tool(self.a, "plan", "--upstream", "origin/main", "--old", "old")
        found = re.search(r"mapa naszych: OS-4821→(OS-\d{4})", plan.stdout)
        self.assertTrue(found, plan.stdout + plan.stderr)
        new = found.group(1)
        self.assertEqual(new, announced.group(1))
        self.assertNotIn(new, {"OS-4821", "OS-1111", "OS-37"})
        new_path = f"work-notes/nowe-brzmienie-strategii-{new[3:]}.md"
        self.assertIn(f"    plik    {OURS_TASK_PATH} → {new_path}", plan.stdout)

        before = self.run_tool(self.a, "verify")
        self.assertEqual(before.returncode, 1, before.stdout + before.stderr)
        self.assertIn("duplikatów 1 — OS-4821", before.stdout)

        r = self.run_tool(self.a, "rewrite", "--upstream", "origin/main", "--old", "old", "--apply")
        self.assertIn("[+] przepisano", r.stdout, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.a, OURS_TASK_PATH)))
        self.assertIn(f"id: {new}\n", self.read(self.a, new_path))
        self.assertEqual(self.git(self.a, "ls-files", "--", new_path).stdout.strip(), new_path)
        nota = self.read(self.a, "notatka-a.md")
        self.assertEqual(nota, NOTE_A.replace("OS-4821", new).replace(OURS_TASK_PATH, new_path))
        self.assertIn("OS-37 bez zmian.", nota)
        self.assertEqual(self.read(self.a, THEIRS_TASK_PATH), os_task(4821, "przeniesienie wiedzy"))
        self.assertEqual(self.read(self.a, "notatka-b.md"), NOTE_B)

        after = self.run_tool(self.a, "verify")
        self.assertEqual(after.returncode, 0, after.stdout + after.stderr)

    def test_same_file_on_both_sides_is_no_collision(self):
        same = {"work-notes/x-5555.md": os_task(5555, "ten sam task")}
        self.station_b_pushes(same)
        self.station_a_commits(same)
        r = self.run_tool(self.a, "collisions", "--against", "origin/main")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("taski-os: brak kolizji", r.stdout)

    def test_archived_on_one_side_is_no_collision(self):
        # Wariant prostszy ze specyfikacji: ten sam numer pod tą samą nazwą pliku w dwóch folderach.
        task = os_task(6666, "zamknięty po jednej stronie")
        self.station_b_pushes({"work-notes/_archive/y-6666.md": task})
        self.station_a_commits({"work-notes/y-6666.md": task})
        r = self.run_tool(self.a, "collisions", "--against", "origin/main")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("taski-os: brak kolizji", r.stdout)

    def test_legacy_name_gets_id_but_keeps_file_name(self):
        theirs = os_task(136, "stary kształt originu")
        self.station_b_pushes({"work-notes/legacy-b.md": theirs})
        self.station_a_commits({"work-notes/legacy-a.md": os_task(136, "stary kształt nasz")})
        self.git(self.a, "merge", "--no-edit", "origin/main")
        plan = self.run_tool(self.a, "plan", "--upstream", "origin/main", "--old", "old")
        self.assertRegex(plan.stdout, r"mapa naszych: OS-136→OS-[1-9]\d{3}\n", plan.stderr)
        self.assertNotIn("    plik    ", plan.stdout)
        r = self.run_tool(self.a, "rewrite", "--upstream", "origin/main", "--old", "old", "--apply")
        self.assertIn("[+] przepisano", r.stdout, r.stderr)
        ours = self.read(self.a, "work-notes/legacy-a.md")
        m = re.search(r"^id: OS-(\d+)$", ours, re.M)
        self.assertTrue(m, ours)
        self.assertTrue(1000 <= int(m.group(1)) <= 9999, ours)
        self.assertEqual(self.read(self.a, "work-notes/legacy-b.md"), theirs)
        v = self.run_tool(self.a, "verify")
        self.assertEqual(v.returncode, 0, v.stdout + v.stderr)

    def test_load_config_refuses_unknown_renumber(self):
        counters = import_counters()
        path = os.path.join(self.tmp.name, "bad.yaml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(OS_CONFIG.replace("renumber: draw", "renumber: next"))
        with self.assertRaises(SystemExit) as cm:
            counters.load_config(path)
        self.assertIn("taski-os", str(cm.exception.code))


if __name__ == "__main__":
    unittest.main()
