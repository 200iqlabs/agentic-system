"""Tests for tools/catalog — the generator, the description check, the migration, and the
hook modes, on throwaway trees laid out like this repository.

Run: tools/py -m unittest discover -s tools/catalog -p 'test_*.py' -v
"""

from __future__ import annotations

import builtins
import contextlib
import dataclasses
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))

import catalog  # noqa: E402
import catalog_core as C  # noqa: E402
import catalog_header as H  # noqa: E402
import catalog_migrate as M  # noqa: E402

ALFA = "context/projects/ALFA"
BETA = "context/projects/BETA"
DEPT = "departments/DZIAL"

LINT_CONFIG = {
    "thresholds": {"catalog_row_max_chars": 1000},
    "catalog_exclude_dirs": ["output", "archive", "tasks", "research", "deliverables", "communication"],
    "self_index_marker": "_index.md",
    "structural_files": ["status.md", "catalog.md", "project.md", "README.md", "AGENTS.md", "CLAUDE.md"],
}


def git_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"})
    return env


class Fixture:
    """A repository-shaped tree in a temporary directory."""

    def __init__(self, test: unittest.TestCase, listed=("data", "deliverables"), exclude=None,
                 generated=None):
        self.tmp = tempfile.TemporaryDirectory()
        test.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        schema = yaml.safe_load((REPO / "tools" / "tasks" / "schema.yaml").read_text(encoding="utf-8"))
        schema["entity_roots"] = ["context/projects"]
        schema["departments"] = {"roots": ["departments"], "marker": "box.yaml"}
        schema.pop("company", None)
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        self.write("tools/context-lint/config.yaml", yaml.safe_dump(LINT_CONFIG))
        config = {"lint_config": "tools/context-lint/config.yaml", "task_schema": "tools/tasks/schema.yaml",
                  "listed_dirs": list(listed),
                  "description_exclude": exclude if exclude is not None else {}}
        if generated is not None:
            config["generated_indexes"] = generated
        self.write("tools/catalog/config.yaml", yaml.safe_dump(config, allow_unicode=True))
        for entity in (ALFA, BETA):
            self.write(f"{entity}/status.md", "# Status\n")
            self.write(f"{entity}/project.md", "# Project\n")

    def write(self, rel: str, text, mode=None) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_bytes(text.encode("utf-8"))
        return path

    def read(self, rel: str) -> bytes:
        return (self.root / rel).read_bytes()

    def doc(self, rel: str, description=None, extra: str = "", body: str = "Treść.\n") -> Path:
        head = ""
        if description is not None or extra:
            lines = ["---"]
            if description is not None:
                lines.append(f"description: {description}")
            if extra:
                lines.append(extra.rstrip("\n"))
            lines.append("---")
            head = "\n".join(lines) + "\n\n"
        return self.write(rel, head + body)

    def run(self, *argv) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = catalog.main(["--root", str(self.root), *argv])
        return rc, out.getvalue(), err.getvalue()

    def rules(self) -> C.Rules:
        return C.load_rules(self.root)

    # --- git -------------------------------------------------------------------------------
    def git(self, *args: str) -> str:
        proc = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
                               "-c", "init.defaultBranch=main", *args],
                              cwd=self.root, capture_output=True, text=True, encoding="utf-8", env=git_env())
        if proc.returncode != 0:
            raise AssertionError(f"git {args}: {proc.stderr}")
        return proc.stdout

    def init_git(self) -> None:
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", "start")

    def run_process(self, *argv) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(HERE / "catalog.py"), "--root", str(self.root), *argv],
                              cwd=self.root, capture_output=True, text=True, encoding="utf-8",
                              env=git_env())


MARKED = textwrap.dedent("""\
    # ALFA — katalog

    Proza wprowadzająca, która ma przetrwać.

    ## data/

    Grupowanie autora.

    <!-- AUTO-CATALOG:START data -->
    stara treść, do nadpisania
    <!-- AUTO-CATALOG:END -->

    ## deliverables/

    <!-- AUTO-CATALOG:START deliverables -->
    <!-- AUTO-CATALOG:END -->

    ## Konwencje

    Koniec pliku.
    """)


def region(text: str, directory: str) -> list[str]:
    lines = text.splitlines()
    start = lines.index(f"<!-- AUTO-CATALOG:START {directory} -->")
    end = lines.index("<!-- AUTO-CATALOG:END -->", start)
    return lines[start + 1:end]


def outside(text: str) -> list[str]:
    """The lines outside every generated region (marker lines included)."""
    out, inside = [], False
    for line in text.splitlines(keepends=True):
        if "AUTO-CATALOG:START" in line:
            out.append(line)
            inside = True
            continue
        if "AUTO-CATALOG:END" in line:
            inside = False
        if not inside:
            out.append(line)
    return out


# =========================================================================================
# headers
# =========================================================================================

class HeaderTests(unittest.TestCase):
    def test_reads_only_the_header(self):
        """The reader stops at the closing delimiter: bytes after it — here ones no decoder
        would accept, and a megabyte of them — are never handed to the parser."""
        fx = Fixture(self)
        header = b"---\ndescription: Opis pliku.\nupdated: 2026-10-01\n---\n"
        path = fx.write("x.md", header + b"\xff\xfe\x00 nie UTF-8 " * 100000)
        consumed = []
        real_open = builtins.open

        class Counting:
            def __init__(self, fh):
                self.fh = fh

            def readline(self, *a):
                line = self.fh.readline(*a)
                consumed.append(len(line))
                return line

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.fh.close()

        with mock.patch.object(H, "open", lambda p, m="r", *a, **k: Counting(real_open(p, m, *a, **k)),
                               create=True):
            result = H.read_header(path)
        self.assertEqual(result.description, "Opis pliku.")
        self.assertEqual(sum(consumed), len(header))

    def test_body_without_header_reads_one_line(self):
        fx = Fixture(self)
        path = fx.write("x.md", "# Tytuł\n" + "\xff" * 10)
        self.assertFalse(H.read_header(path).present)

    def test_empty_and_blank_description_is_missing(self):
        for raw in ("description:\n", "description: \"\"\n", "description: '   '\n", "description: ~\n"):
            header = H.header_of_bytes(("---\n" + raw + "---\n").encode())
            self.assertIsNone(header.description, raw)
            self.assertIn("puste", header.description_problem())

    def test_unparseable_header(self):
        header = H.header_of_bytes(b"---\nsource: Gmail \"ODP: x\": y\n---\n")
        self.assertTrue(header.present)
        self.assertIsNotNone(header.error)

    def test_unclosed_header(self):
        header = H.header_of_bytes(b"---\ndescription: x\n\n# body\n")
        self.assertIn("zamykającego", header.error)


class AddDescriptionTests(unittest.TestCase):
    def test_inserts_one_line_and_keeps_the_rest_byte_for_byte(self):
        raw = ("---\nzrodla:\n  - przyjecie:abc123\nverified:\n  - by: human:alice\n"
               "    at: 2026-03-04T11:20:00+01:00\nupdated: 2026-10-01\nreview: co miesiąc\n---\n\n# T\n\nTreść.\n").encode()
        new, outcome = H.add_description(raw, "Opis pliku.")
        self.assertEqual(outcome, "inserted")
        self.assertEqual(new, b"---\ndescription: Opis pliku.\n" + raw[4:])
        data = yaml.safe_load(new.split(b"---")[1])
        self.assertEqual(data["verified"][0]["by"], "human:alice")
        self.assertEqual(data["zrodla"], ["przyjecie:abc123"])

    def test_crlf_file_keeps_crlf(self):
        raw = b"---\r\nupdated: 2026-10-01\r\n---\r\n\r\nTre\xc5\x9b\xc4\x87\r\n"
        new, _ = H.add_description(raw, "Opis.")
        self.assertEqual(new, b"---\r\ndescription: Opis.\r\nupdated: 2026-10-01\r\n---\r\n\r\nTre\xc5\x9b\xc4\x87\r\n")

    def test_file_without_header_gets_one(self):
        new, outcome = H.add_description(b"# T\n\nTre\xc5\x9b\xc4\x87.\n", "Opis.")
        self.assertEqual(outcome, "created")
        self.assertEqual(new, "---\ndescription: Opis.\n---\n\n# T\n\nTreść.\n".encode())

    def test_existing_description_is_kept(self):
        raw = b"---\ndescription: Stary opis.\n---\nx\n"
        self.assertEqual(H.add_description(raw, "Nowy."), (raw, "kept"))

    def test_empty_description_is_filled_in_place(self):
        raw = b"---\ntitle: T\ndescription:\nupdated: 2026-10-01\n---\nx\n"
        new, outcome = H.add_description(raw, "Opis.")
        self.assertEqual(outcome, "filled")
        self.assertEqual(new, b"---\ntitle: T\ndescription: Opis.\nupdated: 2026-10-01\n---\nx\n")

    def test_special_characters_round_trip(self):
        for text in ("Opis: z dwukropkiem", "cytat \"w środku\" i # znak", "`kod` na początku",
                     "- myślnik na początku", "yes", "2026-10-11", "123", "100% pewne: tak",
                     "ścieżka \\ z ukośnikiem", "{nawias} [lista]", "@at & * ! |", "x y"):
            new, _ = H.add_description(b"---\nupdated: 2026-10-01\n---\n", text)
            loaded = yaml.safe_load(new.split(b"---\n")[1])
            self.assertEqual(loaded["description"], " ".join(text.split()), text)
            self.assertEqual(H.header_of_bytes(new).description, " ".join(text.split()))

    def test_unreadable_header_is_refused(self):
        with self.assertRaises(H.HeaderEditError):
            H.add_description(b"---\nsource: a \"b: c\": d\n---\n", "Opis.")


# =========================================================================================
# generator
# =========================================================================================

class GeneratorTests(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture(self)
        fx = self.fx
        fx.write(f"{ALFA}/catalog.md", MARKED)
        fx.doc(f"{ALFA}/data/b-plik.md", "Drugi plik.")
        fx.doc(f"{ALFA}/data/a-plik.md", "Pierwszy plik.", extra="updated: 2026-10-01\nreview: co miesiąc")
        fx.doc(f"{ALFA}/data/bez-opisu.md")
        fx.doc(f"{ALFA}/data/_szablon.md", "Plik zaczynający się od podkreślnika.")
        fx.doc(f"{ALFA}/data/README.md", "Plik strukturalny.")
        fx.write(f"{ALFA}/data/dane.csv", "a,b\n")
        fx.doc(f"{ALFA}/data/sales/x.md", "Plik w podkatalogu.")
        fx.doc(f"{ALFA}/data/research/r1.md", "Nie wolno go listować.")
        fx.doc(f"{ALFA}/data/research/README.md", "Badania — opis z README.")
        fx.doc(f"{ALFA}/data/kierunek/_index.md", "Kierunek z własnym indeksem.")
        fx.doc(f"{ALFA}/data/kierunek/p1.md", "Nie wolno go listować.")
        fx.doc(f"{ALFA}/data/goly/_index.md")
        fx.doc(f"{ALFA}/deliverables/oferta.md", "Oferta dla klienta.")
        fx.doc(f"{ALFA}/deliverables/pakiet/czesc.md", "Część pakietu.")

    def test_sections_regenerated_and_everything_else_byte_for_byte(self):
        rc, out, err = self.fx.run("generate", "--entity", ALFA)
        self.assertEqual(rc, 0, err)
        text = self.fx.read(f"{ALFA}/catalog.md").decode()
        self.assertEqual(region(text, "data"), [
            "- [`a-plik.md`](data/a-plik.md) — Pierwszy plik.",
            "- [`b-plik.md`](data/b-plik.md) — Drugi plik.",
            "- [`bez-opisu.md`](data/bez-opisu.md)",
            "- [`goly/`](data/goly/)",
            "- [`kierunek/`](data/kierunek/) — Kierunek z własnym indeksem.",
            "- [`research/`](data/research/) — Badania — opis z README.",
            "- [`sales/x.md`](data/sales/x.md) — Plik w podkatalogu.",
        ])
        self.assertEqual(outside(text), outside(MARKED))
        self.assertNotIn("stara treść", text)

    def test_deliverables_listed_per_file_although_on_the_exclusion_list(self):
        self.fx.run("generate", "--entity", ALFA)
        text = self.fx.read(f"{ALFA}/catalog.md").decode()
        self.assertEqual(region(text, "deliverables"), [
            "- [`oferta.md`](deliverables/oferta.md) — Oferta dla klienta.",
            "- [`pakiet/czesc.md`](deliverables/pakiet/czesc.md) — Część pakietu.",
        ])

    def test_freshness_fields_never_reach_the_catalog(self):
        self.fx.run("generate", "--entity", ALFA)
        text = self.fx.read(f"{ALFA}/catalog.md").decode()
        self.assertNotIn("2026-10-01", text)
        self.assertNotIn("co miesiąc", text)

    def test_every_link_resolves_from_the_catalog(self):
        self.fx.run("generate", "--entity", ALFA)
        text = self.fx.read(f"{ALFA}/catalog.md").decode()
        for target in M.LINK_RE.finditer(text):
            self.assertTrue((self.fx.root / ALFA / target.group("target")).exists(), target.group(0))

    def test_crlf_catalog_keeps_its_line_endings(self):
        crlf = MARKED.replace("\n", "\r\n").encode()
        self.fx.write(f"{ALFA}/catalog.md", crlf)
        self.fx.run("generate", "--entity", ALFA)
        new = self.fx.read(f"{ALFA}/catalog.md")
        self.assertNotIn(b"\n", new.replace(b"\r\n", b""))
        self.assertEqual(outside(new.decode()), outside(crlf.decode()))

    def test_second_run_changes_nothing(self):
        self.fx.run("generate", "--entity", ALFA)
        first = self.fx.read(f"{ALFA}/catalog.md")
        rc, out, _ = self.fx.run("generate", "--entity", ALFA)
        self.assertEqual(self.fx.read(f"{ALFA}/catalog.md"), first)
        self.assertIn("bez zmian 1", out)

    def test_dry_run_writes_nothing(self):
        before = self.fx.read(f"{ALFA}/catalog.md")
        rc, out, _ = self.fx.run("generate", "--entity", ALFA, "--dry-run")
        self.assertEqual(rc, 0)
        self.assertIn(f"do przeliczenia: {ALFA}/catalog.md", out)
        self.assertEqual(self.fx.read(f"{ALFA}/catalog.md"), before)

    def test_entity_without_markers_is_refused(self):
        plain = "# BETA\n\n- `data/x.md` — ręczny wpis\n"
        self.fx.write(f"{BETA}/catalog.md", plain)
        self.fx.doc(f"{BETA}/data/x.md", "Opis.")
        rc, out, err = self.fx.run("generate", "--entity", BETA)
        self.assertNotEqual(rc, 0)
        self.assertIn("nieprzygotowana", err)
        self.assertEqual(self.fx.read(f"{BETA}/catalog.md").decode(), plain)

    def test_all_skips_unprepared_entities_and_names_them(self):
        self.fx.write(f"{BETA}/catalog.md", "# BETA\n")
        rc, out, err = self.fx.run("generate", "--all")
        self.assertEqual(rc, 0, err)
        self.assertIn(f"przeliczono: {ALFA}/catalog.md", out)
        self.assertIn(f"pominięte): 1 — {BETA}", out)
        self.assertEqual(self.fx.read(f"{BETA}/catalog.md"), b"# BETA\n")

    def test_malformed_markers_leave_the_file_alone(self):
        cases = {
            "END bez START": "<!-- AUTO-CATALOG:END -->\n",
            "zagnieżdżony START": "<!-- AUTO-CATALOG:START data -->\n<!-- AUTO-CATALOG:START deliverables -->\n"
                                  "<!-- AUTO-CATALOG:END -->\n",
            "niezamknięta": "<!-- AUTO-CATALOG:START data -->\nx\n",
            "dwa razy ten sam": "<!-- AUTO-CATALOG:START data -->\n<!-- AUTO-CATALOG:END -->\n"
                                "<!-- AUTO-CATALOG:START data/ -->\n<!-- AUTO-CATALOG:END -->\n",
            "brak katalogu": "<!-- AUTO-CATALOG:START nie-ma-takiego -->\n<!-- AUTO-CATALOG:END -->\n",
            "bez nazwy": "<!-- AUTO-CATALOG:START -->\n<!-- AUTO-CATALOG:END -->\n",
            "wyjście poza encję": "<!-- AUTO-CATALOG:START ../BETA -->\n<!-- AUTO-CATALOG:END -->\n",
        }
        for name, body in cases.items():
            text = "# K\n\n" + body
            self.fx.write(f"{ALFA}/catalog.md", text)
            rc, _, err = self.fx.run("generate", "--entity", ALFA)
            self.assertEqual(rc, 1, name)
            self.assertIn("plik bez zmian", err, name)
            self.assertEqual(self.fx.read(f"{ALFA}/catalog.md").decode(), text, name)

    def test_markers_inside_a_code_fence_are_text(self):
        text = "# K\n\n```\n<!-- AUTO-CATALOG:START data -->\n```\n"
        self.fx.write(f"{ALFA}/catalog.md", text)
        rc, _, err = self.fx.run("generate", "--entity", ALFA)
        self.assertIn("nieprzygotowana", err)

    def test_nested_section_is_left_to_its_own_marker(self):
        text = ("# K\n<!-- AUTO-CATALOG:START data -->\n<!-- AUTO-CATALOG:END -->\n"
                "## sprzedaż\n<!-- AUTO-CATALOG:START data/sales -->\n<!-- AUTO-CATALOG:END -->\n")
        self.fx.write(f"{ALFA}/catalog.md", text)
        rc, _, err = self.fx.run("generate", "--entity", ALFA)
        self.assertEqual(rc, 0, err)
        new = self.fx.read(f"{ALFA}/catalog.md").decode()
        self.assertNotIn("sales", "\n".join(region(new, "data")))
        self.assertEqual(region(new, "data/sales"), ["- [`x.md`](data/sales/x.md) — Plik w podkatalogu."])

    def test_stats_for_marked_and_unmarked_entities(self):
        self.fx.write(f"{BETA}/catalog.md", "# BETA\n")
        self.fx.doc(f"{BETA}/data/x.md", "Opis.")
        rc, out, _ = self.fx.run("generate", "--all", "--dry-run", "--stats")
        self.assertIn(f"{ALFA}: sekcje 2 (ze znaczników)", out)
        self.assertIn(f"{BETA}: sekcje 1 (hipotetyczne", out)
        self.assertIn("  data: ", out)
        self.assertEqual(self.fx.read(f"{BETA}/catalog.md"), b"# BETA\n")

    def test_path_with_spaces_gets_an_angle_bracket_link(self):
        self.fx.doc(f"{ALFA}/data/Baza kontaktów/plik z spacją.md", "Opis.")
        self.fx.run("generate", "--entity", ALFA)
        text = self.fx.read(f"{ALFA}/catalog.md").decode()
        self.assertIn("- [`Baza kontaktów/plik z spacją.md`](<data/Baza kontaktów/plik z spacją.md>) — Opis.", text)


# =========================================================================================
# the description check
# =========================================================================================

class CheckTests(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture(self, exclude={f"{BETA}/data/maszynowe": "Rekordy przebiegów maszynowych, nie ustalenia."})

    def findings(self):
        rc, out, err = self.fx.run("check")
        lines = [ln.split("\t") for ln in out.splitlines() if ln.strip()]
        for parts in lines:
            self.assertEqual(len(parts), 4, parts)
            self.assertIn(parts[0], ("ERROR", "WARN"))
        return rc, {parts[2]: parts for parts in lines}

    def test_missing_description_is_an_error_with_the_path(self):
        self.fx.doc(f"{ALFA}/data/z-opisem.md", "Jest opis.")
        self.fx.doc(f"{ALFA}/data/bez-pola.md", extra="updated: 2026-10-01")
        self.fx.doc(f"{ALFA}/data/bez-naglowka.md")
        rc, found = self.findings()
        self.assertEqual(rc, 1)
        self.assertEqual(set(found), {f"{ALFA}/data/bez-pola.md", f"{ALFA}/data/bez-naglowka.md"})
        self.assertEqual(found[f"{ALFA}/data/bez-pola.md"][1], "description")

    def test_empty_field_is_missing(self):
        self.fx.write(f"{ALFA}/data/pusty.md", "---\ndescription:\n---\n")
        self.fx.write(f"{ALFA}/data/spacje.md", "---\ndescription: '   '\n---\n")
        rc, found = self.findings()
        self.assertEqual(set(found), {f"{ALFA}/data/pusty.md", f"{ALFA}/data/spacje.md"})
        self.assertIn("puste", found[f"{ALFA}/data/pusty.md"][3])

    def test_unparseable_header(self):
        self.fx.write(f"{ALFA}/data/zly.md", "---\nsource: Gmail \"ODP: x\": y\n---\n")
        rc, found = self.findings()
        self.assertEqual(found[f"{ALFA}/data/zly.md"][1], "header")

    def test_files_in_subtrees_given_a_directory_row_are_silent(self):
        self.fx.doc(f"{ALFA}/data/kierunek/_index.md")
        self.fx.doc(f"{ALFA}/data/kierunek/p1.md")
        self.fx.doc(f"{ALFA}/data/research/r1.md")
        self.fx.doc(f"{ALFA}/data/_szablon.md")
        self.fx.doc(f"{ALFA}/data/README.md")
        self.fx.doc(f"{ALFA}/archive/data/stary.md")
        self.fx.doc(f"{ALFA}/notatki.md")
        rc, found = self.findings()
        self.assertEqual((rc, found), (0, {}))

    def test_stale_section_is_not_reported(self):
        self.fx.write(f"{ALFA}/catalog.md", "# K\n<!-- AUTO-CATALOG:START data -->\n<!-- AUTO-CATALOG:END -->\n")
        self.fx.doc(f"{ALFA}/data/nowy.md", "Nowy plik z opisem, generator jeszcze nie biegł.")
        rc, found = self.findings()
        self.assertEqual((rc, found), (0, {}))

    def test_configured_exemption_is_silent_and_counted(self):
        self.fx.doc(f"{BETA}/data/maszynowe/run-1.md")
        self.fx.doc(f"{BETA}/data/ustalenie.md")
        rc, found = self.findings()
        self.assertEqual(set(found), {f"{BETA}/data/ustalenie.md"})
        rc, out, _ = self.fx.run("check", "--summary")
        self.assertIn("wyłączone z wymogu (description_exclude): 1", out)
        self.assertIn("bez opisu: 1", out)

    def test_exemption_without_reason_is_a_config_error(self):
        fx = Fixture(self, exclude={f"{ALFA}/data": ""})
        rc, out, err = fx.run("check")
        self.assertEqual(rc, 2)
        self.assertIn("bez powodu", err)

    def test_no_scope_configured_is_silence(self):
        fx = Fixture(self, listed=())
        fx.doc(f"{ALFA}/data/bez-opisu.md")
        self.assertEqual(fx.run("check"), (0, "", ""))

    def test_engagement_data_at_depth_is_in_scope(self):
        self.fx.doc(f"{ALFA}/ZAANGAZOWANIE/data/notatka.md")
        self.fx.doc(f"{ALFA}/ZAANGAZOWANIE/deliverables/oferta.md", "Opis.")
        rc, found = self.findings()
        self.assertEqual(set(found), {f"{ALFA}/ZAANGAZOWANIE/data/notatka.md"})

    def test_department_check_does_not_walk_into_its_projects(self):
        fx = self.fx
        fx.write(f"{DEPT}/box.yaml", "name: DZIAL\nprefix: dzial\n")
        fx.write(f"{DEPT}/status.md", "# S\n")
        fx.doc(f"{DEPT}/data/notatka-dzialu.md")
        fx.doc(f"{DEPT}/projects/PROJ/data/notatka-projektu.md")
        rc, found = self.findings()
        self.assertEqual(set(found), {f"{DEPT}/data/notatka-dzialu.md", f"{DEPT}/projects/PROJ/data/notatka-projektu.md"})

    def test_company_check_does_not_walk_into_its_projects(self):
        fx = self.fx
        schema = yaml.safe_load(fx.read("tools/tasks/schema.yaml"))
        schema["company"] = "company"
        fx.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        fx.write("company/status.md", "# S\n")
        fx.doc("company/data/notatka-firmy.md")
        fx.doc("company/projects/PROJ/data/notatka-projektu.md")
        rc, found = self.findings()
        self.assertEqual(set(found), {"company/data/notatka-firmy.md", "company/projects/PROJ/data/notatka-projektu.md"})
        repo = C.Repo.load(self.fx.rules())
        self.assertIn("company/projects", repo.nested)
        self.assertEqual(repo.owner("company/projects/PROJ/data/notatka-projektu.md"), "company/projects/PROJ")


# =========================================================================================
# migration
# =========================================================================================

CATALOG_TODAY = textwrap.dedent("""\
    ---
    updated: 2026-10-01
    ---
    # ALFA — File Catalog

    ## Root
    - `project.md` — cel projektu.

    ## data/ (knowledge)
    - `pipeline-map.md` — mapa pipeline'u
      zawinięta na dwie linie.
    - [`linkowany.md`](data/linkowany.md) — plik podany odnośnikiem; zobacz [inny](data/pipeline-map.md).
    - [bez-code-spanu.md](data/bez-code-spanu.md) — odnośnik bez code spanu
    - **pogrubiony.md** — plik nazwany pogrubieniem: z dwukropkiem
    - `podwojny.md` — pierwszy opis
    - `podwojny.md` — drugi opis
    - `ma-opis.md` — opis z katalogu
    - `ma-ten-sam.md` — ten sam opis
    - `context/projects/BETA/data/cudzy.md` — plik innej encji
    - `nie-ma-go.md` — ścieżka bez pliku
    - `wsad-*.md` — wzorzec
    - `kierunek/` — kierunek badań

    ### copy/ — podkatalog sekcji
    - `rama.md` — rama wiadomości

    | Plik | Co utrwala | Stan |
    |---|---|---|
    | [`tabela.md`](data/tabela.md) | wiersz tabeli z \\| kreską | gotowe |

    | Chcesz | Czytaj |
    |---|---|
    | zrozumieć mapę | `data/pipeline-map.md` |

    ## deliverables/
    - `oferta.md` — oferta dla klienta
    - `crlf.md` — plik z końcami CRLF
    - `bez-naglowka.md` — plik bez nagłówka
    """)


class MigrationTests(unittest.TestCase):
    def setUp(self):
        fx = self.fx = Fixture(self)
        fx.write(f"{ALFA}/catalog.md", CATALOG_TODAY)
        for name in ("pipeline-map.md", "linkowany.md", "bez-code-spanu.md", "pogrubiony.md", "podwojny.md",
                     "wsad-1.md", "wsad-2.md", "tabela.md", "copy/rama.md"):
            fx.doc(f"{ALFA}/data/{name}", extra="updated: 2026-10-01")
        fx.doc(f"{ALFA}/data/ma-opis.md", "Opis w nagłówku inny niż w katalogu.")
        fx.doc(f"{ALFA}/data/ma-ten-sam.md", "ten sam opis")
        fx.doc(f"{ALFA}/data/nieskatalogowany.md")
        fx.doc(f"{ALFA}/data/kierunek/_index.md")
        fx.doc(f"{ALFA}/deliverables/oferta.md", extra=(
            "zrodla:\n  - przyjecie:abc\nverified:\n  - by: human:alice\n    at: 2026-03-04T11:20:00+01:00\n"
            "updated: 2026-10-01\nreview: co miesiąc"))
        fx.write(f"{ALFA}/deliverables/crlf.md", b"---\r\nupdated: 2026-10-01\r\n---\r\n\r\nTre\xc5\x9b\xc4\x87\r\n")
        fx.doc(f"{ALFA}/deliverables/bez-naglowka.md")
        fx.doc(f"{BETA}/data/cudzy.md")
        self.snapshot = {p: p.read_bytes() for p in fx.root.rglob("*") if p.is_file()}

    def analyse(self):
        rules = self.fx.rules()
        reports, ctx = M.build(rules, C.Repo.load(rules), [ALFA])
        return reports[0], ctx

    def entry(self, report, path):
        hits = [e for e in report.entries if e.ref.path == path]
        self.assertTrue(hits, path)
        return hits[0]

    def test_section_rule_resolves_where_the_entity_root_misses(self):
        report, _ = self.analyse()
        e = self.entry(report, "pipeline-map.md")
        self.assertEqual((e.resolved, e.rule), (f"{ALFA}/data/pipeline-map.md", "sekcja"))
        self.assertFalse(e.naive_hit)
        self.assertEqual(e.description, "mapa pipeline'u zawinięta na dwie linie.")

    def test_subsection_heading_is_read_against_its_parent(self):
        report, _ = self.analyse()
        self.assertEqual(self.entry(report, "rama.md").resolved, f"{ALFA}/data/copy/rama.md")

    def test_entry_shapes(self):
        report, _ = self.analyse()
        self.assertEqual(self.entry(report, "data/linkowany.md").description,
                         "plik podany odnośnikiem; zobacz inny.")
        self.assertEqual(self.entry(report, "data/bez-code-spanu.md").category, "proven")
        bold = self.entry(report, "pogrubiony.md")
        self.assertEqual((bold.ref.kind, bold.category), ("bold", "proven"))
        table = self.entry(report, "data/tabela.md")
        self.assertEqual((table.shape, table.primary, table.description), ("table", True, "wiersz tabeli z | kreską"))
        nav = [e for e in report.entries if e.ref.path == "data/pipeline-map.md"][0]
        # The path repeats the section's directory, so it resolves from the entity root.
        self.assertEqual((nav.primary, nav.description, nav.rule), (False, "zrozumieć mapę", "korzeń encji"))

    def test_full_path_is_read_from_the_repository_root_and_another_entity_is_not_written(self):
        report, _ = self.analyse()
        e = self.entry(report, f"{BETA}/data/cudzy.md")
        self.assertEqual((e.rule, e.category, e.reason), ("od korzenia repozytorium", "unproven", "cross-entity"))
        self.assertNotIn(f"{BETA}/data/cudzy.md", report.plan)

    def test_unproven_categories(self):
        report, _ = self.analyse()
        self.assertEqual(self.entry(report, "nie-ma-go.md").reason, "no-file")
        self.assertEqual(self.entry(report, "wsad-*.md").reason, "ambiguous")
        self.assertEqual(self.entry(report, "project.md").reason, "out-of-scope")
        self.assertEqual(self.entry(report, "kierunek/").category, "directory")
        self.assertIn(f"{ALFA}/data/kierunek", report.dir_rows_without_source)

    def test_report_buckets(self):
        report, _ = self.analyse()
        self.assertIn(f"{ALFA}/data/podwojny.md", [c["file"] for c in report.conflicts])
        self.assertNotIn(f"{ALFA}/data/podwojny.md", report.plan)
        self.assertEqual([d["file"] for d in report.differ], [f"{ALFA}/data/ma-opis.md"])
        self.assertEqual(report.same, [f"{ALFA}/data/ma-ten-sam.md"])
        # A pattern names no file, so the files it matches stay without an entry.
        self.assertEqual([u["file"] for u in report.unlisted],
                         [f"{ALFA}/data/{n}" for n in ("nieskatalogowany.md", "wsad-1.md", "wsad-2.md")])
        self.assertEqual(report.plan[f"{ALFA}/data/pogrubiony.md"], "plik nazwany pogrubieniem: z dwukropkiem")

    def test_naive_resolution_is_counted_for_comparison(self):
        report, _ = self.analyse()
        s = M.summary_of(report)
        self.assertGreater(s["hits_section_rule_without_link"], s["hits_naive_without_link"])

    def test_control_run_writes_nothing(self):
        rc, out, _ = self.fx.run("migrate", "--dry-run")
        self.assertEqual(rc, 0)
        self.assertIn("przebieg kontrolny", out)
        rc, out, _ = self.fx.run("migrate", "--json")
        self.assertIn('"write": false', out)
        after = {p: p.read_bytes() for p in self.fx.root.rglob("*") if p.is_file()}
        self.assertEqual(after, self.snapshot)

    def test_write_inserts_descriptions_as_text(self):
        rc, out, err = self.fx.run("migrate", "--write")
        self.assertEqual(rc, 0, err)
        offer = self.fx.read(f"{ALFA}/deliverables/oferta.md")
        before = self.snapshot[self.fx.root / ALFA / "deliverables/oferta.md"]
        self.assertEqual(offer, b"---\ndescription: oferta dla klienta\n" + before[4:])
        self.assertEqual(self.fx.read(f"{ALFA}/deliverables/crlf.md"),
                         b"---\r\ndescription: plik z ko\xc5\x84cami CRLF\r\nupdated: 2026-10-01\r\n---\r\n\r\nTre\xc5\x9b\xc4\x87\r\n")
        self.assertTrue(self.fx.read(f"{ALFA}/deliverables/bez-naglowka.md").startswith(
            "---\ndescription: plik bez nagłówka\n---\n\n".encode()))
        bold = H.read_header(self.fx.root / ALFA / "data/pogrubiony.md")
        self.assertEqual(bold.description, "plik nazwany pogrubieniem: z dwukropkiem")
        self.assertEqual(bold.data["updated"].isoformat(), "2026-10-01")
        # left alone: a different description, two entries, another entity's file, the catalog
        self.assertEqual(H.read_header(self.fx.root / ALFA / "data/ma-opis.md").description,
                         "Opis w nagłówku inny niż w katalogu.")
        self.assertIsNone(H.read_header(self.fx.root / ALFA / "data/podwojny.md").description)
        self.assertIsNone(H.read_header(self.fx.root / BETA / "data/cudzy.md").description)
        self.assertEqual(self.fx.read(f"{ALFA}/catalog.md").decode(), CATALOG_TODAY)

    def test_write_waits_for_files_with_uncommitted_changes(self):
        self.fx.init_git()
        self.fx.doc(f"{ALFA}/deliverables/oferta.md", extra="updated: 2026-10-02")
        rc, out, _ = self.fx.run("migrate", "--write")
        self.assertIn("waits-uncommitted-file 1", out)
        self.assertIsNone(H.read_header(self.fx.root / ALFA / "deliverables/oferta.md").description)
        self.assertEqual(H.read_header(self.fx.root / ALFA / "data/pogrubiony.md").description,
                         "plik nazwany pogrubieniem: z dwukropkiem")

    def test_write_waits_for_an_entity_whose_catalog_is_uncommitted(self):
        self.fx.init_git()
        self.fx.write(f"{ALFA}/catalog.md", CATALOG_TODAY + "\nzmiana innego czatu\n")
        rc, out, _ = self.fx.run("migrate", "--write")
        self.assertIn("waits-uncommitted-catalog", out)
        self.assertIsNone(H.read_header(self.fx.root / ALFA / "data/pogrubiony.md").description)


CATALOG_PRIMARY = textwrap.dedent("""\
    # ALFA — katalog

    ## data/
    - `glowny.md` — opis z pozycji głównej
    - `sporny.md` — pierwszy opis
    - `sporny.md` — drugi opis
    - `ma-opis.md` — opis z pozycji głównej, nagłówek ma inny

    | Plik | Co niesie |
    |---|---|
    | `tabelowy.md` | opis z pierwszej kolumny tabeli |

    | Chcesz | Czytaj |
    |---|---|
    | wiedzieć, co jest główne | `data/glowny.md` |
    | rozstrzygnąć spór | `data/sporny.md` |
    | przeczytać istniejący opis | `data/ma-opis.md` |
    | znaleźć tabelę | `data/tabelowy.md` |
    | jedno pytanie | `data/nawigacyjny.md` |
    | drugie pytanie | `data/nawigacyjny.md` |
    """)


class PrimaryEntryTests(unittest.TestCase):
    """A file named twice with two descriptions takes the primary entry's description."""

    def setUp(self):
        fx = self.fx = Fixture(self)
        fx.write(f"{ALFA}/catalog.md", CATALOG_PRIMARY)
        for name in ("glowny.md", "sporny.md", "tabelowy.md", "nawigacyjny.md"):
            fx.doc(f"{ALFA}/data/{name}", extra="updated: 2026-10-01")
        fx.doc(f"{ALFA}/data/ma-opis.md", "Opis, który już stoi w nagłówku.")

    def analyse(self):
        rules = self.fx.rules()
        reports, _ = M.build(rules, C.Repo.load(rules), [ALFA])
        return reports[0]

    def test_one_primary_description_decides(self):
        report = self.analyse()
        self.assertEqual(report.plan[f"{ALFA}/data/glowny.md"], "opis z pozycji głównej")
        self.assertEqual(report.plan[f"{ALFA}/data/tabelowy.md"], "opis z pierwszej kolumny tabeli")
        decided = {b["file"]: b for b in report.by_primary}
        self.assertEqual(set(decided), {f"{ALFA}/data/{n}" for n in ("glowny.md", "tabelowy.md", "ma-opis.md")})
        self.assertEqual(decided[f"{ALFA}/data/glowny.md"]["outcome"], "to-write")
        self.assertEqual(len(decided[f"{ALFA}/data/glowny.md"]["descriptions"]), 2)
        s = M.summary_of(report)
        self.assertEqual((s["decided_by_primary"], s["decided_by_primary_to_write"]), (3, 2))

    def test_without_one_primary_description_a_person_decides(self):
        """Two primary entries saying different things, and two navigation rows with no
        primary entry at all — neither gives one description, so neither is written."""
        report = self.analyse()
        waiting = [f"{ALFA}/data/nawigacyjny.md", f"{ALFA}/data/sporny.md"]
        self.assertEqual([c["file"] for c in report.conflicts], waiting)
        for path in waiting:
            self.assertNotIn(path, report.plan)
            self.assertIn(path, report.after)

    def test_existing_description_is_kept(self):
        report = self.analyse()
        self.assertEqual([d["file"] for d in report.differ], [f"{ALFA}/data/ma-opis.md"])
        decided = {b["file"]: b["outcome"] for b in report.by_primary}
        self.assertEqual(decided[f"{ALFA}/data/ma-opis.md"], "header-has-another")

    def test_report_counts_and_lists_both_descriptions(self):
        rc, out, _ = self.fx.run("migrate", "--dry-run")
        self.assertEqual(rc, 0)
        self.assertIn("rozstrzygnięte pozycją główną 3", out)
        self.assertIn("do rozstrzygnięcia 2 (bez jednego opisu z pozycji głównych", out)
        self.assertIn("## Rozstrzygnięte pozycją główną — do przejrzenia (3)", out)
        line = next(ln for ln in out.splitlines() if ln.startswith(f"- `{ALFA}/data/glowny.md`"))
        self.assertIn("[do zapisu]", line)
        self.assertIn("(główna): opis z pozycji głównej", line)
        self.assertIn("wiedzieć, co jest główne", line)
        self.assertIn("## Dwie pozycje o różnych opisach — do rozstrzygnięcia (2)", out)

    def test_write(self):
        rc, out, err = self.fx.run("migrate", "--write")
        self.assertEqual(rc, 0, err)
        header = lambda n: H.read_header(self.fx.root / ALFA / "data" / n)  # noqa: E731
        self.assertEqual(header("glowny.md").description, "opis z pozycji głównej")
        self.assertEqual(header("tabelowy.md").description, "opis z pierwszej kolumny tabeli")
        self.assertIsNone(header("sporny.md").description)
        self.assertIsNone(header("nawigacyjny.md").description)
        self.assertEqual(header("ma-opis.md").description, "Opis, który już stoi w nagłówku.")


CATALOG_DIRS = textwrap.dedent("""\
    # ALFA — katalog

    ## Root
    - `skills/` — skille encji, poza sekcjami generowanymi

    ## data/
    - `zwykly.md` — zwykły plik
    - `kierunek/` — kierunek z indeksem bez nagłówka
    - `kierunek2/` — kierunek z nagłówkiem bez opisu
    - `research/` — badania opisane dziś w katalogu
    - `output/` — wyniki maszynowe: podkatalog bez indeksu i README
    - `opisany/` — opis z katalogu, którego katalog nie potrzebuje
    - `pusty/`
    - `sporny/` — pierwszy opis
    - `sporny/` — drugi opis
    - `glowny/` — opis z pozycji głównej
    - `zly/` — indeks z nagłówkiem nieczytelnym

    | Chcesz | Czytaj |
    |---|---|
    | kierunek główny | `data/glowny/` |
    """)


def load_graph():
    """The template's link graph — check #20 asks it which files are orphans."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "catalog_test_graph", REPO / "tools" / "context-graph" / "graph.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class DirectoryRowTests(unittest.TestCase):
    """D6: a subdirectory the generated section gives one row describes itself."""

    def setUp(self):
        fx = self.fx = Fixture(self)
        fx.write(f"{ALFA}/catalog.md", CATALOG_DIRS)
        fx.doc(f"{ALFA}/data/zwykly.md", "Zwykły plik.")
        fx.write(f"{ALFA}/data/kierunek/_index.md", "# Kierunek\n\nIndeks kierunku.\n")
        fx.doc(f"{ALFA}/data/kierunek/p1.md")
        fx.write(f"{ALFA}/data/kierunek2/_index.md", "---\nupdated: 2026-10-01\n---\n\n# Kierunek 2\n")
        fx.write(f"{ALFA}/data/research/README.md", "# research\n\nTekst README.\n")
        fx.doc(f"{ALFA}/data/research/r1.md")
        fx.write(f"{ALFA}/data/output/wynik.csv", "a,b\n")
        fx.doc(f"{ALFA}/data/opisany/_index.md", "Opis z indeksu.")
        fx.write(f"{ALFA}/data/pusty/_index.md", "# Pusty\n")
        fx.write(f"{ALFA}/data/sporny/_index.md", "# Sporny\n")
        fx.write(f"{ALFA}/data/glowny/_index.md", "# Główny\n")
        fx.write(f"{ALFA}/data/zly/_index.md", "---\nsource: a \"b: c\": d\n---\n# Zły\n")
        fx.write(f"{ALFA}/data/bez-pozycji/_index.md", "# Bez pozycji\n")
        fx.write(f"{ALFA}/skills/x/SKILL.md", "---\nname: x\n---\n")
        self.snapshot = {p: p.read_bytes() for p in fx.root.rglob("*") if p.is_file()}

    def analyse(self):
        rules = self.fx.rules()
        reports, _ = M.build(rules, C.Repo.load(rules), [ALFA])
        return reports[0]

    def test_targets_follow_the_generator_reading_order(self):
        report = self.analyse()
        plan = {d.rsplit("/", 1)[-1]: (p.target.rsplit("/", 1)[-1], p.how) for d, p in report.dir_plan.items()}
        self.assertEqual(plan, {
            "kierunek": ("_index.md", M.DIR_TO_INDEX),
            "kierunek2": ("_index.md", M.DIR_TO_INDEX),
            "glowny": ("_index.md", M.DIR_TO_INDEX),
            "research": ("README.md", M.DIR_TO_README),
            "output": ("README.md", M.DIR_NEW_README),
        })
        self.assertTrue(report.dir_plan[f"{ALFA}/data/glowny"].by_primary)
        self.assertEqual(report.dir_plan[f"{ALFA}/data/glowny"].description, "opis z pozycji głównej")
        s = M.summary_of(report)
        self.assertEqual((s["directories_to_index"], s["directories_to_readme"], s["directories_new_readme"],
                          s["directories_two_descriptions"], s["directories_refused_unreadable_header"],
                          s["directories_decided_by_primary"]), (3, 1, 1, 1, 1, 1))

    def test_rows_left_without_a_description_are_listed_with_the_reason(self):
        report = self.analyse()
        after = {a["directory"].rsplit("/", 1)[-1]: a["reason"] for a in report.dir_after}
        self.assertEqual(after, {
            "bez-pozycji": M.DIR_AFTER_REASONS["no-entry"],
            "pusty": M.DIR_AFTER_REASONS["no-description"],
            "sporny": M.DIR_AFTER_REASONS["conflict"],
            "zly": M.DIR_AFTER_REASONS["refused"],
        })
        self.assertNotIn(f"{ALFA}/data/opisany", report.dir_plan)
        rc, out, _ = self.fx.run("migrate", "--dry-run")
        self.assertIn("do istniejącego `_index.md` 3, do istniejącego `README.md` 1, nowy `README.md` 1", out)
        self.assertIn("**po zapisie bez opisu zostanie 4 wierszy podkatalogów**", out)
        self.assertIn(f"- `{ALFA}/data/bez-pozycji/` — {M.DIR_AFTER_REASONS['no-entry']}", out)

    def test_directory_outside_the_generated_sections_is_left_alone(self):
        report = self.analyse()
        skills = [e for e in report.entries if e.ref.path == "skills/"][0]
        self.assertEqual(skills.category, "directory")
        self.assertNotIn(f"{ALFA}/skills", report.dir_plan)
        self.fx.run("migrate", "--write")
        self.assertFalse((self.fx.root / ALFA / "skills" / "README.md").exists())

    def test_control_run_writes_nothing(self):
        self.fx.run("migrate", "--dry-run")
        self.fx.run("migrate", "--json")
        self.assertEqual({p: p.read_bytes() for p in self.fx.root.rglob("*") if p.is_file()}, self.snapshot)

    def test_write(self):
        rc, out, err = self.fx.run("migrate", "--write")
        self.assertEqual(rc, 0, err)
        data = self.fx.root / ALFA / "data"
        self.assertEqual((data / "kierunek/_index.md").read_bytes(),
                         "---\ndescription: kierunek z indeksem bez nagłówka\n---\n\n# Kierunek\n\nIndeks kierunku.\n".encode())
        self.assertEqual((data / "kierunek2/_index.md").read_bytes(),
                         b"---\ndescription: kierunek z nag\xc5\x82\xc3\xb3wkiem bez opisu\nupdated: 2026-10-01\n---\n\n# Kierunek 2\n")
        self.assertEqual((data / "research/README.md").read_bytes(),
                         "---\ndescription: badania opisane dziś w katalogu\n---\n\n# research\n\nTekst README.\n".encode())
        self.assertEqual((data / "output/README.md").read_bytes(),
                         "---\ndescription: \"wyniki maszynowe: podkatalog bez indeksu i README\"\n---\n".encode())
        self.assertEqual(H.read_header(data / "glowny/_index.md").description, "opis z pozycji głównej")
        for untouched in ("opisany/_index.md", "pusty/_index.md", "sporny/_index.md", "zly/_index.md",
                          "bez-pozycji/_index.md"):
            self.assertEqual((data / untouched).read_bytes(), self.snapshot[data / untouched], untouched)
        self.assertEqual(self.fx.read(f"{ALFA}/catalog.md").decode(), CATALOG_DIRS)
        for key in ("directory-_index.md-created 2", "directory-_index.md-inserted 1",
                    "directory-README.md-created 1", "directory-new-README.md 1"):
            self.assertIn(key, out)
        # The generator now finds every row's description where it looks for it.
        rules = self.fx.rules()
        rows = C.describe(C.WorkTree(rules.root), rules, C.listing(C.WorkTree(rules.root), rules, f"{ALFA}/data"))
        described = {r.name: r.description for r in rows if r.kind == "dir"}
        self.assertEqual(described["output/"], "wyniki maszynowe: podkatalog bez indeksu i README")
        self.assertEqual(described["kierunek/"], "kierunek z indeksem bez nagłówka")
        self.assertEqual(described["research/"], "badania opisane dziś w katalogu")

    def test_new_readme_passes_the_section_standard(self):
        self.fx.run("migrate", "--write")
        readme = self.fx.root / ALFA / "data/output/README.md"
        proc = subprocess.run([sys.executable, str(REPO / "tools" / "sections" / "sections.py"),
                               "check", str(readme)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("0 findings", proc.stdout)

    def test_header_only_round_trips(self):
        for text in ("Opis: z dwukropkiem", "zwykłe zdanie", "2026-10-11", "- myślnik"):
            data = H.header_only(text)
            self.assertTrue(data.startswith(b"---\ndescription: ") and data.endswith(b"\n---\n"))
            self.assertEqual(H.header_of_bytes(data).description, text)

    def test_new_readme_is_not_an_orphan(self):
        """Check #20 asks the link graph; a new README.md lies in a subdirectory named on the
        list of directories catalogued by folder — the only kind of one-row subdirectory that
        has no index — and the graph's exemption rule covers that subtree."""
        fx = self.fx
        fx.init_git()
        rc, out, err = fx.run("migrate", "--write")
        self.assertIn("directory-new-README.md 1", out)
        graph = load_graph()
        config = {"scan_roots": ["context"], "lint_config": "tools/context-lint/config.yaml",
                  "entity_scopes": ["context/projects"], "state_dir": "context/.graph"}
        state = graph.build(config, str(fx.root), persist=False)
        self.assertIsNotNone(state)
        # A node with no inbound link — so only the exemption keeps it off the list.
        self.assertIn(f"{ALFA}/data/output/README.md", state["nodes"])
        self.assertFalse(state["graph"]["in"].get(f"{ALFA}/data/output/README.md"))
        self.assertTrue(graph.exempt(str(fx.root), f"{ALFA}/data/output/README.md", state["rules"]))
        self.assertNotIn(f"{ALFA}/data/output/README.md", state["orphans"])
        self.assertNotIn(f"{ALFA}/data/research/README.md", state["orphans"])
        self.assertNotIn(f"{ALFA}/data/kierunek/_index.md", state["orphans"])
        # The check does fire in this tree: a file the catalog names only in a code span has
        # no inbound link and no exemption.
        self.assertIn(f"{ALFA}/data/zwykly.md", state["orphans"])

    def test_write_waits_for_uncommitted_work(self):
        fx = self.fx
        fx.init_git()
        fx.write(f"{ALFA}/data/kierunek/_index.md", "# Kierunek\n\nZmiana innego czatu.\n")
        (fx.root / ALFA / "data/research/README.md").unlink()
        rc, out, _ = fx.run("migrate", "--write")
        # The index another chat is editing waits, and so does the README deleted and not
        # yet committed — it is not recreated behind that chat's back.
        self.assertIn("directory-waits-uncommitted-file 2", out)
        self.assertEqual(fx.read(f"{ALFA}/data/kierunek/_index.md"), b"# Kierunek\n\nZmiana innego czatu.\n")
        self.assertFalse((fx.root / ALFA / "data/research/README.md").exists())
        self.assertTrue((fx.root / ALFA / "data/output/README.md").exists())

    def test_write_waits_for_an_entity_whose_catalog_is_uncommitted(self):
        fx = self.fx
        fx.init_git()
        fx.write(f"{ALFA}/catalog.md", CATALOG_DIRS + "\nzmiana innego czatu\n")
        rc, out, _ = fx.run("migrate", "--write")
        self.assertIn("directory-waits-uncommitted-catalog 5", out)
        self.assertFalse((fx.root / ALFA / "data/output/README.md").exists())


CATALOG_GENERATED = textwrap.dedent("""\
    # ALFA — katalog

    ## data/
    - `korpus/` — opis korpusu, którego indeks generuje cudzy skrypt
    - `korpus-bez-readme/` — jak wyżej, ale bez ręcznego README
    - `zwykly/` — to samo spoza listy generowanych indeksów
    """)


class GeneratedIndexTests(unittest.TestCase):
    """A directory whose `_index.md` a script elsewhere regenerates takes its description in
    `README.md`, whatever the generator's reading order says."""

    GENERATED = {f"{ALFA}/data/korpus": "indeks generuje cudzy skrypt",
                 f"{ALFA}/data/korpus-bez-readme": "indeks generuje cudzy skrypt"}

    def build(self, generated):
        fx = self.fx = Fixture(self, generated=generated)
        fx.write(f"{ALFA}/catalog.md", CATALOG_GENERATED)
        for name in ("korpus", "zwykly"):
            fx.write(f"{ALFA}/data/{name}/_index.md", f"# {name}\n\nIndeks.\n")
            fx.write(f"{ALFA}/data/{name}/README.md", f"# {name}\n\nRęczny README.\n")
        fx.write(f"{ALFA}/data/korpus-bez-readme/_index.md", "# Korpus bez README\n\nIndeks.\n")
        return fx

    def plan(self):
        rules = self.fx.rules()
        reports, _ = M.build(rules, C.Repo.load(rules), [ALFA])
        return {d.rsplit("/", 1)[-1]: (p.target.rsplit("/", 1)[-1], p.how)
                for d, p in reports[0].dir_plan.items()}

    def test_generated_index_is_skipped_for_the_readme(self):
        self.build(self.GENERATED)
        self.assertEqual(self.plan(), {
            "korpus": ("README.md", M.DIR_TO_README),
            "korpus-bez-readme": ("README.md", M.DIR_NEW_README),
            "zwykly": ("_index.md", M.DIR_TO_INDEX),
        })

    def test_the_same_directory_off_the_list_takes_the_index(self):
        self.build({})
        self.assertEqual(self.plan(), {
            "korpus": ("_index.md", M.DIR_TO_INDEX),
            "korpus-bez-readme": ("_index.md", M.DIR_TO_INDEX),
            "zwykly": ("_index.md", M.DIR_TO_INDEX),
        })

    def test_write_leaves_the_generated_index_alone(self):
        fx = self.build(self.GENERATED)
        before = {n: fx.read(f"{ALFA}/data/{n}/_index.md") for n in ("korpus", "korpus-bez-readme", "zwykly")}
        rc, out, err = fx.run("migrate", "--write")
        self.assertEqual(rc, 0, err)
        data = fx.root / ALFA / "data"
        for name in ("korpus", "korpus-bez-readme"):
            self.assertEqual((data / name / "_index.md").read_bytes(), before[name], name)
        self.assertEqual(
            (data / "korpus/README.md").read_bytes(),
            "---\ndescription: opis korpusu, którego indeks generuje cudzy skrypt\n---\n\n# korpus\n\nRęczny README.\n".encode())
        self.assertEqual(H.read_header(data / "korpus-bez-readme/README.md").description,
                         "jak wyżej, ale bez ręcznego README")
        # Off the list the index still takes the description, and the README is left as it was.
        self.assertEqual(H.read_header(data / "zwykly/_index.md").description,
                         "to samo spoza listy generowanych indeksów")
        self.assertEqual((data / "zwykly/README.md").read_bytes(), "# zwykly\n\nRęczny README.\n".encode())
        # The generator finds the description where the migration put it.
        rules = fx.rules()
        rows = C.describe(C.WorkTree(rules.root), rules, C.listing(C.WorkTree(rules.root), rules, f"{ALFA}/data"))
        described = {r.name: r.description for r in rows if r.kind == "dir"}
        self.assertEqual(described["korpus/"], "opis korpusu, którego indeks generuje cudzy skrypt")

    def test_entry_without_a_reason_is_a_config_error(self):
        for reason in (None, "", "   "):
            with self.subTest(reason=reason):
                fx = Fixture(self, generated={f"{ALFA}/data/korpus": reason})
                with self.assertRaises(C.ConfigError) as ctx:
                    fx.rules()
                self.assertIn("generated_indexes", str(ctx.exception))
                rc, _, err = fx.run("migrate", "--dry-run")
                self.assertEqual(rc, 2)
                self.assertIn("generated_indexes", err)

    def test_entry_with_a_reason_is_read(self):
        fx = Fixture(self, generated={f"/{ALFA}/data/korpus/": "powód"})
        self.assertEqual(fx.rules().generated_indexes, {f"{ALFA}/data/korpus": "powód"})
        self.assertEqual(Fixture(self).rules().generated_indexes, {})


# =========================================================================================
# the hook modes
# =========================================================================================

class StageVerifyTests(unittest.TestCase):
    def setUp(self):
        fx = self.fx = Fixture(self)
        fx.write(f"{ALFA}/catalog.md", MARKED)
        fx.doc(f"{ALFA}/data/a.md", "Plik A.")
        fx.doc(f"{ALFA}/deliverables/o.md", "Oferta.")
        fx.write(f"{BETA}/catalog.md", "# BETA\n<!-- AUTO-CATALOG:START data -->\nnieaktualne\n<!-- AUTO-CATALOG:END -->\n")
        fx.doc(f"{BETA}/data/b.md", "Plik B.")
        rc, _, err = fx.run("generate", "--entity", ALFA)
        self.assertEqual(rc, 0, err)
        fx.init_git()

    def test_stage_recomputes_from_the_index_and_keeps_a_foreign_change_in_the_working_tree(self):
        fx = self.fx
        fx.doc(f"{ALFA}/data/c.md", "Plik C, dodany w commicie.")
        fx.doc(f"{ALFA}/data/d.md", "Plik D, niezacommitowany — innego czatu.")
        fx.git("add", f"{ALFA}/data/c.md")
        foreign = fx.read(f"{ALFA}/catalog.md").decode().replace("Proza wprowadzająca", "Proza ZMIENIONA przez inny czat")
        fx.write(f"{ALFA}/catalog.md", foreign)

        proc = fx.run_process("stage")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), f"{ALFA}/catalog.md")

        staged = fx.git("show", f":{ALFA}/catalog.md")
        self.assertIn("- [`c.md`](data/c.md) — Plik C, dodany w commicie.", staged)
        self.assertNotIn("d.md", staged)
        self.assertNotIn("ZMIENIONA", staged)
        work = fx.read(f"{ALFA}/catalog.md").decode()
        self.assertIn("ZMIENIONA", work)
        self.assertIn("- [`c.md`](data/c.md)", work)
        self.assertIn("- [`d.md`](data/d.md)", work)
        self.assertEqual(fx.git("show", f":{BETA}/catalog.md"), fx.git("show", f"HEAD:{BETA}/catalog.md"))

    def test_stage_is_silent_for_untouched_and_unprepared_entities(self):
        fx = self.fx
        fx.write(f"{ALFA}/catalog.md", "# ALFA bez znaczników\n")
        fx.git("add", f"{ALFA}/catalog.md")
        fx.git("commit", "-qm", "bez znaczników")
        fx.doc(f"{ALFA}/data/e.md", "Plik E.")
        fx.git("add", f"{ALFA}/data/e.md")
        proc = fx.run_process("stage")
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))
        self.assertEqual(fx.git("show", f":{ALFA}/catalog.md"), "# ALFA bez znaczników\n")

    def test_stage_handles_a_deletion_and_a_move(self):
        fx = self.fx
        fx.doc(f"{ALFA}/data/c.md", "Plik C.")
        fx.git("add", "-A")
        fx.git("commit", "-qm", "c")
        fx.run("generate", "--entity", ALFA)
        fx.git("add", "-A")
        fx.git("commit", "-qm", "przeliczony")
        (fx.root / ALFA / "archive").mkdir()
        fx.git("mv", f"{ALFA}/data/c.md", f"{ALFA}/archive/c.md")
        proc = fx.run_process("stage")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("c.md", fx.git("show", f":{ALFA}/catalog.md"))

    def test_stage_never_blocks_the_commit(self):
        fx = self.fx
        (fx.root / "tools/catalog/config.yaml").write_text("listed_dirs: 7\n", encoding="utf-8")
        proc = fx.run_process("stage")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("nie zostały przeliczone", proc.stderr)

    def test_verify_names_a_catalog_left_stale_by_a_commit_without_the_hook(self):
        fx = self.fx
        proc = fx.run_process("verify")
        self.assertEqual((proc.returncode, proc.stdout), (1, f"{BETA}/catalog.md\n"))
        fx.doc(f"{ALFA}/data/c.md", "Plik C.")
        fx.git("add", "-A")
        fx.git("commit", "-qm", "bez haka")
        proc = fx.run_process("verify", "--ref", "HEAD")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout.split(), [f"{ALFA}/catalog.md", f"{BETA}/catalog.md"])

    def test_verify_is_clean_after_stage(self):
        fx = self.fx
        fx.run("generate", "--entity", BETA)
        fx.git("add", "-A")
        fx.git("commit", "-qm", "beta przeliczona")
        fx.doc(f"{ALFA}/data/c.md", "Plik C.")
        fx.git("add", f"{ALFA}/data/c.md")
        self.assertEqual(fx.run_process("stage").returncode, 0)
        fx.git("commit", "-qm", "z hakiem")
        proc = fx.run_process("verify")
        self.assertEqual((proc.returncode, proc.stdout), (0, ""))

    def test_verify_cannot_check_an_unknown_ref(self):
        proc = self.fx.run_process("verify", "--ref", "nie-ma-takiego")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("nie mógł sprawdzić", proc.stderr)


# =========================================================================================
# the wave of descriptions: describe-plan and describe-apply
# =========================================================================================

def tree_output_chars(root: Path, rel: str) -> int:
    """Characters `sections.py tree <rel>` prints — the cost the plan must count, measured by
    running the script itself, not by calling the code under test."""
    proc = subprocess.run([sys.executable, str(REPO / "tools" / "sections" / "sections.py"),
                           "tree", rel], cwd=root, capture_output=True, text=True, encoding="utf-8")
    return len(proc.stdout)


class MeasureTests(unittest.TestCase):
    """The measure counts commits that change a catalog by hand, not those the hook recomputed."""

    def test_hook_recomputation_is_not_by_hand_and_automatic_commits_are_skipped(self):
        fx = Fixture(self)
        fx.init_git()
        cat = f"{ALFA}/catalog.md"
        fx.write(cat, "# Katalog\n\n## data/\n\n<!-- AUTO-CATALOG:START data -->\n<!-- AUTO-CATALOG:END -->\n")
        fx.git("add", "-A")
        fx.git("commit", "-qm", "docs(ALFA): katalog ze znacznikami")
        fx.write(cat, "# Katalog\n\n## data/\n\n<!-- AUTO-CATALOG:START data -->\n- [`a.md`](data/a.md) — opis\n<!-- AUTO-CATALOG:END -->\n")
        fx.doc(f"{ALFA}/data/a.md", "opis")
        fx.git("add", "-A")
        fx.git("commit", "-qm", "docs(ALFA): plik z opisem, sekcja przeliczona hakiem")
        fx.write(cat, "# Katalog\n\nProza dopisana ręcznie.\n\n## data/\n\n<!-- AUTO-CATALOG:START data -->\n- [`a.md`](data/a.md) — opis\n<!-- AUTO-CATALOG:END -->\n")
        fx.git("add", "-A")
        fx.git("commit", "-qm", "docs(ALFA): proza w katalogu")
        fx.write(cat, "# Katalog zmieniony\n\nProza dopisana ręcznie.\n\n## data/\n\n<!-- AUTO-CATALOG:START data -->\n- [`a.md`](data/a.md) — opis\n<!-- AUTO-CATALOG:END -->\n")
        fx.git("add", "-A")
        fx.git("commit", "-qm", "docs(ALFA,zamkniecie): przebieg zamknięcia")
        fx.write(f"{ALFA}/status.md", "# Status zmieniony\n")
        fx.git("add", "-A")
        fx.git("commit", "-qm", "docs(ALFA): tablica bez katalogu")
        rc, out, _ = fx.run("measure", "--since", "2000-01-01", "--until", "2099-12-31", "--json")
        self.assertEqual(rc, 0)
        result = json.loads(out)
        self.assertEqual(result["skipped_automatic"], 1)
        self.assertEqual(result["commits"], 5)  # with the fixture's initial commit, which has no catalog
        self.assertEqual(result["touching_catalog"], 3)
        self.assertEqual(result["by_hand"], 2)  # the first commit (new catalog) and the prose; not the hook's


class DescribePlanTests(unittest.TestCase):
    HEAD = 100

    def setUp(self):
        fx = self.fx = Fixture(self)
        fx.write(f"{ALFA}/data/a-krotki.md", "# Krótki\n\n" + "x" * 40 + "\n")
        fx.write(f"{ALFA}/data/b-dlugi.md", "# Długi\n\n## Sekcja jeden\n\n" + "tekst " * 200
                 + "\n\n## Sekcja dwa\n\n" + "tekst " * 100 + "\n")
        fx.doc(f"{ALFA}/data/c-opisany.md", "Jest opis.")
        fx.doc(f"{ALFA}/data/d-bez-pola.md", extra="updated: 2026-10-01")
        fx.write(f"{ALFA}/data/e-zly.md", "---\nsource: Gmail \"ODP: x\": y\n---\n# Zły\n")
        fx.doc(f"{ALFA}/deliverables/oferta.md")
        fx.doc(f"{BETA}/data/beta.md")
        # subdirectory rows: an index without a description, a README, none of them, an
        # index with a description, an index that cannot be read
        fx.write(f"{ALFA}/data/kierunek/_index.md", "# Kierunek\n\nIndeks bez opisu.\n")
        fx.doc(f"{ALFA}/data/kierunek/p1.md")
        fx.write(f"{ALFA}/data/research/README.md", "# Research\n\nTekst README.\n")
        fx.doc(f"{ALFA}/data/research/r1.md")
        fx.write(f"{ALFA}/data/output/wynik.md", "# Wynik\n")
        fx.write(f"{ALFA}/data/archive/dane.csv", "a,b\n")
        fx.doc(f"{ALFA}/data/opisany/_index.md", "Opis z indeksu.")
        fx.write(f"{ALFA}/data/zly-katalog/_index.md", "---\nsource: a \"b: c\": d\n---\n# Zły\n")
        self.snapshot = {p: p.read_bytes() for p in fx.root.rglob("*") if p.is_file()}

    def plan(self, *flags, head=None):
        rc, out, err = self.fx.run("describe-plan", "--json", "--head-chars", str(head or self.HEAD), *flags)
        self.assertEqual(rc, 0, err)
        data = json.loads(out)
        items = [i for b in data["batches"] for i in b["items"]]
        return data, items

    def test_plan_holds_what_check_reports_and_the_subdirectory_rows(self):
        data, items = self.plan()
        files = {i["path"] for i in items if i["kind"] == "file"}
        rc, out, _ = self.fx.run("check")
        found = {ln.split("\t")[2] for ln in out.splitlines() if ln.split("\t")[1] == "description"}
        self.assertEqual(files, found)
        self.assertEqual(files, {f"{ALFA}/data/{n}" for n in ("a-krotki.md", "b-dlugi.md", "d-bez-pola.md")}
                         | {f"{ALFA}/deliverables/oferta.md", f"{BETA}/data/beta.md"})
        dirs = {i["path"]: i["target"] for i in items if i["kind"] == "directory"}
        self.assertEqual(dirs, {
            f"{ALFA}/data/kierunek": f"{ALFA}/data/kierunek/_index.md",
            f"{ALFA}/data/research": f"{ALFA}/data/research/README.md",
            f"{ALFA}/data/output": f"{ALFA}/data/output/README.md",
            f"{ALFA}/data/archive": f"{ALFA}/data/archive/README.md",
        })
        # a file item carries no target; a directory item says how many Markdown files lie under it
        self.assertTrue(all("target" not in i for i in items if i["kind"] == "file"))
        self.assertEqual({i["path"].rsplit("/", 1)[-1]: i["md_files"] for i in items if i["kind"] == "directory"},
                         {"kierunek": 2, "research": 2, "output": 1, "archive": 0})

    def test_unreadable_headers_are_listed_apart_and_never_in_a_batch(self):
        data, items = self.plan()
        unreadable = {(u["kind"], u["path"]): u for u in data["unreadable_headers"]}
        self.assertEqual(set(unreadable), {("file", f"{ALFA}/data/e-zly.md"),
                                           ("directory", f"{ALFA}/data/zly-katalog")})
        self.assertEqual(unreadable[("directory", f"{ALFA}/data/zly-katalog")]["target"],
                         f"{ALFA}/data/zly-katalog/_index.md")
        self.assertTrue(all(u["reason"] for u in unreadable.values()))
        batched = {i["path"] for i in items}
        self.assertFalse(batched & {f"{ALFA}/data/e-zly.md", f"{ALFA}/data/zly-katalog"})

    def test_a_file_costs_its_head_plus_the_whole_heading_tree(self):
        _, items = self.plan()
        cost = {i["path"]: i["chars"] for i in items}
        short, long = f"{ALFA}/data/a-krotki.md", f"{ALFA}/data/b-dlugi.md"
        short_size = len(self.fx.read(short).decode())
        self.assertLess(short_size, self.HEAD * 2)
        self.assertEqual(cost[short], min(short_size, self.HEAD) + tree_output_chars(self.fx.root, short))
        self.assertEqual(cost[long], self.HEAD + tree_output_chars(self.fx.root, long))
        # the tree is the whole document's, whatever the head: a lower head moves only the first term
        _, items = self.plan(head=50)
        cost50 = {i["path"]: i["chars"] for i in items}
        self.assertEqual(cost50[long], 50 + tree_output_chars(self.fx.root, long))
        self.assertEqual(cost50[short], min(short_size, 50) + tree_output_chars(self.fx.root, short))

    def test_a_directory_costs_its_markdown_files_up_to_the_head(self):
        _, items = self.plan()
        cost = {i["path"].rsplit("/", 1)[-1]: i["chars"] for i in items if i["kind"] == "directory"}
        size = lambda rel: len(self.fx.read(rel).decode())  # noqa: E731
        self.assertEqual(cost["kierunek"], size(f"{ALFA}/data/kierunek/_index.md") + size(f"{ALFA}/data/kierunek/p1.md"))
        self.assertEqual(cost["research"], size(f"{ALFA}/data/research/README.md") + size(f"{ALFA}/data/research/r1.md"))
        self.assertEqual(cost["output"], size(f"{ALFA}/data/output/wynik.md"))
        self.assertEqual(cost["archive"], 0)
        _, items = self.plan(head=20)
        capped = {i["path"].rsplit("/", 1)[-1]: i["chars"] for i in items if i["kind"] == "directory"}
        self.assertEqual(capped["kierunek"], 20)
        self.assertEqual(capped["output"], 8)

    def test_a_file_that_is_not_utf8_costs_its_head_and_no_tree(self):
        raw = b"\xff\xfe Tekst nie w UTF-8 " * 20
        self.fx.write(f"{ALFA}/data/binarny.md", raw)
        _, items = self.plan()
        cost = {i["path"]: i["chars"] for i in items}
        self.assertEqual(cost[f"{ALFA}/data/binarny.md"], min(len(raw.decode("utf-8", errors="replace")), self.HEAD))

    def test_batches_are_greedy_in_path_order_and_an_item_above_the_budget_goes_alone(self):
        fx = Fixture(self)
        for name in ("f1", "f2", "f3", "z1"):
            fx.write(f"{ALFA}/data/{name}.md", "Krótki tekst bez nagłówków.\n")
        fx.write(f"{ALFA}/data/g-wielki.md", "# Wielki\n\n" + "".join(f"## Sekcja numer {n}\n\ntekst\n\n" for n in range(60)))
        rc, out, err = fx.run("describe-plan", "--json", "--head-chars", "20")
        self.assertEqual(rc, 0, err)
        whole = json.loads(out)
        self.assertEqual(len(whole["batches"]), 1)          # the default budget holds the lot
        self.assertEqual((whole["budget_chars"], whole["head_chars"]), (150000, 20))
        cost = {i["path"].rsplit("/", 1)[-1]: i["chars"] for i in whole["batches"][0]["items"]}
        self.assertEqual(sorted(cost), ["f1.md", "f2.md", "f3.md", "g-wielki.md", "z1.md"])
        budget = cost["f1.md"] + cost["f2.md"]             # two fit exactly: the boundary is inclusive
        self.assertGreater(cost["f3.md"], 0)
        self.assertGreater(cost["g-wielki.md"], budget)

        rc, out, err = fx.run("describe-plan", "--json", "--head-chars", "20", "--budget-chars", str(budget))
        self.assertEqual(rc, 0, err)
        batches = json.loads(out)["batches"]
        names = lambda b: [i["path"].rsplit("/", 1)[-1] for i in b["items"]]  # noqa: E731
        self.assertEqual([names(b) for b in batches], [["f1.md", "f2.md"], ["f3.md"], ["g-wielki.md"], ["z1.md"]])
        self.assertEqual([b["number"] for b in batches], [1, 2, 3, 4])
        self.assertEqual([b["chars"] for b in batches],
                         [budget, cost["f3.md"], cost["g-wielki.md"], cost["z1.md"]])
        rc, out, _ = fx.run("describe-plan", "--head-chars", "20", "--budget-chars", str(budget))
        self.assertIn("pozycja ponad budżet, sama", out)

    def test_a_directory_with_a_generated_index_is_targeted_at_its_readme(self):
        fx = Fixture(self, generated={f"{ALFA}/data/korpus": "indeks generuje cudzy skrypt"})
        fx.write(f"{ALFA}/data/korpus/_index.md", "# Korpus\n\nIndeks.\n")
        fx.write(f"{ALFA}/data/zwykly/_index.md", "# Zwykły\n\nIndeks.\n")
        rc, out, err = fx.run("describe-plan", "--json")
        self.assertEqual(rc, 0, err)
        targets = {i["path"].rsplit("/", 1)[-1]: i["target"].rsplit("/", 1)[-1]
                   for b in json.loads(out)["batches"] for i in b["items"]}
        self.assertEqual(targets, {"korpus": "README.md", "zwykly": "_index.md"})

    def test_entity_narrows_the_plan(self):
        _, items = self.plan("--entity", BETA)
        self.assertEqual([i["path"] for i in items], [f"{BETA}/data/beta.md"])
        data, items = self.plan("--entity", ALFA, "--entity", BETA)
        self.assertEqual(len(items), 9)
        rc, _, err = self.fx.run("describe-plan", "--entity", "context/projects/NIE_MA")
        self.assertEqual(rc, 2)
        self.assertIn("nie jest encją", err)

    def test_invalid_numbers_are_a_usage_error(self):
        for flags in (("--budget-chars", "0"), ("--head-chars", "-1")):
            rc, _, err = self.fx.run("describe-plan", *flags)
            self.assertEqual(rc, 2, flags)
            self.assertIn("--budget-chars", err)

    def test_text_summary_and_nothing_written(self):
        rc, out, _ = self.fx.run("describe-plan", "--head-chars", str(self.HEAD))
        self.assertEqual(rc, 0)
        self.assertIn("nic nie zapisano", out)
        self.assertIn("pozycji do opisania: 9 (pliki 5, podkatalogi 4); partii: 1", out)
        self.assertIn("nagłówki nieczytelne (do poprawy ręcznej, poza partiami): 2", out)
        self.assertIn(f"- `{ALFA}/data/e-zly.md` —", out)
        self.fx.run("describe-plan", "--json")
        self.assertEqual({p: p.read_bytes() for p in self.fx.root.rglob("*") if p.is_file()}, self.snapshot)

    def test_nothing_to_describe(self):
        fx = Fixture(self)
        fx.doc(f"{ALFA}/data/a.md", "Opis.")
        rc, out, _ = fx.run("describe-plan")
        self.assertEqual(rc, 0)
        self.assertIn("brak pozycji do opisania", out)
        rc, out, _ = fx.run("describe-plan", "--json")
        self.assertEqual(json.loads(out)["batches"], [])


def sections_of(report: str) -> dict[str, dict[str, str]]:
    """The lists of a describe-apply report: heading → {path: the rest of the line}."""
    found: dict[str, dict[str, str]] = {}
    current = None
    for line in report.splitlines():
        if line.startswith("## "):
            current = line[3:].split(" (")[0]
            found[current] = {}
        elif current and line.startswith("- `"):
            path, _, rest = line[3:].partition("`")
            found[current][path] = rest.removeprefix(" — ").strip()
    return found


class DescribeApplyTests(unittest.TestCase):
    def setUp(self):
        fx = self.fx = Fixture(self)
        self.out = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.out, True)
        fx.doc(f"{ALFA}/data/a.md", extra="updated: 2026-10-01")
        fx.doc(f"{ALFA}/data/b.md")
        fx.doc(f"{ALFA}/data/c.md", extra="zrodla:\n  - przyjecie:abc\nupdated: 2026-10-01")
        fx.doc(f"{ALFA}/data/ma-opis.md", "Stary opis.")
        fx.doc(f"{ALFA}/data/w-toku.md")
        fx.write(f"{ALFA}/data/zly.md", "---\nsource: Gmail \"ODP: x\": y\n---\n# Zły\n")
        fx.doc(f"{ALFA}/deliverables/oferta.md")
        fx.doc(f"{ALFA}/notatki.md")
        fx.doc(f"{ALFA}/data/_szablon.md")
        fx.write(f"{ALFA}/data/kierunek/_index.md", "# Kierunek\n\nIndeks.\n")
        fx.doc(f"{ALFA}/data/kierunek/p1.md")
        fx.write(f"{ALFA}/data/research/README.md", "# Research\n\nTekst README.\n")
        fx.doc(f"{ALFA}/data/research/r1.md")
        fx.write(f"{ALFA}/data/output/wynik.md", "# Wynik\n")
        fx.doc(f"{ALFA}/data/opisany/_index.md", "Opis z indeksu.")
        fx.doc(f"{BETA}/data/beta.md")
        for n in range(5):
            fx.doc(f"{ALFA}/data/spec-{n}.md")
        fx.init_git()
        fx.doc(f"{ALFA}/data/w-toku.md", extra="updated: 2026-10-02")   # another chat's work in progress
        self.snapshot = {p: p.read_bytes() for p in fx.root.rglob("*") if p.is_file()}

    def apply(self, entries, *flags, name="wynik.json"):
        path = self.out / name
        path.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
        return self.fx.run("describe-apply", str(path), *flags)

    def header(self, rel):
        return H.read_header(self.fx.root / rel)

    def test_files_get_one_line_and_everything_else_stays_byte_for_byte(self):
        before = {n: self.fx.read(f"{ALFA}/data/{n}.md") for n in ("a", "b", "c")}
        rc, out, err = self.apply([
            {"path": f"{ALFA}/data/a.md", "description": "Opis pliku A."},
            {"file": f"{ALFA}/data/b.md", "description": "Opis pliku B, podany kluczem `file`."},
            {"path": str(self.fx.root / ALFA / "data/c.md"), "description": "Opis pliku C: ścieżka bezwzględna."},
            {"path": f"./{ALFA}/deliverables/oferta.md", "description": "Oferta."},
        ])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.fx.read(f"{ALFA}/data/a.md"), b"---\ndescription: Opis pliku A.\n" + before["a"][4:])
        self.assertEqual(self.fx.read(f"{ALFA}/data/b.md"),
                         b"---\ndescription: Opis pliku B, podany kluczem `file`.\n---\n\n" + before["b"])
        c = self.header(f"{ALFA}/data/c.md")
        self.assertEqual(c.description, "Opis pliku C: ścieżka bezwzględna.")
        self.assertEqual(c.data["zrodla"], ["przyjecie:abc"])
        self.assertEqual(c.data["updated"].isoformat(), "2026-10-01")
        self.assertEqual(self.header(f"{ALFA}/deliverables/oferta.md").description, "Oferta.")
        report = sections_of(out)
        self.assertEqual(len(report["Zapisane"]), 4)
        self.assertIn("- zapisane: 4 (pliki 4, podkatalogi 0)", out)

    def test_subdirectory_descriptions_go_where_the_generator_reads_them(self):
        kierunek_before = self.fx.read(f"{ALFA}/data/kierunek/_index.md")
        rc, out, err = self.apply([
            {"path": f"{ALFA}/data/kierunek/", "description": "Kierunek badań, z indeksu."},
            {"path": f"{ALFA}/data/research", "description": "Badania, z README."},
            {"path": f"{ALFA}/data/output", "description": "Wyniki: podkatalog bez indeksu i README."},
        ])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.fx.read(f"{ALFA}/data/kierunek/_index.md"),
                         b"---\ndescription: Kierunek bada\xc5\x84, z indeksu.\n---\n\n" + kierunek_before)
        self.assertEqual(self.header(f"{ALFA}/data/research/README.md").description, "Badania, z README.")
        self.assertEqual(self.fx.read(f"{ALFA}/data/output/README.md"),
                         "---\ndescription: \"Wyniki: podkatalog bez indeksu i README.\"\n---\n".encode())
        self.assertEqual(self.fx.read(f"{ALFA}/data/research/r1.md"), self.snapshot[self.fx.root / ALFA / "data/research/r1.md"])
        self.assertIn("- zapisane: 3 (pliki 0, podkatalogi 3)", out)
        written = sections_of(out)["Zapisane"]
        self.assertIn(f"`{ALFA}/data/output/README.md` (new-readme)", written[f"{ALFA}/data/output"])
        rules = self.fx.rules()
        tree = C.WorkTree(rules.root)
        rows = C.describe(tree, rules, C.listing(tree, rules, f"{ALFA}/data"))
        described = {r.name: r.description for r in rows if r.kind == "dir"}
        self.assertEqual(described["kierunek/"], "Kierunek badań, z indeksu.")
        self.assertEqual(described["output/"], "Wyniki: podkatalog bez indeksu i README.")

    def test_a_written_description_satisfies_the_check_and_reaches_the_catalog(self):
        self.apply([{"path": f"{ALFA}/data/a.md", "description": "Plik A po fali."}])
        rc, out, _ = self.fx.run("check")
        self.assertNotIn(f"{ALFA}/data/a.md", out)
        self.fx.write(f"{ALFA}/catalog.md", MARKED)
        self.fx.run("generate", "--entity", ALFA)
        self.assertIn("- [`a.md`](data/a.md) — Plik A po fali.", self.fx.read(f"{ALFA}/catalog.md").decode())

    def test_invalid_descriptions_are_refused_with_the_reason(self):
        paths = {n: f"{ALFA}/data/{n}.md" for n in ("a", "b", "c")}
        rc, out, err = self.apply([
            {"path": paths["a"], "description": "   "},
            {"path": paths["b"], "description": "Zobacz [inny plik](inny.md) po szczegóły."},
            {"path": paths["c"]},
            "to nie jest pozycja",
            {"description": "Pozycja bez ścieżki."},
        ])
        self.assertEqual(rc, 0, err)
        rejected = sections_of(out)["Odrzucone"]
        self.assertIn("opis pusty", rejected[paths["a"]])
        self.assertIn("odnośnik Markdown", rejected[paths["b"]])
        self.assertIn("opis nie jest tekstem", rejected[paths["c"]])
        self.assertEqual(len(rejected), 5)
        self.assertIn("- odrzucone: 5", out)
        for p in self.fx.root.rglob("*"):
            if p.is_file():
                self.assertEqual(p.read_bytes(), self.snapshot[p], p)

    def test_white_space_is_glued_into_one_line(self):
        rc, out, err = self.apply([{"path": f"{ALFA}/data/a.md", "description": "Pierwsze zdanie.\n   Drugie\tzdanie.  "}])
        self.assertEqual(self.header(f"{ALFA}/data/a.md").description, "Pierwsze zdanie. Drugie zdanie.")
        raw = self.fx.read(f"{ALFA}/data/a.md").decode()
        self.assertEqual(raw.splitlines()[1], "description: Pierwsze zdanie. Drugie zdanie.")

    def test_special_characters_round_trip(self):
        texts = ("Opis: z dwukropkiem", "Opis # z kratką", "2026-10-11", "- z myślnikiem", "\"w cudzysłowie\"")
        for n, text in enumerate(texts):
            with self.subTest(text=text):
                rc, out, err = self.apply([{"path": f"{ALFA}/data/spec-{n}.md", "description": text}])
                self.assertIn("- zapisane: 1", out)
                self.assertEqual(self.header(f"{ALFA}/data/spec-{n}.md").description, text)

    def test_a_row_past_the_linters_limit_is_refused(self):
        fx = self.fx
        fx.write("tools/context-lint/config.yaml",
                 yaml.safe_dump({**LINT_CONFIG, "thresholds": {"catalog_row_max_chars": 160}}))
        long_text = "Bardzo długi opis. " * 12
        rc, out, err = self.apply([
            {"path": f"{ALFA}/data/a.md", "description": long_text},
            {"path": f"{ALFA}/data/research", "description": long_text},
            {"path": f"{ALFA}/data/b.md", "description": "Krótki opis mieści się w progu."},
        ])
        self.assertEqual(rc, 0, err)
        rejected = sections_of(out)["Odrzucone"]
        self.assertEqual(set(rejected), {f"{ALFA}/data/a.md", f"{ALFA}/data/research"})
        for reason in rejected.values():
            self.assertIn("próg to 160", reason)
        self.assertEqual(self.header(f"{ALFA}/data/b.md").description, "Krótki opis mieści się w progu.")
        self.assertIsNone(self.header(f"{ALFA}/data/a.md").description)
        self.assertEqual(self.fx.read(f"{ALFA}/data/research/README.md"),
                         self.snapshot[self.fx.root / ALFA / "data/research/README.md"])

    def test_paths_outside_the_scope_are_refused(self):
        rc, out, err = self.apply([
            {"path": f"{ALFA}/notatki.md", "description": "Poza listowanymi katalogami."},
            {"path": f"{ALFA}/data/_szablon.md", "description": "Plik zaczynający się od podkreślenia."},
            {"path": f"{ALFA}/data/kierunek/p1.md", "description": "Plik pod wierszem katalogu."},
            {"path": f"{ALFA}/data/kierunek/_index.md", "description": "Sam indeks podkatalogu."},
            {"path": f"{ALFA}/data", "description": "Sam katalog sekcji."},
            {"path": f"{ALFA}/status.md", "description": "Plik strukturalny."},
            {"path": f"{ALFA}/data/nie-ma-go.md", "description": "Plik nie istnieje."},
            {"path": "../poza.md", "description": "Ścieżka wychodzi z repozytorium."},
            {"path": "/etc/hosts", "description": "Ścieżka bezwzględna spoza repozytorium."},
        ])
        rejected = sections_of(out)["Odrzucone"]
        self.assertEqual(len(rejected), 9, rejected)
        for path in (f"{ALFA}/notatki.md", f"{ALFA}/data/_szablon.md", f"{ALFA}/data/kierunek/p1.md",
                     f"{ALFA}/data/kierunek/_index.md", f"{ALFA}/data", f"{ALFA}/status.md"):
            self.assertIn("spoza zakresu", rejected[path], path)
        self.assertIn("nie wskazuje istniejącego", rejected[f"{ALFA}/data/nie-ma-go.md"])
        self.assertIn("poza repozytorium", rejected["../poza.md"])
        self.assertIn("poza repozytorium", rejected["/etc/hosts"])
        for p in self.fx.root.rglob("*"):
            if p.is_file():
                self.assertEqual(p.read_bytes(), self.snapshot[p], p)

    def test_a_subtree_exempt_from_the_requirement_is_out_of_scope(self):
        fx = Fixture(self, exclude={f"{BETA}/data/maszynowe": "Rekordy przebiegów maszynowych."})
        fx.doc(f"{BETA}/data/maszynowe/run-1.md")
        path = self.out / "w.json"
        path.write_text(json.dumps([{"path": f"{BETA}/data/maszynowe/run-1.md", "description": "Przebieg."}]), encoding="utf-8")
        rc, out, _ = fx.run("describe-apply", str(path))
        self.assertIn("wyłączone z wymogu", sections_of(out)["Odrzucone"][f"{BETA}/data/maszynowe/run-1.md"])
        self.assertEqual(fx.read(f"{BETA}/data/maszynowe/run-1.md"), "Treść.\n".encode())

    def test_a_file_with_a_description_is_left_as_it_is(self):
        rc, out, err = self.apply([
            {"path": f"{ALFA}/data/ma-opis.md", "description": "Nowy opis, którego nie będzie."},
            {"path": f"{ALFA}/data/opisany", "description": "Podkatalog z opisem w indeksie."},
        ])
        skipped = sections_of(out)["Pominięte"]
        self.assertEqual(set(skipped), {f"{ALFA}/data/ma-opis.md", f"{ALFA}/data/opisany"})
        self.assertTrue(all("ma już niepusty opis" in r for r in skipped.values()))
        self.assertIn("- zapisane: 0", out)
        self.assertEqual(self.header(f"{ALFA}/data/ma-opis.md").description, "Stary opis.")

    def test_a_file_with_uncommitted_changes_waits(self):
        rc, out, err = self.apply([
            {"path": f"{ALFA}/data/w-toku.md", "description": "Opis pliku, który ktoś właśnie zmienia."},
            {"path": f"{ALFA}/data/a.md", "description": "Opis pliku A."},
        ])
        skipped = sections_of(out)["Pominięte"]
        self.assertIn("niezacommitowane", skipped[f"{ALFA}/data/w-toku.md"])
        self.assertEqual(self.fx.read(f"{ALFA}/data/w-toku.md"), self.snapshot[self.fx.root / ALFA / "data/w-toku.md"])
        self.assertEqual(self.header(f"{ALFA}/data/a.md").description, "Opis pliku A.")

    def test_a_subdirectory_whose_file_is_uncommitted_waits_and_so_does_a_deleted_readme(self):
        fx = self.fx
        fx.write(f"{ALFA}/data/kierunek/_index.md", "# Kierunek\n\nZmiana innego czatu.\n")
        (fx.root / ALFA / "data/research/README.md").unlink()
        rc, out, err = self.apply([
            {"path": f"{ALFA}/data/kierunek", "description": "Kierunek."},
            {"path": f"{ALFA}/data/research", "description": "Badania."},
            {"path": f"{ALFA}/data/output", "description": "Wyniki."},
        ])
        skipped = sections_of(out)["Pominięte"]
        self.assertEqual(set(skipped), {f"{ALFA}/data/kierunek", f"{ALFA}/data/research"})
        self.assertEqual(fx.read(f"{ALFA}/data/kierunek/_index.md"), b"# Kierunek\n\nZmiana innego czatu.\n")
        self.assertFalse((fx.root / ALFA / "data/research/README.md").exists())
        self.assertTrue((fx.root / ALFA / "data/output/README.md").exists())

    def test_a_generated_index_is_not_written_into(self):
        fx = Fixture(self, generated={f"{ALFA}/data/korpus": "indeks generuje cudzy skrypt"})
        fx.write(f"{ALFA}/data/korpus/_index.md", "# Korpus\n\nIndeks.\n")
        path = self.out / "korpus.json"
        path.write_text(json.dumps([{"path": f"{ALFA}/data/korpus", "description": "Korpus z cudzym indeksem."}]), encoding="utf-8")
        rc, out, err = fx.run("describe-apply", str(path))
        self.assertEqual(rc, 0, err)
        self.assertEqual(fx.read(f"{ALFA}/data/korpus/_index.md"), "# Korpus\n\nIndeks.\n".encode())
        self.assertEqual(fx.read(f"{ALFA}/data/korpus/README.md"),
                         b"---\ndescription: Korpus z cudzym indeksem.\n---\n")

    def test_an_unreadable_header_is_refused(self):
        rc, out, err = self.apply([{"path": f"{ALFA}/data/zly.md", "description": "Plik z zepsutym nagłówkiem."}])
        self.assertIn("nieczytelny", sections_of(out)["Odrzucone"][f"{ALFA}/data/zly.md"])
        self.assertEqual(self.fx.read(f"{ALFA}/data/zly.md"), self.snapshot[self.fx.root / ALFA / "data/zly.md"])

    def test_a_repeated_path_counts_once(self):
        rc, out, err = self.apply([
            {"path": f"{ALFA}/data/a.md", "description": "Pierwszy opis."},
            {"path": f"./{ALFA}/data/a.md", "description": "Drugi opis."},
            {"path": f"{ALFA}/data/output", "description": "Katalog."},
            {"path": f"{ALFA}/data/output/", "description": "Ten sam katalog z ukośnikiem."},
        ])
        self.assertEqual(self.header(f"{ALFA}/data/a.md").description, "Pierwszy opis.")
        rejected = sections_of(out)["Odrzucone"]
        self.assertEqual(set(rejected), {f"{ALFA}/data/a.md", f"{ALFA}/data/output"})
        self.assertTrue(all("powtórzona" in r for r in rejected.values()))

    def test_dry_run_validates_and_writes_nothing_and_the_real_run_agrees(self):
        entries = [
            {"path": f"{ALFA}/data/a.md", "description": "Opis A."},
            {"path": f"{ALFA}/data/output", "description": "Wyniki."},
            {"path": f"{ALFA}/data/b.md", "description": "[link](x)"},
            {"path": f"{ALFA}/data/ma-opis.md", "description": "Nowy."},
        ]
        rc, dry, err = self.apply(entries, "--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertIn("przebieg próbny, nic nie zapisano", dry)
        self.assertIn("- do zapisu: 2 (pliki 1, podkatalogi 1)", dry)
        self.assertIn("## Do zapisu (2)", dry)
        self.assertIn("- pominięte: 1", dry)
        self.assertIn("- odrzucone: 1", dry)
        self.assertEqual({p: p.read_bytes() for p in self.fx.root.rglob("*") if p.is_file()}, self.snapshot)
        rc, real, err = self.apply(entries)
        self.assertIn("- zapisane: 2 (pliki 1, podkatalogi 1)", real)
        self.assertEqual(sections_of(dry)["Do zapisu"], sections_of(real)["Zapisane"])
        self.assertEqual(sections_of(dry)["Odrzucone"], sections_of(real)["Odrzucone"])

    def test_a_second_run_changes_nothing(self):
        entries = [
            {"path": f"{ALFA}/data/a.md", "description": "Opis A."},
            {"path": f"{ALFA}/data/output", "description": "Wyniki."},
        ]
        self.apply(entries)
        after_first = {p: p.read_bytes() for p in self.fx.root.rglob("*") if p.is_file()}
        rc, out, err = self.apply(entries)
        self.assertIn("- zapisane: 0", out)
        self.assertIn("- pominięte: 2", out)
        self.assertEqual({p: p.read_bytes() for p in self.fx.root.rglob("*") if p.is_file()}, after_first)

    def test_a_result_file_can_be_a_mapping_holding_one_list_and_several_files_are_read(self):
        rc, out, err = self.apply({"opisy": [{"path": f"{ALFA}/data/a.md", "description": "Opis A."}]})
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.header(f"{ALFA}/data/a.md").description, "Opis A.")
        one = self.out / "jeden.json"
        two = self.out / "dwa.json"
        one.write_text(json.dumps([{"path": f"{ALFA}/data/b.md", "description": "Opis B."}]), encoding="utf-8")
        two.write_text(json.dumps([{"path": f"{ALFA}/data/c.md", "description": "Opis C."}]), encoding="utf-8")
        rc, out, err = self.fx.run("describe-apply", str(one), str(two))
        self.assertIn("- zapisane: 2", out)

    def test_unusable_results_are_a_usage_error(self):
        rc, _, err = self.fx.run("describe-apply", str(self.out / "nie-ma.json"))
        self.assertEqual(rc, 2)
        self.assertIn("nie daje się wczytać", err)
        broken = self.out / "zepsuty.json"
        broken.write_text("{nie json", encoding="utf-8")
        self.assertEqual(self.fx.run("describe-apply", str(broken))[0], 2)
        for text in ('"tekst"', '{"a": 1}', '{"a": [], "b": []}'):
            with self.subTest(text=text):
                broken.write_text(text, encoding="utf-8")
                rc, _, err = self.fx.run("describe-apply", str(broken))
                self.assertEqual(rc, 2)
                self.assertIn("nie jest listą opisów", err)
        self.assertEqual({p: p.read_bytes() for p in self.fx.root.rglob("*") if p.is_file()}, self.snapshot)

    def test_outside_a_git_repository_nothing_waits(self):
        fx = Fixture(self)
        fx.doc(f"{ALFA}/data/a.md")
        path = self.out / "bez-gita.json"
        path.write_text(json.dumps([{"path": f"{ALFA}/data/a.md", "description": "Opis A."}]), encoding="utf-8")
        rc, out, err = fx.run("describe-apply", str(path))
        self.assertIn("- zapisane: 1", out)


# =========================================================================================
# a catalog over its size: subdirectories folded into one row
# =========================================================================================

FOLD_CATALOG = "# ALFA\n\nMapa.\n\n<!-- AUTO-CATALOG:START data -->\n<!-- AUTO-CATALOG:END -->\n"
LONG = "Opis pliku, który ma kilkadziesiąt znaków, żeby folder ważył w katalogu"


def size_limits(fx: Fixture, limit: int, size_kind: str | None = "catalog") -> None:
    """The linter's size limits in the fixture (`file_size:`), a kind `catalog` of `limit` bytes,
    and this tool's `size_kind` naming it — the same wiring as the repository's."""
    fx.write("tools/context-lint/config.yaml",
             yaml.safe_dump(dict(LINT_CONFIG, file_size="tools/context-lint/file_size.yaml")))
    fx.write("tools/context-lint/file_size.yaml", yaml.safe_dump({
        "warn_at": 0.9, "clean_to": 0.7,
        "kinds": [{"id": "status", "files": ["**/status.md"], "max": 7, "reason": "r", "cleanup": "c"},
                  {"id": "catalog", "files": ["**/catalog.md"], "max": limit, "reason": "r", "cleanup": "c"}]}))
    cfg = yaml.safe_load(fx.read("tools/catalog/config.yaml"))
    cfg.pop("size_kind", None)
    if size_kind:
        cfg["size_kind"] = size_kind
    fx.write("tools/catalog/config.yaml", yaml.safe_dump(cfg, allow_unicode=True))


class FoldTests(unittest.TestCase):
    """Past `warn_at` of its size limit a catalog's sections fold subdirectories — one row each,
    most bytes saved first — down to `clean_to`; below it the catalog is what it always was."""

    def setUp(self):
        fx = self.fx = Fixture(self)
        fx.write(f"{ALFA}/catalog.md", FOLD_CATALOG)
        fx.doc(f"{ALFA}/data/korzen.md", "Plik w samym katalogu sekcji.")
        for n in range(6):
            fx.doc(f"{ALFA}/data/duzy/plik-{n}.md", f"{LONG} {n}.")
        fx.doc(f"{ALFA}/data/duzy/kierunek/_index.md", "Kierunek wewnątrz dużego folderu.")
        fx.doc(f"{ALFA}/data/duzy/kierunek/p.md", "Plik kierunku.")
        for n in range(3):
            fx.doc(f"{ALFA}/data/sredni/plik-{n}.md", f"{LONG} {n}.")
        fx.doc(f"{ALFA}/data/maly/x.md", "Krótki plik w małym folderze.")
        fx.doc(f"{ALFA}/data/maly/README.md", "Mały folder.")

    def build(self, rules=None):
        rules = rules or self.fx.rules()
        repo = C.Repo.load(rules)
        return C.build(self.fx.read(f"{ALFA}/catalog.md"), ALFA, C.WorkTree(rules.root), rules, repo.nested)

    def full(self) -> tuple[int, dict[str, int]]:
        """The catalog's size with nothing folded, and what each subdirectory would save."""
        size_limits(self.fx, 10 ** 9)
        _, _, fold = self.build()
        rules = self.fx.rules()
        tree = C.WorkTree(rules.root)
        rows = C.describe(tree, rules, C.listing(tree, rules, f"{ALFA}/data"))
        region = C.Region(0, 0, "data", 1)
        saved = {rel: s for s, rel, _, _ in C.fold_candidates(tree, rules, ALFA, [(region, "\n", rows)])}
        return fold.full_bytes, saved

    def test_below_warn_at_the_catalog_is_byte_for_byte_what_it_was(self):
        full, _ = self.full()
        size_limits(self.fx, int(full / 0.9) + 1)                 # just under warn_at
        folded_rules = self.fx.rules()
        new, _, fold = self.build(folded_rules)
        plain, _, _ = self.build(dataclasses.replace(folded_rules, size_kind=None))
        self.assertEqual(new, plain)
        self.assertEqual(fold.dirs, ())
        self.assertEqual(fold.bytes, fold.full_bytes)

    def test_above_warn_at_the_largest_subdirectory_folds_and_no_more_than_clean_to_needs(self):
        full, saved = self.full()
        self.assertEqual(max(saved, key=saved.get), f"{ALFA}/data/duzy")
        limit = int((full - saved[f"{ALFA}/data/duzy"]) / 0.7) + 1   # folding `duzy` alone reaches clean_to
        self.assertTrue(full > limit * 0.9)
        size_limits(self.fx, limit)
        rc, out, err = self.fx.run("generate", "--entity", ALFA)
        self.assertEqual(rc, 0, err)
        text = self.fx.read(f"{ALFA}/catalog.md").decode()
        rows = region(text, "data")
        self.assertIn("- [`duzy/`](data/duzy/)", rows)
        self.assertFalse([r for r in rows if "data/duzy/" in r and r != "- [`duzy/`](data/duzy/)"])
        self.assertIn(f"- [`sredni/plik-0.md`](data/sredni/plik-0.md) — {LONG} 0.", rows)
        self.assertEqual(rows, sorted(rows, key=lambda r: r.split("`")[1]))
        self.assertLessEqual(C.git_size(text.encode()), int(limit * 0.7))
        self.assertIn("zwinięte podkatalogi 1", out)
        self.assertNotIn("nie schodzi", out)
        self.assertEqual(outside(text), outside(FOLD_CATALOG))

    def test_folding_is_decided_on_the_full_catalog_so_it_does_not_flip_back(self):
        full, saved = self.full()
        size_limits(self.fx, int((full - saved[f"{ALFA}/data/duzy"]) / 0.7) + 1)
        self.fx.run("generate", "--entity", ALFA)
        first = self.fx.read(f"{ALFA}/catalog.md")
        # The folded catalog is far below warn_at; the next run still folds, because it measures
        # the catalog with nothing folded — and gives the same bytes.
        rc, out, _ = self.fx.run("generate", "--entity", ALFA)
        self.assertIn("bez zmian 1", out)
        self.assertEqual(self.fx.read(f"{ALFA}/catalog.md"), first)
        self.assertEqual(self.build()[0], first)
        self.fx.write(f"{ALFA}/catalog.md", FOLD_CATALOG)
        self.assertEqual(self.build()[0], first)

    def test_short_of_clean_to_every_subdirectory_folds_and_the_run_says_so(self):
        size_limits(self.fx, 100)
        rc, out, err = self.fx.run("generate", "--entity", ALFA)
        self.assertEqual(rc, 0, err)
        rows = region(self.fx.read(f"{ALFA}/catalog.md").decode(), "data")
        self.assertEqual(rows, [
            "- [`duzy/`](data/duzy/)",
            "- [`korzen.md`](data/korzen.md) — Plik w samym katalogu sekcji.",
            "- [`maly/`](data/maly/) — Mały folder.",       # the row's description comes from README.md
            "- [`sredni/`](data/sredni/)",                  # no source of a description: none, as any subdirectory row
        ])
        self.assertIn("zwinięte podkatalogi 3", out)
        self.assertIn("nie schodzi do 70 B", out)
        _, _, fold = self.build()
        self.assertTrue(fold.short)
        self.assertEqual(fold.dirs, (f"{ALFA}/data/duzy", f"{ALFA}/data/maly", f"{ALFA}/data/sredni"))

    def test_files_in_a_folded_subdirectory_stay_in_the_scope_of_every_check(self):
        size_limits(self.fx, 100)
        self.fx.doc(f"{ALFA}/data/duzy/bez-opisu.md")
        self.fx.run("generate", "--entity", ALFA)
        rules = self.fx.rules()
        scope = {r.rel for r in C.scope_files(C.WorkTree(rules.root), rules, C.Repo.load(rules), ALFA)}
        self.assertIn(f"{ALFA}/data/duzy/plik-0.md", scope)
        self.assertIn(f"{ALFA}/data/sredni/plik-2.md", scope)
        self.assertNotIn(f"{ALFA}/data/duzy/kierunek/p.md", scope)   # a self-indexing subtree, as before
        rc, out, _ = self.fx.run("check")
        self.assertEqual(rc, 1)
        self.assertIn(f"{ALFA}/data/duzy/bez-opisu.md", out)

    def test_without_size_kind_nothing_ever_folds(self):
        size_limits(self.fx, 100, size_kind=None)
        _, _, fold = self.build()
        self.assertEqual(fold.dirs, ())
        self.assertIsNone(fold.limit)
        self.assertIsNone(fold.problem)

    def test_a_kind_the_size_limits_lack_folds_nothing_and_is_said_once(self):
        size_limits(self.fx, 100, size_kind="nie-ma-takiego")
        self.fx.write(f"{BETA}/catalog.md", FOLD_CATALOG)
        self.fx.doc(f"{BETA}/data/a.md", "Plik A.")
        rc, out, err = self.fx.run("generate", "--all")
        self.assertEqual(rc, 0)
        self.assertEqual(err.count("podkatalogi nie są zwijane"), 1)
        self.assertIn("nie-ma-takiego", err)
        self.assertIn("- [`duzy/plik-0.md`]", self.fx.read(f"{ALFA}/catalog.md").decode())

    def test_size_kind_must_be_a_name(self):
        cfg = yaml.safe_load(self.fx.read("tools/catalog/config.yaml"))
        cfg["size_kind"] = 50000
        self.fx.write("tools/catalog/config.yaml", yaml.safe_dump(cfg))
        with self.assertRaises(C.ConfigError):
            self.fx.rules()

    def test_size_is_counted_as_git_stores_the_file(self):
        self.assertEqual(C.git_size(b"a\r\nb\n"), 4)

    def test_verify_from_the_commit_agrees_with_a_folded_catalog(self):
        size_limits(self.fx, 100)
        self.fx.run("generate", "--entity", ALFA)
        self.fx.init_git()
        proc = self.fx.run_process("verify")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    @unittest.skip("(b) sprawdza konfigurację katalogu naszego repozytorium (`size_kind`); tu konfiguracja jest startowa, bez tego klucza")
    def test_the_repository_wires_the_kind_that_limits_catalogs(self):
        """`size_kind` of this repository names a kind of its size limits whose files take every
        entity catalog — the linter's own pattern matching says so, not a copy of it."""
        rules = C.load_rules(REPO)
        limit, problem = C.size_limit(rules)
        self.assertIsNone(problem)
        spec = importlib.util.spec_from_file_location("catalog_test_lint", REPO / "tools" / "context-lint" / "lint.py")
        lint = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = lint
        spec.loader.exec_module(lint)
        settings = yaml.safe_load(rules.file_size_path.read_text(encoding="utf-8"))
        kind = next(k for k in settings["kinds"] if k["id"] == rules.size_kind)
        self.assertEqual(kind["max"], limit.limit)
        for catalog_path in ("departments/SPRZEDAZ/catalog.md", "company/catalog.md",
                             "departments/PRODUCT/projects/PRODUCT_RND/catalog.md"):
            claims = [k["id"] for k in settings["kinds"]
                      if lint._glob_matcher(k["files"])(catalog_path) and not lint._glob_matcher(k.get("exclude"))(catalog_path)]
            self.assertEqual(claims[:1], [rules.size_kind], catalog_path)


if __name__ == "__main__":
    unittest.main()
