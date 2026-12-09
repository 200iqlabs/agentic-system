"""Tests for check #1 (`catalog`) on a catalog whose generated sections fold subdirectories
into one row — what the catalog generator (tools/catalog/) does once a catalog is over `warn_at`
of its size limit (check #35). Run with
`tools/py -m unittest tools/context-lint/test_catalog_fold_lint.py`.

What is checked: a file in a folded subdirectory is listed by its folder's row — and only while
that row is in the catalog — a self-indexing folder inside one likewise, the answer which
subdirectories fold comes from the generator itself, and a catalog that folds nothing is checked
exactly as before. The other side — that folding takes no file out of the description check or
out of #34, both of which read the generator's unfolded scope — is tested in tools/catalog.
"""

import contextlib
import io
import os
import sys
import tempfile
import unittest

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "tools", "catalog"))
import lint  # noqa: E402
import catalog  # noqa: E402

ENTITY = "context/projects/ALFA"
LINT_CONFIG = {
    "catalog_exclude_dirs": ["output", "archive", "tasks", "deliverables"],
    "self_index_marker": "_index.md",
    "structural_files": ["status.md", "catalog.md", "project.md", "README.md"],
    "catalog_check_extensions": [".md"],
    "file_size": "tools/context-lint/file_size.yaml",
}
CATALOG = "# ALFA\n\n<!-- AUTO-CATALOG:START data -->\n<!-- AUTO-CATALOG:END -->\n"
LONG = "Opis pliku, który ma kilkadziesiąt znaków, żeby folder ważył w katalogu"


class FoldedCatalog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)
        saved = lint.REPO_ROOT, set(lint.NESTED_ENTITY_ROOTS)
        lint.REPO_ROOT = self.root
        lint.NESTED_ENTITY_ROOTS.clear()
        self.addCleanup(self.restore, saved)
        with open(os.path.join(REPO, "tools", "tasks", "schema.yaml"), encoding="utf-8") as fh:
            schema = yaml.safe_load(fh)
        schema["entity_roots"] = ["context/projects"]
        schema.pop("departments", None)
        schema.pop("company", None)
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        self.write("tools/context-lint/config.yaml", yaml.safe_dump(LINT_CONFIG))
        self.limit(100)
        self.write("tools/catalog/config.yaml", yaml.safe_dump({
            "lint_config": "tools/context-lint/config.yaml", "task_schema": "tools/tasks/schema.yaml",
            "listed_dirs": ["data", "deliverables"], "size_kind": "catalog"}))
        self.write(f"{ENTITY}/status.md", "# Status\n")
        self.write(f"{ENTITY}/catalog.md", CATALOG)
        self.doc("data/korzen.md", "Plik w samym katalogu sekcji.")
        for n in range(4):
            self.doc(f"data/duzy/plik-{n}.md", f"{LONG} {n}.")
        self.doc("data/duzy/kierunek/_index.md", "Kierunek wewnątrz dużego folderu.")
        self.doc("data/duzy/kierunek/p.md", "Plik kierunku.")

    @staticmethod
    def restore(saved):
        lint.REPO_ROOT = saved[0]
        lint.NESTED_ENTITY_ROOTS.clear()
        lint.NESTED_ENTITY_ROOTS.update(saved[1])

    def write(self, rel, text):
        path = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    def doc(self, rel, description):
        self.write(f"{ENTITY}/{rel}", f"---\ndescription: {description}\n---\n\nTreść.\n")

    def limit(self, max_bytes):
        self.write("tools/context-lint/file_size.yaml", yaml.safe_dump({
            "warn_at": 0.9, "clean_to": 0.7,
            "kinds": [{"id": "catalog", "files": ["**/catalog.md"], "max": max_bytes,
                       "reason": "r", "cleanup": "c"}]}))

    def generate(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(catalog.main(["--root", self.root, "generate", "--entity", ENTITY]), 0)

    def catalog_text(self):
        with open(os.path.join(self.root, ENTITY, "catalog.md"), encoding="utf-8") as fh:
            return fh.read()

    def findings(self):
        found = []
        lint.check_catalog(os.path.join(self.root, ENTITY), LINT_CONFIG, found)
        return found

    def test_files_of_a_folded_subdirectory_are_listed_by_its_row(self):
        self.generate()
        text = self.catalog_text()
        self.assertIn("- [`duzy/`](data/duzy/)", text)
        self.assertNotIn("plik-0.md", text)
        self.assertNotIn("kierunek", text)       # the self-indexing folder inside goes with it
        self.assertEqual(self.findings(), [])

    def test_without_the_folder_row_every_file_under_it_is_reported_with_the_way_out(self):
        self.generate()
        self.write(f"{ENTITY}/catalog.md", self.catalog_text().replace("- [`duzy/`](data/duzy/)\n", ""))
        found = self.findings()
        self.assertEqual(sorted(f.path for f in found),
                         [f"{ENTITY}/data/duzy/kierunek"] + [f"{ENTITY}/data/duzy/plik-{n}.md" for n in range(4)])
        self.assertTrue(all(f.level == "ERROR" and f.check == "catalog" for f in found))
        self.assertIn("`data/duzy/` as one row", found[-1].message)
        self.assertIn(f"catalog.py generate --entity {ENTITY}", found[-1].message)

    def test_a_catalog_that_folds_nothing_is_checked_as_before(self):
        self.limit(10 ** 6)
        self.generate()
        text = self.catalog_text()
        self.assertIn("plik-0.md", text)
        self.assertEqual(self.findings(), [])
        self.write(f"{ENTITY}/catalog.md", text.replace("plik-0.md", "inny.md"))
        found = [f for f in self.findings() if "no entry" in f.message]
        self.assertEqual([(f.path, f.message) for f in found],
                         [(f"{ENTITY}/data/duzy/plik-0.md", "file with no entry in catalog.md")])

    def test_the_answer_is_the_generators_so_a_stale_catalog_is_reported(self):
        """A catalog written before the files outgrew the limit lists them one by one: nothing is
        excused. Once its text stops naming a file, the finding says the generator folds its
        folder now and how to bring the catalog in step."""
        self.limit(10 ** 6)
        self.generate()
        self.limit(100)
        self.assertEqual(self.findings(), [])       # every file still named, the old way
        self.doc("data/duzy/nowy.md", "Nowy plik, którego katalog jeszcze nie zna.")
        found = self.findings()
        self.assertEqual([f.path for f in found], [f"{ENTITY}/data/duzy/nowy.md"])
        self.assertIn("as one row", found[0].message)

    def test_a_generator_that_cannot_answer_excuses_nothing(self):
        self.generate()
        self.write("tools/catalog/config.yaml", "listed_dirs: nie-lista\n")
        found = self.findings()
        self.assertEqual(len(found), 5)
        self.assertIn("could not say which folders", found[0].message)


if __name__ == "__main__":
    unittest.main()
