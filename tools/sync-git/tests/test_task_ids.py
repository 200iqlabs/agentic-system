"""task_ids.py na repozytoriach próbnych: zapowiedź kolizji i pierwszy wolny numer po scaleniu.

    tools/py -m unittest discover -s tools/sync-git/tests
"""
import codecs, os, subprocess, sys, unittest

from test_counters import GitRepo

TOOL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "task_ids.py")


def task(tid):
    return (f"---\nid: {tid}\ntitle: \"zadanie {tid}\"\nowner: t\nstatus: todo\npriority: normal\n"
            "created: 2026-09-30\n---\n\nTreść zadania.\n")


class TaskRepo(GitRepo):
    def run_ids(self, *a, env=None):
        return subprocess.run([sys.executable, TOOL, *a], cwd=self.root, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", env=env)

    def diverge(self, ours=None, theirs=None, env=None):
        """Rozejście od wspólnej bazy: `theirs` idzie na gałąź `upstream`, `ours` zostaje na `main`."""
        self.git("branch", "upstream")
        self.git("checkout", "-q", "upstream")
        self.commit("ich praca", **{"ich.md": "praca drugiej stacji\n", **(theirs or {})})
        self.git("checkout", "-q", "main")
        self.commit("nasza praca", **{"nasze.md": "nasza praca\n", **(ours or {})})
        return self.run_ids("collisions", "--against", "upstream", env=env)


class Forecast(TaskRepo):
    """`collisions --against`: co zderzy się po scaleniu i od którego numeru rejestr jest wolny.

    Rejestr bazy sięga TST-7, a najwyższy numer nosi zadanie zarchiwizowane. Prefiks przychodzi
    z kontraktu rejestru i jest inny niż domyślny narzędzia — zapowiedź ma go czytać, nie zakładać."""

    def setUp(self):
        super().setUp()
        self.commit("base", **{
            "tools/tasks/schema.yaml": "id_prefix: TST\n",
            "context/tasks/pierwsze.md": task("TST-1"),
            "projekty/ALFA/tasks/trzecie.md": task("TST-3"),
            "projekty/ALFA/tasks/_archive/siodme.md": task("TST-7"),
        })

    def test_free_number_without_new_tasks_comes_from_the_whole_registry(self):
        r = self.diverge()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "0 kolizji zapowiedzianych; po scaleniu wolne numery od TST-8\n")

    def test_new_task_on_one_side_moves_the_free_number(self):
        r = self.diverge(theirs={"projekty/BETA/tasks/ich-osme.md": task("TST-8")})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "0 kolizji zapowiedzianych; po scaleniu wolne numery od TST-9\n")

    def test_new_tasks_on_both_sides_without_a_collision(self):
        r = self.diverge(ours={"projekty/ALFA/tasks/nasze-dziewiate.md": task("TST-9")},
                         theirs={"projekty/BETA/tasks/ich-osme.md": task("TST-8")})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "0 kolizji zapowiedzianych; po scaleniu wolne numery od TST-10\n")

    def test_new_task_below_the_highest_number_does_not_lower_it(self):
        r = self.diverge(ours={"projekty/ALFA/tasks/nasze-piate.md": task("TST-5")})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("wolne numery od TST-8", r.stdout)

    def test_number_changed_in_an_existing_task_on_the_other_side_counts(self):
        r = self.diverge(theirs={"context/tasks/pierwsze.md": task("TST-9")})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("wolne numery od TST-10", r.stdout)

    def test_only_task_files_count(self):
        """Te same pliki, które po scaleniu czyta `tasks()`: bez szablonu, bez plików spoza `tasks/`."""
        r = self.diverge(ours={".template/projekty/WZOR/tasks/wzor.md": task("TST-50"),
                               "notatki/opis-naglowka.md": task("TST-60"),
                               "projekty/ALFA/tasks/opis.txt": task("TST-70")})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("wolne numery od TST-8", r.stdout)

    def test_collision_is_announced_and_the_free_number_is_the_one_plan_hands_out(self):
        r = self.diverge(ours={"projekty/ALFA/tasks/nasze-osme.md": task("TST-8"),
                               "projekty/ALFA/tasks/nasze-dziewiate.md": task("TST-9")},
                         theirs={"projekty/BETA/tasks/ich-osme.md": task("TST-8")})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("TST-8 -> nasze: projekty/ALFA/tasks/nasze-osme.md  |  upstream: "
                      "projekty/BETA/tasks/ich-osme.md", r.stdout)
        self.assertIn("1 kolizji zapowiedzianych; po scaleniu wolne numery od TST-10", r.stdout)
        self.git("rebase", "-q", "upstream")
        p = self.run_ids("plan", "--upstream", "upstream")
        self.assertIn("TST-8 → TST-10   projekty/ALFA/tasks/nasze-osme.md", p.stdout, p.stderr)

    def test_plan_without_upstream_reads_origins_main_branch(self):
        """Without `--upstream` the REF is origin/<main branch> — here from DEPLOYMENT_MAIN_BRANCH,
        a name no home file holds, so the answer cannot come from anywhere else."""
        self.diverge(ours={"projekty/ALFA/tasks/nasze-osme.md": task("TST-8")},
                     theirs={"projekty/BETA/tasks/ich-osme.md": task("TST-8")})
        self.git("update-ref", "refs/remotes/origin/trunk-under-test", "upstream")
        self.git("merge", "-q", "--no-edit", "upstream")
        p = self.run_ids("plan", env=dict(os.environ, DEPLOYMENT_MAIN_BRANCH="trunk-under-test"))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("TST-8 → TST-9   projekty/ALFA/tasks/nasze-osme.md", p.stdout)
        self.assertIn("powód:   tamten stoi na origin/trunk-under-test, ten nie", p.stdout)

    def test_same_number_on_the_same_path_is_one_task_not_a_collision(self):
        """Rezerwacja numeru pushem (tools/task-reserve/) kładzie zadanie na originie i na gałęzi
        lokalnej naraz — po obu stronach ten sam numer pod tą samą ścieżką. To jedno zadanie."""
        r = self.diverge(ours={"projekty/ALFA/tasks/zarezerwowane.md": task("TST-8")},
                         theirs={"projekty/ALFA/tasks/zarezerwowane.md": task("TST-8")})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "0 kolizji zapowiedzianych; po scaleniu wolne numery od TST-9\n")

    def test_forecast_does_not_listen_to_personal_git_settings(self):
        """Te ustawienia zmieniają wynik `git grep` tak, że nie wychodzi z niego ani jeden numer."""
        settings = {"grep.lineNumber": "true", "grep.column": "true", "grep.patternType": "fixed",
                    "color.ui": "always", "color.grep": "always"}
        env = dict(os.environ, GIT_CONFIG_COUNT=str(len(settings)))
        for n, (key, value) in enumerate(settings.items()):
            env[f"GIT_CONFIG_KEY_{n}"], env[f"GIT_CONFIG_VALUE_{n}"] = key, value
        r = self.diverge(ours={"projekty/ALFA/tasks/nasze-osme.md": task("TST-8")},
                         theirs={"projekty/BETA/tasks/ich-osme.md": task("TST-8")}, env=env)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "TST-8 -> nasze: projekty/ALFA/tasks/nasze-osme.md  |  upstream: "
                                   "projekty/BETA/tasks/ich-osme.md\n"
                                   "1 kolizji zapowiedzianych; po scaleniu wolne numery od TST-9\n")

    def test_renumbering_skips_a_number_held_on_another_local_branch(self):
        """Nowy numer bierze zajęte z czytnika przydziału (`id_alloc.taken_ids`, D1): numer, który
        niesie zadanie na innej gałęzi lokalnej, jest zajęty, choć żadna strona scalenia go nie ma."""
        self.git("branch", "boczna")
        self.git("checkout", "-q", "boczna")
        self.commit("praca boczna", **{"projekty/GAMMA/tasks/trzydzieste.md": task("TST-30")})
        self.git("checkout", "-q", "main")
        r = self.diverge(ours={"projekty/ALFA/tasks/nasze-osme.md": task("TST-8")},
                         theirs={"projekty/BETA/tasks/ich-osme.md": task("TST-8")})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("po scaleniu wolne numery od TST-31", r.stdout)
        self.git("rebase", "-q", "upstream")
        p = self.run_ids("plan", "--upstream", "upstream")
        self.assertIn("TST-8 → TST-31   projekty/ALFA/tasks/nasze-osme.md", p.stdout, p.stderr)

    def test_a_contract_with_id_allocation_in_a_bad_shape_is_refused(self):
        self.commit("kontrakt", **{"tools/tasks/schema.yaml": "id_prefix: TST\nid_allocation:\n  branch: true\n"})
        r = self.diverge(ours={"projekty/ALFA/tasks/nasze-osme.md": task("TST-8")},
                         theirs={"projekty/BETA/tasks/ich-osme.md": task("TST-8")})
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("`branch`", r.stderr)

    def test_unreadable_ref_is_refused_instead_of_answered_with_zero(self):
        r = self.run_ids("collisions", "--against", "nie-ma-takiej-galezi")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertNotIn("kolizji zapowiedzianych", r.stdout)
        self.assertIn("nie-ma-takiej-galezi", r.stderr)


ENTITY_RANDOM_SCHEMA = ("id_prefix: TST\nid_scheme: entity-random\ncompany: firma\n"
                        "departments:\n  roots: [dzialy]\n")


class EntityRandom(TaskRepo):
    """`<prefiks encji>-NNNN` (D943): kolizja dostaje nowe losowanie w tym samym prefiksie, stary
    kształt `TST-n` zostaje ważny, a w prozie liczą się tylko prefiksy, które repozytorium deklaruje."""

    def setUp(self):
        super().setUp()
        self.commit("base", **{
            "tools/tasks/schema.yaml": ENTITY_RANDOM_SCHEMA,
            "firma/company.yaml": "prefix: org\n",
            "dzialy/SPRZEDAZ/box.yaml": "name: SPRZEDAZ\nprefix: acme\n",
            "firma/tasks/stare.md": task("TST-4"),
            "firma/tasks/pierwsze.md": task("org-1307"),
        })

    def test_a_collision_is_announced_and_the_plan_draws_again_in_the_same_prefix(self):
        r = self.diverge(ours={"firma/tasks/nasze.md": task("org-4821")},
                         theirs={"dzialy/SPRZEDAZ/tasks/ich.md": task("org-4821")})
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("org-4821 -> nasze: firma/tasks/nasze.md  |  upstream: dzialy/SPRZEDAZ/tasks/ich.md",
                      r.stdout)
        self.assertIn("1 kolizji zapowiedzianych; nowe numery losuje się w prefiksie encji", r.stdout)
        self.git("rebase", "-q", "upstream")
        p = self.run_ids("plan", "--upstream", "upstream")
        line = next(ln for ln in p.stdout.splitlines() if ln.startswith("org-4821 → "))
        new = line.split()[2]
        self.assertRegex(new, r"^org-\d{4}$")
        self.assertNotIn(new, ("org-4821", "org-1307"))
        self.assertTrue(line.endswith("firma/tasks/nasze.md"), line)
        a = self.run_ids("rewrite", "--upstream", "upstream", "--apply")
        self.assertEqual(a.returncode, 0, a.stdout + a.stderr)
        with open(os.path.join(self.root, "firma/tasks/nasze.md"), encoding="utf-8") as f:
            self.assertIn(f"id: {new}\n", f.read())
        self.assertEqual(self.run_ids("collisions").stdout.strip(), "0 kolizji")

    def test_verify_reads_both_shapes_and_only_declared_prefixes_in_prose(self):
        self.commit("proza", **{"firma/status.md": "# Firma\n\n- TST-4 i org-1307 w toku\n"
                                                   "- data iso-8601 i nr-2026 to nie zadania\n"
                                                   "- acme-9999 wisi\n"})
        r = self.run_ids("verify")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("WISZĄCE (treść żywa)  acme-9999", r.stdout)
        self.assertNotIn("iso-8601", r.stdout)
        self.assertNotIn("nr-2026", r.stdout)
        self.assertIn("zadań: 2, duplikatów: 0, wiszących w treści żywej: 1", r.stdout)


class ReservationMoved(TaskRepo):
    """Rezerwacja numeru kładzie plik zadania na originie i ten sam plik na gałęzi lokalnej, a jedna
    strona zamyka i archiwizuje zadanie przed synchronizacją. Po obu stronach ten sam numer pod
    różnymi ścieżkami — jedno zadanie, nie kolizja (zadanie o roli naprawczej, LABS-748, 11.10.2026)."""

    RESERVED = "projekty/ALFA/tasks/osme.md"
    ARCHIVED = "projekty/ALFA/tasks/_archive/osme.md"

    def setUp(self):
        super().setUp()
        self.commit("base", **{"tools/tasks/schema.yaml": "id_prefix: TST\n",
                               "projekty/ALFA/tasks/siodme.md": task("TST-7")})
        self.git("branch", "upstream")

    def reserve(self, archive_on):
        """Rezerwacja po obu stronach, potem archiwizacja na gałęzi `archive_on`."""
        self.git("checkout", "-q", "upstream")
        self.commit("ich praca", **{"ich.md": "praca drugiej stacji\n"})
        self.commit("rezerwacja TST-8", **{self.RESERVED: task("TST-8")})
        self.git("checkout", "-q", "main")
        self.commit("nasza praca", **{"nasze.md": "nasza praca\n"})
        self.commit("kopia rezerwacji TST-8", **{self.RESERVED: task("TST-8")})
        self.git("checkout", "-q", archive_on)
        os.makedirs(os.path.dirname(os.path.join(self.root, self.ARCHIVED)), exist_ok=True)
        self.git("mv", self.RESERVED, self.ARCHIVED)
        self.commit("TST-8 zamknięte", **{self.ARCHIVED: task("TST-8").replace("status: todo", "status: done")})
        self.git("checkout", "-q", "main")

    def assert_one_task(self, r):
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, f"TST-8 -> jedno zadanie, nie kolizja: kopia rezerwacji {self.RESERVED}, "
                                   f"przeniesiona po jednej stronie do {self.ARCHIVED}\n"
                                   "0 kolizji zapowiedzianych; po scaleniu wolne numery od TST-9\n")

    def test_archived_on_our_side_is_one_task_and_plan_drops_the_copy(self):
        self.reserve("main")
        self.assert_one_task(self.run_ids("collisions", "--against", "upstream"))
        self.git("merge", "-q", "--no-edit", "upstream")
        p = self.run_ids("plan", "--upstream", "upstream")
        self.assertIn(f"TST-8 — jedno zadanie, nie kolizja: kopia rezerwacji {self.RESERVED}, przeniesiona do "
                      f"{self.ARCHIVED}; numer zostaje", p.stdout, p.stderr)
        self.assertNotIn("→ TST-9", p.stdout)
        a = self.run_ids("rewrite", "--upstream", "upstream", "--apply")
        self.assertIn("usunięte kopie rezerwacji: 1", a.stdout, a.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.root, self.RESERVED)))
        self.assertEqual(self.run_ids("collisions").returncode, 0)

    def test_archived_on_origin_is_one_task_and_plan_drops_the_copy(self):
        self.reserve("upstream")
        self.assert_one_task(self.run_ids("collisions", "--against", "upstream"))
        self.git("merge", "-q", "--no-edit", "upstream")
        a = self.run_ids("rewrite", "--upstream", "upstream", "--apply")
        self.assertIn("usunięte kopie rezerwacji: 1", a.stdout, a.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.root, self.RESERVED)))
        self.assertTrue(os.path.exists(os.path.join(self.root, self.ARCHIVED)))

    def test_copy_changed_on_the_side_that_kept_it_is_left_to_the_agent(self):
        self.reserve("upstream")
        self.commit("TST-8 zaczęte", **{self.RESERVED: task("TST-8").replace("status: todo", "status: open")})
        self.assert_one_task(self.run_ids("collisions", "--against", "upstream"))
        self.git("merge", "-q", "--no-edit", "upstream")
        a = self.run_ids("rewrite", "--upstream", "upstream", "--apply")
        self.assertIn("kopię zmieniono od rezerwacji", a.stdout, a.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.root, self.RESERVED)))


class PathWithDiacritics(TaskRepo):
    """Ścieżka ze spacją i polskim znakiem (`Baza kontaktów/`) — LABS-443.

    Git oddaje nazwy plików w UTF-8, a `text=True` bez jawnego kodowania dekodował je stroną
    kodową systemu (na polskim Windowsie cp1250): `Baza kontaktów` wracało jako
    `Baza kontaktĂłw`, `verify` wywracał się na pierwszym takim pliku, a zapowiedź kolizji
    nie widziała zadań pod taką ścieżką. Stacja z trybem UTF-8 Pythona błędu nie pokaże,
    więc narzędzie startuje tu bez niego — z kodowaniem lokalnym innym niż UTF-8 i z wyjściem
    w UTF-8, żeby test mógł je przeczytać."""

    DIR = "projekty/Baza kontaktów"

    def setUp(self):
        super().setUp()
        self.env = dict(os.environ, PYTHONUTF8="0", PYTHONIOENCODING="utf-8")
        if os.name != "nt":
            self.env.update(LC_ALL="C", PYTHONCOERCECLOCALE="0")
        probe = subprocess.run([sys.executable, "-c", "import locale, sys; print("
                                "locale.getpreferredencoding(False), sys.getfilesystemencoding())"],
                               capture_output=True, text=True, encoding="utf-8", env=self.env)
        local, fs = (codecs.lookup(e).name for e in probe.stdout.split())
        if local == "utf-8" or fs != "utf-8":
            self.skipTest(f"tu nie da się wymusić kodowania lokalnego innego niż UTF-8 przy systemie "
                          f"plików w UTF-8 (lokalne: {local}, system plików: {fs})")
        self.commit("base", **{
            "tools/tasks/schema.yaml": "id_prefix: TST\n",
            "context/tasks/pierwsze.md": task("TST-1"),
            f"{self.DIR}/tasks/drugie.md": task("TST-2"),
            "notatki.md": "Kontakty zbiera TST-2.\n",
        })

    def test_verify_reads_a_task_under_the_path_and_resolves_references_to_it(self):
        r = self.run_ids("verify", env=self.env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "\nzadań: 2, duplikatów: 0, wiszących w treści żywej: 0 (w archiwum: 0)\n")

    def test_verify_names_a_hanging_reference_in_a_file_under_the_path(self):
        self.commit("notatka", **{f"{self.DIR}/data/notatka ze spotkania.md": "Do sprawdzenia w TST-9.\n"})
        r = self.run_ids("verify", env=self.env)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"WISZĄCE (treść żywa)  TST-9: ['{self.DIR}/data/notatka ze spotkania.md']", r.stdout,
                      r.stderr)

    def test_forecast_sees_a_task_added_under_the_path(self):
        r = self.diverge(ours={f"{self.DIR}/tasks/nasze-osme.md": task("TST-8")},
                         theirs={"projekty/BETA/tasks/ich-osme.md": task("TST-8")}, env=self.env)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(r.stdout, f"TST-8 -> nasze: {self.DIR}/tasks/nasze-osme.md  |  upstream: "
                                   "projekty/BETA/tasks/ich-osme.md\n"
                                   "1 kolizji zapowiedzianych; po scaleniu wolne numery od TST-9\n")




class Duplicates(TaskRepo):
    """`duplicates --at REF --known REF…`: the guard before a synchronisation moves the branch or pushes — a task id
    the result holds under more than one path, which no known side already holds under all of those paths."""

    def setUp(self):
        super().setUp()
        self.commit("base", **{"tools/tasks/schema.yaml": "id_prefix: TST\n",
                               "projekty/ALFA/tasks/a.md": task("TST-1")})

    def rev(self, ref="HEAD"):
        return self.git("rev-parse", ref).stdout.strip()

    def test_an_id_under_two_paths_neither_side_held_is_named(self):
        base = self.rev()
        self.commit("kopia", **{"projekty/BETA/tasks/a.md": task("TST-1")})
        r = self.run_ids("duplicates", "--at", "HEAD", "--known", base)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("DUPLIKAT TST-1: projekty/ALFA/tasks/a.md, projekty/BETA/tasks/a.md", r.stdout)

    def test_an_id_a_known_side_already_holds_under_those_paths_passes(self):
        self.commit("kopia", **{"projekty/BETA/tasks/a.md": task("TST-1")})
        held = self.rev()
        self.commit("dalej", **{"notatka.md": "nic\n"})
        r = self.run_ids("duplicates", "--at", "HEAD", "--known", held)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_third_path_beyond_a_known_duplicate_is_named(self):
        self.commit("kopia", **{"projekty/BETA/tasks/a.md": task("TST-1")})
        held = self.rev()
        self.commit("trzecia", **{"projekty/GAMMA/tasks/a.md": task("TST-1")})
        r = self.run_ids("duplicates", "--at", "HEAD", "--known", held)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_no_duplicate_at_all_reads_no_known_side(self):
        r = self.run_ids("duplicates", "--at", "HEAD", "--known", "no-such-ref")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_failure_inside_the_check_exits_2_not_the_code_of_a_duplicate(self):
        """A tree path git gives as bytes that are no UTF-8 raised inside the check, and an uncaught exception exits 1 —
        the code of a duplicate found (the independent review of 12.11)."""
        env = dict(os.environ, GIT_INDEX_FILE=os.path.join(self.root, ".git", "bad-index"))
        blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.root, input=b"x\n",
                              capture_output=True, check=True).stdout.decode().strip()
        subprocess.run(["git", "read-tree", "HEAD"], cwd=self.root, env=env, check=True)
        subprocess.run(["git", "update-index", "--index-info"], cwd=self.root, env=env, check=True,
                       input=f"100644 {blob}\t".encode() + b"notatki/\xff\xfe.md\n")
        tree = subprocess.run(["git", "write-tree"], cwd=self.root, env=env, check=True,
                              capture_output=True).stdout.decode().strip()
        bad = self.git("commit-tree", tree, "-p", "HEAD", "-m", "zła ścieżka").stdout.strip()
        r = self.run_ids("duplicates", "--at", bad)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        r = self.run_ids("duplicates")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_an_unreadable_ref_is_refused(self):
        r = self.run_ids("duplicates", "--at", "no-such-ref")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)


class EmptyRegistry(TaskRepo):
    def test_registry_without_tasks_is_free_from_one(self):
        self.commit("base", **{"tools/tasks/schema.yaml": "id_prefix: TST\n", "README.md": "repo\n"})
        r = self.diverge()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout, "0 kolizji zapowiedzianych; po scaleniu wolne numery od TST-1\n")


if __name__ == "__main__":
    unittest.main()
