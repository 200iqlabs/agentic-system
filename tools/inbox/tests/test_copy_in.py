"""Tests of tools/inbox/copy_in.py — a folder of the person's computer copied into the inbox without its secrets.

Run: tools/py -m unittest discover -s tools/inbox/tests -p "test_copy_in.py" -v

Each test builds a throwaway repository root (the sandbox of test_inbox.py) and, beside it, a made-up folder
standing for the person's old files — offers, notes, a password store, keys, a `.env`, dependencies. Nothing on
the station's disk outside the test's temporary folder is read.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_inbox import NO_WINDOW, Sandbox  # noqa: E402

SCRIPT = HERE.parent / "copy_in.py"
PRIVATE_KEY = "-----BEGIN OPENSSH " + "PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAA\n-----END OPENSSH " + "PRIVATE KEY-----\n"  # glued at run time
AI_KEY = "sk-" + "ant-api03-abcdefghijklmnopqrstuvwxyz0123456789"   # glued at run time, as above


class CopyIn(Sandbox):
    def setUp(self):
        super().setUp()
        (self.root / ".gitignore").write_text("/inbox/*\n!/inbox/README.md\n", encoding="utf-8")
        self.old = self.tmp / "stary system"
        self.put("Oferty/Oferta dla Kowalskiego — wiosna.md", "# Oferta\nCena: 1200 sztuk\n")
        self.put("Oferty/oferta.pdf", b"%PDF-1.7\x00\x00binary password=abcdefghijklmnopqrstuvwx")
        self.put("Procesy/jak sprzedajemy.md", "Najpierw rozmowa, potem oferta.\n")
        self.put("persona.md", "Kim jestem: handlowiec.\n")
        # secrets by name
        self.put(".env", "OPENAI_API_KEY=x\n")
        self.put("config/.env.production", "X=1\n")
        self.put("klucze/id_ed25519", "key\n")
        self.put("Hasła.kdbx", b"\x03\xd9\xa2\x9a")
        self.put("eksport/passwords.csv", "url,login,password\n")
        self.put("gcp/service-account-prod.json", "{}\n")
        # secrets by content
        self.put("notatki/serwer.md", "Dostęp do serwera:\n" + PRIVATE_KEY)
        self.put("notatki/integracja.md", f"Klucz do API: {AI_KEY}\n")
        # whole folders of secrets, tools and the hidden
        self.put(".ssh/config", "Host x\n")
        self.put(".aws/credentials", "[default]\n")
        self.put("aplikacja/node_modules/pkg/index.js", "x\n")
        self.put("aplikacja/.git/HEAD", "ref: refs/heads/main\n")
        self.put("aplikacja/__pycache__/m.cpython-312.pyc", b"\x00")
        self.put("~$Oferta.docx", b"owner")
        self.put(".DS_Store", b"\x00")

    def put(self, rel: str, content: bytes | str) -> Path:
        path = self.old / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
        return path

    def run_copy_in(self, *args: str) -> subprocess.CompletedProcess:
        done = subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), *args], capture_output=True,
                              env=self.env(), timeout=300, **NO_WINDOW)
        return subprocess.CompletedProcess(done.args, done.returncode, done.stdout.decode("utf-8", "replace"),
                                           done.stderr.decode("utf-8", "replace"))

    def scanned(self, folder: Path | None = None) -> dict:
        proc = self.run_copy_in("scan", str(folder or self.old), "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def by_class(self, data: dict) -> dict[str, set[str]]:
        out: dict[str, set[str]] = {}
        for row in data["left_out"]:
            out.setdefault(row["class"], set()).add(row["path"])
        out["copy"] = {row["path"] for row in data["copy"]}
        return out


class Scan(CopyIn):
    def test_knowledge_is_copied_and_secrets_tools_and_hidden_files_stay_out(self):
        found = self.by_class(self.scanned())
        self.assertEqual(found["copy"], {"Oferty/Oferta dla Kowalskiego — wiosna.md", "Oferty/oferta.pdf",
                                         "Procesy/jak sprzedajemy.md", "persona.md"})
        self.assertEqual(found["secret"], {".env", "config/.env.production", "klucze/id_ed25519", "Hasła.kdbx",
                                           "eksport/passwords.csv", "gcp/service-account-prod.json",
                                           "notatki/serwer.md", "notatki/integracja.md", ".ssh", ".aws"})
        self.assertEqual(found["technical"], {"aplikacja/node_modules", "aplikacja/.git", "aplikacja/__pycache__",
                                              "~$Oferta.docx"})
        self.assertEqual(found["hidden"], {".DS_Store"})

    def test_a_secret_is_named_with_its_rule_never_with_what_it_holds(self):
        proc = self.run_copy_in("scan", str(self.old))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("notatki/serwer.md  [private key]", proc.stdout)
        self.assertIn("notatki/integracja.md  [API key of an AI provider]", proc.stdout)
        for text in (AI_KEY, "b3BlbnNzaC1rZXktdjEAAAAA", "OPENAI_API_KEY", "1200 sztuk"):
            self.assertNotIn(text, proc.stdout)

    def test_a_large_file_is_named_and_left_out(self):
        big = self.put("nagrania/spotkanie.txt", b"")
        with open(big, "r+b") as fh:
            fh.truncate(10 * 1024 * 1024 + 1)
        found = self.by_class(self.scanned())
        self.assertEqual(found["large"], {"nagrania/spotkanie.txt"})

    def test_a_folder_inside_the_repository_is_refused(self):
        (self.root / "dzial").mkdir()
        proc = self.run_copy_in("scan", str(self.root / "dzial"))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("inside this repository", proc.stderr)

    def test_the_repository_inside_the_folder_is_left_out_whole(self):
        found = self.by_class(self.scanned(self.tmp))
        self.assertIn("repo", found["repository"])
        self.assertFalse(any(p.startswith("repo/") for p in found["copy"]), found["copy"])

    def test_what_the_person_leaves_out_stays_out(self):
        self.put("Prywatne/list do mamy.md", "x\n")
        proc = self.run_copy_in("scan", str(self.old), "--skip", "Prywatne", "--skip", "Procesy\\jak sprzedajemy.md",
                                "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        found = self.by_class(json.loads(proc.stdout))
        self.assertEqual(found["person"], {"Prywatne", "Procesy/jak sprzedajemy.md"})
        self.assertNotIn("Prywatne/list do mamy.md", found["copy"])
        proc = self.run_copy_in("scan", str(self.old), "--skip", str(self.tmp))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("not inside", proc.stderr)

    def test_what_cannot_be_read_is_named_and_never_copied_unchecked(self):
        # A folder the system will not let the app list (macOS privacy settings) and a file it will not let it open:
        # os.walk would skip the first in silence, and the second must not be copied without its secret check.
        sys.path.insert(0, str(SCRIPT.parent))
        import copy_in as C  # noqa: E402
        real_walk, real_open = os.walk, open
        locked_dir, locked_file = self.old / "Procesy", self.old / "persona.md"

        def walk(top, onerror=None, followlinks=False):
            for dirpath, dirnames, filenames in real_walk(top, followlinks=followlinks):
                if Path(dirpath) == locked_dir:
                    dirnames[:] = []
                    onerror(PermissionError(1, "Operation not permitted", str(locked_dir)))
                    continue
                yield dirpath, dirnames, filenames

        def opener(path, *args, **kwargs):
            if Path(path) == locked_file:
                raise PermissionError(1, "Operation not permitted", str(path))
            return real_open(path, *args, **kwargs)

        with mock.patch.object(C.os, "walk", walk), mock.patch("builtins.open", opener):
            found = C.scan(self.old, self.root, C.I.load_config())
        unreadable = {i.rel for i in found.items if i.why == C.UNREADABLE}
        self.assertEqual(unreadable, {"Procesy", "persona.md"})
        self.assertNotIn("persona.md", {i.rel for i in found.to_copy})

    def test_a_missing_folder_is_refused(self):
        proc = self.run_copy_in("scan", str(self.tmp / "nie ma"))
        self.assertEqual(proc.returncode, 1)
        self.assertIn("not a folder", proc.stderr)


class Copy(CopyIn):
    def test_the_plan_writes_nothing(self):
        for p in sorted(self.inbox.rglob("*"), reverse=True):
            p.unlink() if p.is_file() else p.rmdir()
        self.inbox.rmdir()
        proc = self.run_copy_in("copy", str(self.old), "--into", "stary-system")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("would copy into: inbox/stary-system/  (inbox/ created)", proc.stdout)
        self.assertFalse(self.inbox.exists())
        self.assertEqual(self.entries(), [])

    def test_the_copy_creates_the_inbox_copies_only_knowledge_and_takes_it_in_as_pointed_at(self):
        for p in sorted(self.inbox.rglob("*"), reverse=True):
            p.unlink() if p.is_file() else p.rmdir()
        self.inbox.rmdir()
        proc = self.run_copy_in("copy", str(self.old), "--into", "stary-system", "--write",
                                "--note", "stary system agentowy osoby")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        landed = {p.relative_to(self.inbox).as_posix() for p in self.inbox.rglob("*") if p.is_file()}
        self.assertEqual(landed, {"stary-system/Oferty/Oferta dla Kowalskiego — wiosna.md",
                                  "stary-system/Oferty/oferta.pdf", "stary-system/Procesy/jak sprzedajemy.md",
                                  "stary-system/persona.md"})
        self.assertTrue((self.old / ".env").exists() and (self.old / "persona.md").exists(), "originals stay")
        found = self.intakes()
        self.assertEqual(set(found), landed)
        entry = found["stary-system/persona.md"]
        self.assertEqual((entry["zrodlo"], entry["opis"]), ("wskazany", "stary system agentowy osoby"))
        self.validate()

    def test_a_second_copy_brings_nothing_twice(self):
        self.assertEqual(self.run_copy_in("copy", str(self.old), "--into", "stary", "--write").returncode, 0)
        before = len(self.entries())
        proc = self.run_copy_in("copy", str(self.old), "--into", "stary", "--write")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("copied into inbox/stary/: 0; already there from an earlier run: 4", proc.stdout)
        self.assertEqual(len(self.entries()), before)

    def test_another_file_under_the_same_name_is_never_overwritten(self):
        self.drop("stary/persona.md", "inna treść")
        proc = self.run_copy_in("copy", str(self.old), "--into", "stary", "--write")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("never overwritten: stary/persona.md", proc.stdout)
        self.assertEqual((self.inbox / "stary/persona.md").read_text(encoding="utf-8"), "inna treść")
        self.assertTrue((self.inbox / "stary/Procesy/jak sprzedajemy.md").exists(), "the rest is copied")

    def test_an_inbox_git_does_not_ignore_is_refused_and_nothing_copied(self):
        (self.root / ".gitignore").unlink()
        proc = self.run_copy_in("copy", str(self.old), "--into", "stary", "--write")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("not ignored by git", proc.stderr)
        self.assertFalse((self.inbox / "stary").exists())

    def test_the_name_inside_the_inbox_is_one_plain_folder(self):
        for name in ("../poza", "a/b", ".ukryty", ""):
            proc = self.run_copy_in("copy", str(self.old), "--into", name)
            self.assertEqual(proc.returncode, 1, name)
            self.assertIn("one plain folder name", proc.stderr)


if __name__ == "__main__":
    unittest.main()
