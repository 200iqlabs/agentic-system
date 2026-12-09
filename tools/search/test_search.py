"""Tests for tools/search/search.py on a throwaway git repository.

    tools/py -m unittest tools/search/test_search.py
"""
import json, os, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import search  # noqa: E402


def write(root, path, text):
    full = os.path.join(root, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as f:
        f.write(text)


class SearchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        subprocess.run(["git", "init", "-q", self.root], check=True)
        write(self.root, "company/RULES.md", "# Rules\n\n## Commit Convention\n\nTabela kanonicznych zakresów commitów.\nREPO-7 lives here.\n")
        write(self.root, "context/notes.md", "# Notes\n\nSee [rules](../company/RULES.md) and REPO-7.\n")
        write(self.root, "tools/x.py", "def load_schema():\n    return open('company/RULES.md')\n")
        write(self.root, "context/P/archive/old.md", "REPO-7 in set-aside material\n")
        write(self.root, "context/P/status_archive.md", "REPO-7 in an aged-out board\n")
        subprocess.run(["git", "-C", self.root, "add", "-A"], check=True)
        self.db = os.path.join(self.root, "tools", "search", ".state", "index.sqlite")
        self.con = search.connect(self.db)
        search.refresh(self.con, self.root)

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def test_find_ranks_the_file_with_the_words_and_folds_diacritics(self):
        hits = search.find(self.con, self.root, "tabela kanonicznych zakresow commitow", 3)
        self.assertEqual(hits[0]["path"], "company/RULES.md")
        # the first line of the best section holding any of the words: its heading "Commit Convention"
        self.assertEqual(hits[0]["line"], 3)

    def test_occurrences_are_exact_and_skip_set_aside_material(self):
        got = {h["path"] for h in search.occurrences(self.con, self.root, "REPO-7")}
        self.assertEqual(got, {"company/RULES.md", "context/notes.md"})

    def test_words_with_l_stroke_meet_the_index(self):
        # `unicode61` keeps `ł` (no accent to remove); a query that folds it to `l` never met the index:
        # "około 5 minut" gave 0 occurrences and "materiał" only the files that also held "material".
        write(self.root, "context/client.md", "# Klient\n\nSięgnięcie po przygotowany materiał trwa około 5 minut.\n")
        write(self.root, "context/en.md", "# Notes\n\nThe material is ready.\n")
        subprocess.run(["git", "-C", self.root, "add", "-A"], check=True)
        search.refresh(self.con, self.root)
        for literal in ("około 5 minut", "przygotowany materiał", "materiał"):
            got = {h["path"] for h in search.occurrences(self.con, self.root, literal)}
            self.assertEqual(got, {"context/client.md"}, literal)
        hits = search.find(self.con, self.root, "około", 3)
        self.assertEqual([(h["path"], h["line"]) for h in hits], [("context/client.md", 3)])
        self.assertEqual(search.find(self.con, self.root, "przygotowany materiał", 3)[0]["path"], "context/client.md")

    def test_phrase_candidates_are_checked_against_the_text(self):
        # "REPO 7" tokenises like "REPO-7"; the exact check must drop it.
        write(self.root, "context/near.md", "REPO 7 is not the id\n")
        subprocess.run(["git", "-C", self.root, "add", "-A"], check=True)
        search.refresh(self.con, self.root)
        self.assertNotIn("context/near.md", {h["path"] for h in search.occurrences(self.con, self.root, "REPO-7")})

    def test_refresh_reads_only_what_changed_and_drops_removed_files(self):
        again = search.refresh(self.con, self.root)
        self.assertEqual((again["changed"], again["removed"]), (0, 0))
        write(self.root, "context/notes.md", "# Notes\n\nnow about gravel\n")
        os.remove(os.path.join(self.root, "tools/x.py"))
        ref = search.refresh(self.con, self.root)
        self.assertEqual((ref["changed"], ref["removed"]), (1, 1))
        self.assertEqual(search.find(self.con, self.root, "gravel", 3)[0]["path"], "context/notes.md")
        self.assertEqual(search.occurrences(self.con, self.root, "load_schema"), [])

    def test_untracked_files_are_indexed_ignored_ones_are_not(self):
        write(self.root, ".gitignore", "secret/\n")
        write(self.root, "context/new.md", "fresh untracked word zanzibar\n")
        write(self.root, "secret/hidden.md", "zanzibar in an ignored file\n")
        search.refresh(self.con, self.root)
        self.assertEqual({h["path"] for h in search.occurrences(self.con, self.root, "zanzibar")}, {"context/new.md"})

    def test_folder_listing_gives_what_a_stat_gives(self):
        # The index compares (mtime_ns, size) with what it stored from earlier refreshes: the listing must not differ.
        paths = ["company/RULES.md", "context/notes.md", "tools/x.py", "context/missing.md", "nowhere/x.md"]
        got = search.stat_all(self.root, paths)
        self.assertEqual(set(got), {"company/RULES.md", "context/notes.md", "tools/x.py"})
        for p, st in got.items():
            real = os.stat(os.path.join(self.root, p))
            self.assertEqual((st.st_mtime_ns, st.st_size), (real.st_mtime_ns, real.st_size), p)

    def test_a_name_in_other_letter_case_still_gets_a_stat(self):
        if not os.path.exists(os.path.join(self.root, "COMPANY", "rules.md")):
            self.skipTest("this file system tells letter case apart")
        # git may name a file in a letter case the disk does not use; a stat finds it, so the listing must too.
        self.assertEqual(set(search.stat_all(self.root, ["COMPANY/rules.md"])), {"COMPANY/rules.md"})

    def test_two_refreshes_at_once_add_a_new_file_once(self):
        # Two queries started together: the second has looked at the files before the first one wrote.
        write(self.root, "context/new.md", "# New\n\nfresh word zanzibar\n")
        other = search.connect(self.db)
        real, calls = search.stat_all, []

        def first_refresh_runs_meanwhile(root, paths):
            calls.append(1)
            if len(calls) == 2:          # the second call of this refresh: the untracked files
                search.stat_all = real
                search.refresh(self.con, self.root)
            return real(root, paths)

        search.stat_all = first_refresh_runs_meanwhile
        try:
            ref = search.refresh(other, self.root)
        finally:
            search.stat_all = real
            other.close()
        self.assertEqual(ref["changed"], 0)
        rows = self.con.execute("SELECT count(*) FROM meta WHERE path = 'context/new.md'").fetchone()[0]
        self.assertEqual(rows, 1)
        self.assertEqual(len(search.find(self.con, self.root, "zanzibar", 5)), 1)

    def test_deps_joins_graph_edges_and_name_mentions(self):
        write(self.root, ".graph/graph.json", json.dumps(
            {"built": "2026-09-29T12:00:00", "out": {"context/notes.md": [{"line": 3, "to": "company/RULES.md", "type": "link"}]}}))
        res = search.deps(self.con, self.root, "company/RULES.md")
        self.assertEqual([h["path"] for h in res["linked"]], ["context/notes.md"])
        self.assertEqual([h["path"] for h in res["named"]], ["tools/x.py"])

    def test_cli_answers_in_json(self):
        out = subprocess.run([sys.executable, search.__file__, "occ", "REPO-7", "--json", "--root", self.root, "--db", self.db],
                             capture_output=True, text=True, encoding="utf-8", check=True).stdout
        self.assertEqual(len(json.loads(out)["results"]), 2)


if __name__ == "__main__":
    unittest.main()
