"""Tests of tools/inbox/inbox.py — intake, the waiting count, settlement, paste, source and migration.

Run: tools/py -m unittest discover -s tools/inbox/tests -v

Every test works in a throwaway repository root of its own — a git working tree with a station identity file,
a task contract naming the people and the entity roots, its own `events/` and `inbox/` — and a station state
directory of its own ($AGENT_STATE_DIR). Nothing is written to the real ledger, inbox or store.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent
REPO = TOOL.parents[1]
SCRIPT = TOOL / "inbox.py"
sys.path.insert(0, str(TOOL))
sys.path.insert(0, str(REPO / "tools" / "events"))
sys.path.insert(0, str(REPO / "tools" / "tasks"))
import inbox as I  # noqa: E402
import ledger as L  # noqa: E402
import relink  # noqa: E402

TASKS_SCHEMA = textwrap.dedent("""\
    id_prefix: ACME
    owners: [alice, bob, wspolne]
    shared_owner: wspolne
    entity_roots: [context/projects]
""")
STATION = "windows-alice"
HOUR = 3600
NO_WINDOW = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class Sandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="inbox-test-"))
        self.root = self.tmp / "repo"
        self.state = self.tmp / "state"
        self.root.mkdir()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True, capture_output=True, **NO_WINDOW)
        (self.root / "CLAUDE.local.md").write_text(f"person: alice\nstation: {STATION}\n", encoding="utf-8")
        (self.root / "tools" / "tasks").mkdir(parents=True)
        (self.root / "tools" / "tasks" / "schema.yaml").write_text(TASKS_SCHEMA, encoding="utf-8")
        for sub in ("data", "archive"):
            (self.root / "context/projects/KLIENT" / sub).mkdir(parents=True)
        (self.root / "context/projects/MEDIA").mkdir(parents=True)
        self.inbox = self.root / "inbox"
        self.inbox.mkdir()
        (self.inbox / "README.md").write_text("Wrzucaj tu pliki.\n", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, **extra: str) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("CLAUDE_CODE_", "EVENTS_", "GIT_")) and k not in ("STATION_PERSON", "AGENT_STATE_DIR")}
        env.update(AGENT_STATE_DIR=str(self.state), PYTHONIOENCODING="utf-8", GIT_CEILING_DIRECTORIES=str(self.tmp))
        env.update(extra)
        return env

    def run_inbox(self, *args: str, stdin: str = "", env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        # Bytes on stdin: a text-mode pipe on Windows would turn every "\n" into "\r\n" on the way.
        done = subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), *args], input=stdin.encode("utf-8"),
                              capture_output=True, env=env or self.env(), timeout=300, **NO_WINDOW)
        return subprocess.CompletedProcess(done.args, done.returncode, done.stdout.decode("utf-8", "replace"),
                                           done.stderr.decode("utf-8", "replace"))

    def ok(self, *args: str, **kw) -> subprocess.CompletedProcess:
        proc = self.run_inbox(*args, **kw)
        self.assertEqual(proc.returncode, 0, f"{args} failed:\n{proc.stdout}\n{proc.stderr}")
        return proc

    def drop(self, rel: str, content: bytes | str, age_s: int = 2 * HOUR) -> Path:
        """A file put into the inbox `age_s` seconds ago."""
        path = self.inbox / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
        moment = time.time() - age_s
        os.utime(path, (moment, moment))
        return path

    def append(self, yaml_text: str) -> list[str]:
        proc = subprocess.run([sys.executable, str(REPO / "tools/events/append.py"), "--root", str(self.root), "--ids-only"],
                              input=textwrap.dedent(yaml_text), capture_output=True, text=True, encoding="utf-8",
                              env=self.env(EVENTS_WRITER="bob"), **NO_WINDOW)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.split()

    def entries(self, typ: str | None = None) -> list[L.Entry]:
        found = L.read_all(self.root, L.load_contract()).entries
        return [e for e in found if typ is None or e.typ == typ]

    def intakes(self) -> dict[str, dict]:
        return {e.data["plik"]: {**e.data} for e in self.entries(I.INTAKE)}

    def validate(self) -> str:
        proc = subprocess.run([sys.executable, str(REPO / "tools/events/validate.py"), "--root", str(self.root)],
                              capture_output=True, text=True, encoding="utf-8", env=self.env(), **NO_WINDOW)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        return proc.stdout

    def store(self) -> Path:
        return self.state / I.STORE


class Intake(Sandbox):
    def test_names_with_spaces_and_polish_letters_and_a_whole_folder(self):
        self.drop("Notatka ze spotkania — żółć i gęś.md", "notatka")
        self.drop("Teczka klienta/Umowa współpracy.pdf", b"%PDF-1.7 umowa")
        self.drop("Teczka klienta/zrzuty/ekran 1.png", b"\x89PNG one")
        # skipped: the README at the root, hidden files and folders, placeholders of files still being written
        self.drop(".DS_Store", b"x")
        self.drop(".ukryty/plik.md", "x")
        self.drop("film.mp4.crdownload", b"partial")
        self.drop("~$Umowa.docx", b"owner")
        self.drop("Teczka klienta/.gitkeep", b"")
        out = self.ok("intake").stdout
        self.assertIn("taken in 3", out)
        found = self.intakes()
        self.assertEqual(sorted(found), ["Notatka ze spotkania — żółć i gęś.md", "Teczka klienta/Umowa współpracy.pdf",
                                         "Teczka klienta/zrzuty/ekran 1.png"])
        entry = found["Teczka klienta/Umowa współpracy.pdf"]
        self.assertEqual(entry["bajty"], len(b"%PDF-1.7 umowa"))
        self.assertEqual(entry["suma"], I.checksum(self.inbox / "Teczka klienta/Umowa współpracy.pdf"))
        self.assertEqual((entry["encja"], entry["zrodlo"], entry["stacja"]), (".", "plik", STATION))
        self.assertIn("wrzucony", entry)
        self.assertTrue((self.inbox / "Teczka klienta/Umowa współpracy.pdf").exists(), "an intake moves nothing")
        self.assertIn("0 errors, 0 warnings", self.validate())

    def test_a_second_intake_on_the_same_state_writes_nothing(self):
        self.drop("a.md", "a")
        self.drop("b.md", "b")
        self.ok("intake")
        before = len(self.entries())
        self.assertIn("nothing new", self.ok("intake").stdout)
        self.assertEqual(len(self.entries()), before)
        # a changed modification time alone is not a new file: the checksum is counted again and matches
        os.utime(self.inbox / "a.md", (time.time() - HOUR, time.time() - HOUR))
        self.assertIn("nothing new", self.ok("intake").stdout)
        self.assertEqual(len(self.entries()), before)

    def test_the_same_content_under_another_name_is_a_duplicate(self):
        self.drop("oferta.pdf", b"oferta v1")
        self.ok("intake")
        first = self.intakes()["oferta.pdf"]
        self.drop("kopia/oferta (1).pdf", b"oferta v1")
        # two identical new files in one run: the second points at the first, written a moment before
        self.drop("x.txt", b"twin")
        self.drop("y.txt", b"twin")
        self.ok("intake")
        found = self.intakes()
        self.assertEqual(found["kopia/oferta (1).pdf"]["duplikat_ref"], first["id"])
        self.assertNotIn("duplikat_ref", found["x.txt"])
        self.assertEqual(found["y.txt"]["duplikat_ref"], found["x.txt"]["id"])
        self.assertIn("0 errors", self.validate())

    def test_a_checksum_already_settled_comes_back_as_a_duplicate(self):
        self.drop("notatka.md", "treść")
        self.ok("intake")
        first = self.intakes()["notatka.md"]["id"]
        self.ok("settle", "notatka.md", "--kind", "note", "--to", "context/projects/KLIENT/archive/2026-10-09_notatka.md",
                "--entities", "context/projects/KLIENT", "--by", "alice")
        self.drop("notatka.md", "treść")
        self.ok("intake")
        again = [e for e in self.entries(I.INTAKE) if e.id != first]
        self.assertEqual([e.data.get("duplikat_ref") for e in again], [first])

    def test_no_inbox_writes_nothing_and_fails_nothing(self):
        shutil.rmtree(self.inbox)
        proc = self.ok("intake")
        self.assertIn("no inbox/", proc.stdout)
        self.assertFalse((self.root / "events").exists())
        self.assertIn("no inbox/", self.ok("intake", "--background").stdout)

    def test_one_intake_at_a_time(self):
        self.drop("a.md", "a")
        lock = self.state / I.STATE_SUB / "intake.lock"
        lock.parent.mkdir(parents=True)
        lock.write_text("12345 held\n", encoding="utf-8")
        proc = self.ok("intake")
        self.assertIn("another intake is running", proc.stdout)
        self.assertEqual(self.entries(), [])
        # a lock left by a run killed long ago does not block for ever
        old = time.time() - 2 * HOUR
        os.utime(lock, (old, old))
        self.assertIn("taken in 1", self.ok("intake").stdout)
        self.assertFalse(lock.exists(), "the lock is released")

    def test_a_file_being_written_right_now_waits_for_the_next_intake(self):
        self.drop("swiezy.md", "właśnie", age_s=0)
        self.assertIn("nothing new", self.ok("intake").stdout)
        self.assertEqual(json.loads(self.ok("signal").stdout)["value"], 1, "counted as waiting all the same")

    def test_a_file_from_a_messenger_adapter_carries_its_provenance(self):
        self.drop("glosowka.ogg", b"OggS voice", age_s=0)
        out = self.ok("intake", "--file", "inbox/glosowka.ogg", "--source", "komunikator", "--channel", "whatsapp",
                      "--sender", "bob").stdout
        entry = self.intakes()["glosowka.ogg"]
        self.assertIn(entry["id"], out)
        self.assertEqual((entry["zrodlo"], entry["kanal"], entry["nadawca"]), ("komunikator", "whatsapp", "bob"))
        self.assertIn("already taken in", self.ok("intake", "--file", "glosowka.ogg").stdout)
        self.drop("obcy.ogg", b"OggS stranger", age_s=0)
        proc = self.run_inbox("intake", "--file", "obcy.ogg", "--source", "komunikator", "--sender", "jan-obcy")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("nadawca: 'jan-obcy' is not a person", proc.stderr)
        self.assertNotIn("obcy.ogg", self.intakes())

    def test_usage_errors(self):
        self.assertEqual(self.run_inbox("intake", "--source", "komunikator").returncode, 2)
        self.assertEqual(self.run_inbox("intake", "--file", "a.md", "--background").returncode, 2)


class Background(Sandbox):
    def wait_for_intake(self, name: str, seconds: float = 60) -> dict:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            found = self.intakes() if (self.root / "events").exists() else {}
            if name in found:
                return found[name]
            time.sleep(0.5)
        log = self.state / I.STATE_SUB / "intake.log"
        self.fail(f"no intake of {name} within {seconds} s; log: {log.read_text(encoding='utf-8') if log.exists() else '-'}")

    def test_background_returns_at_once_and_the_intake_follows(self):
        self.drop("nagranie.mp4", b"\x00" * 4096)
        started = time.monotonic()
        self.ok("intake", "--background")
        self.assertLess(time.monotonic() - started, 30)
        self.wait_for_intake("nagranie.mp4")

    def test_the_hook_takes_the_session_from_its_payload(self):
        self.drop("a.md", "a")
        proc = self.ok("intake", "--hook", stdin=json.dumps({"session_id": "sesja-testowa-1", "source": "startup"}))
        self.assertEqual(proc.stdout, "")
        entry = self.wait_for_intake("a.md")
        self.assertEqual(entry["sesja"], "sesja-testowa-1")
        self.assertEqual([p.stem for p in (self.root / "events").rglob("*.jsonl")], ["sesja-testowa-1"])

    def test_the_hook_never_fails(self):
        shutil.rmtree(self.inbox)
        self.assertEqual(self.ok("intake", "--hook", stdin="not json").stdout, "")


class Settle(Sandbox):
    E = ["--entities", "context/projects/KLIENT", "--by", "alice"]

    def taken(self, rel: str, content: bytes | str) -> str:
        self.drop(rel, content)
        self.ok("intake")
        return self.intakes()[rel]["id"]

    def settlement(self) -> dict:
        found = self.entries(I.SETTLEMENT)
        self.assertEqual(len(found), 1)
        return found[0].data

    def test_a_transcript_is_kept_in_the_repository(self):
        intake = self.taken("spotkanie/Transkrypt rozmowy.md", "Alice: dzień dobry\n")
        target = "context/projects/KLIENT/archive/2026-10-09_transkrypt-rozmowy.md"
        out = self.ok("settle", "spotkanie/Transkrypt rozmowy.md", "--kind", "transcript", "--to", target, *self.E).stdout
        self.assertIn(f"zrodla: {target}", out)
        self.assertEqual((self.root / target).read_text(encoding="utf-8"), "Alice: dzień dobry\n")
        self.assertFalse((self.inbox / "spotkanie").exists(), "the emptied folder goes too")
        s = self.settlement()
        self.assertEqual((s["przyjecie_ref"], s["los"], s["dokad"], s["rodzaj"], s["przez"], s["encja"]),
                         (intake, "w-repozytorium", target, "transcript", "alice", "context/projects/KLIENT"))
        self.assertIn("0 errors, 0 warnings", self.validate())

    def test_without_git_lfs_a_recording_goes_to_the_station_store_at_any_size(self):
        intake = self.taken("Nagranie rozmowy.M4A", b"\x00\x01voice")
        out = self.ok("settle", "Nagranie rozmowy.M4A", "--kind", "recording", "--to", "context/projects/KLIENT/archive/x.m4a",
                      *self.E).stdout
        self.assertIn("--to ignored", out)
        self.assertIn(f"zrodla: przyjecie:{intake}", out)
        stored = self.store() / (hashlib.sha256(b"\x00\x01voice").hexdigest() + ".m4a")
        self.assertTrue(stored.exists())
        self.assertFalse((self.root / "context/projects/KLIENT/archive/x.m4a").exists())
        s = self.settlement()
        self.assertEqual(s["los"], "w-magazynie-stacji")
        self.assertNotIn("dokad", s)

    def test_without_git_lfs_a_recording_named_another_kind_still_goes_to_the_store(self):
        self.taken("memo.opus", b"opus")
        self.ok("settle", "memo.opus", "--kind", "note", "--to", "context/projects/KLIENT/archive/memo.opus", *self.E)
        self.assertEqual(self.settlement()["los"], "w-magazynie-stacji")

    def test_without_git_lfs_a_file_above_the_threshold_goes_to_the_store(self):
        big = b"\x00" * (10 * 1024 * 1024 + 1)
        self.taken("Oferta duża.pdf", big)
        self.ok("settle", "Oferta duża.pdf", "--kind", "external-document", "--to", "context/projects/KLIENT/archive/o.pdf", *self.E)
        self.assertEqual(self.settlement()["los"], "w-magazynie-stacji")
        self.assertEqual([p.suffix for p in self.store().iterdir()], [".pdf"])

    def test_content_already_in_the_store_is_not_stored_twice(self):
        self.taken("a.mp3", b"same voice")
        self.ok("settle", "a.mp3", "--kind", "recording", *self.E)
        self.taken("b.mp3", b"same voice")
        self.ok("settle", "b.mp3", "--kind", "recording", *self.E)
        self.assertEqual(len(list(self.store().iterdir())), 1)
        self.assertFalse((self.inbox / "b.mp3").exists())
        self.assertFalse((self.inbox / I.STAGING).exists())

    def refused(self, *args: str, reason: str, stays: str) -> None:
        before = len(self.entries())
        proc = self.run_inbox("settle", *args)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn(reason, proc.stderr)
        self.assertTrue((self.inbox / stays).exists(), "a refused file stays in the inbox")
        self.assertEqual(len(self.entries()), before, "a refusal writes nothing")

    def test_a_file_with_no_intake_is_refused(self):
        self.drop("nowy.md", "nowy")
        self.refused("nowy.md", "--kind", "note", "--to", "context/projects/KLIENT/archive/n.md", *self.E,
                     reason="no intake of this file", stays="nowy.md")

    def test_a_kind_off_the_list_is_refused(self):
        self.taken("cos.md", "coś")
        self.refused("cos.md", "--kind", "nieznany", "--to", "context/projects/KLIENT/archive/c.md", *self.E,
                     reason="kind 'nieznany' is not on the list", stays="cos.md")

    def test_a_taken_target_is_refused(self):
        self.taken("cos.md", "coś")
        (self.root / "context/projects/KLIENT/archive/zajete.md").write_text("było", encoding="utf-8")
        self.refused("cos.md", "--kind", "note", "--to", "context/projects/KLIENT/archive/zajete.md", *self.E,
                     reason="already taken", stays="cos.md")

    def test_kept_in_the_repository_needs_a_target(self):
        self.taken("cos.md", "coś")
        self.refused("cos.md", "--kind", "note", *self.E, reason="name the free path with --to", stays="cos.md")

    def test_a_target_outside_the_repository_is_refused(self):
        self.taken("cos.md", "coś")
        for bad in ("../poza.md", "inbox/inny.md", "C:/Windows/x.md"):
            with self.subTest(bad):
                self.refused("cos.md", "--kind", "note", "--to", bad, *self.E, reason="--to", stays="cos.md")

    def test_a_person_off_the_registry_is_refused_before_anything_moves(self):
        self.taken("cos.md", "coś")
        self.refused("cos.md", "--kind", "note", "--to", "context/projects/KLIENT/archive/c.md",
                     "--entities", "context/projects/KLIENT", "--by", "agent", reason="przez", stays="cos.md")

    def test_a_duplicate_is_deleted_and_points_at_the_original(self):
        original = self.taken("oferta.pdf", b"v1")
        self.drop("oferta kopia.pdf", b"v1")
        self.ok("intake")
        out = self.ok("settle", "oferta kopia.pdf", "--kind", "duplicate", *self.E).stdout
        self.assertIn(f"zrodla: przyjecie:{original}", out)
        self.assertFalse((self.inbox / "oferta kopia.pdf").exists())
        self.assertFalse((self.inbox / I.STAGING).exists())
        self.assertEqual(self.settlement()["los"], "usuniety")
        self.assertTrue((self.inbox / "oferta.pdf").exists(), "the original is kept")

    def test_only_a_real_duplicate_is_deleted_as_one(self):
        self.taken("oferta.pdf", b"v1")
        self.refused("oferta.pdf", "--kind", "duplicate", *self.E, reason="is not a duplicate", stays="oferta.pdf")

    def test_a_technical_copy_is_deleted(self):
        self.taken("Umowa.docx.bak", b"backup")
        self.ok("settle", "Umowa.docx.bak", "--kind", "technical-copy", *self.E)
        self.assertFalse((self.inbox / "Umowa.docx.bak").exists())
        self.assertEqual(self.settlement()["los"], "usuniety")
        self.assertIn("0 errors", self.validate())

    def test_a_failed_write_puts_the_file_back(self):
        self.taken("cos.md", "coś")
        broken = self.root / "events" / "2026" / "10" / "zepsuty-strumien.jsonl"
        broken.parent.mkdir(parents=True, exist_ok=True)
        broken.write_text("not json\n", encoding="utf-8")
        target = "context/projects/KLIENT/archive/c.md"
        proc = self.run_inbox("settle", "cos.md", "--kind", "note", "--to", target, *self.E,
                              env=self.env(CLAUDE_CODE_SESSION_ID="zepsuty-strumien"))
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("the file is back in inbox/cos.md", proc.stderr)
        self.assertTrue((self.inbox / "cos.md").exists())
        self.assertFalse((self.root / target).exists())
        self.assertEqual(self.entries(I.SETTLEMENT), [])

    def test_dry_run_says_and_changes_nothing(self):
        self.taken("glos.m4a", b"v")
        proc = self.ok("settle", "glos.m4a", "--kind", "recording", *self.E, "--dry-run", "--json")
        plan = json.loads(proc.stdout)
        self.assertEqual((plan["los"], plan["dry_run"]), ("w-magazynie-stacji", True))
        self.assertTrue((self.inbox / "glos.m4a").exists())
        self.assertEqual(self.entries(I.SETTLEMENT), [])


GIT_LFS = shutil.which("git") is not None and subprocess.run(["git", "lfs", "version"], capture_output=True,
                                                              **NO_WINDOW).returncode == 0
LFS = " filter=lfs diff=lfs merge=lfs -text"
# A Git LFS block as the root .gitattributes of this repository has it: recordings by pattern, a comment on the lines
# for single paths, and a folder taken out of Git LFS last — as a department that keeps large files elsewhere does.
ATTRIBUTES = ("*.txt text\n# Git LFS — duże pliki\n*.m4a" + LFS + "\n*.mp4" + LFS +
              "\n# Pliki ponad próg dostają linię dokładnej ścieżki w tym bloku.\n"
              "context/projects/MEDIA/** !filter !diff !merge !text\n")
BIG = b"\x00" * (10 * 1024 * 1024 + 1)


@unittest.skipUnless(GIT_LFS, "git-lfs is not installed")
class GitLfsSandbox(Sandbox):
    """A sandbox whose repository has Git LFS switched on — a Git LFS rule in its root .gitattributes — and a Git LFS
    filter of its own, so the tests do not lean on the station's global git configuration."""

    def setUp(self):
        super().setUp()
        self.git("lfs", "install", "--local", "--skip-repo")
        (self.root / ".gitattributes").write_bytes(ATTRIBUTES.encode("utf-8"))

    def git(self, *args: str, env: dict[str, str] | None = None, check: bool = True) -> subprocess.CompletedProcess:
        done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.hooksPath=/dev/null",
                               "-c", "commit.gpgsign=false", "--literal-pathspecs", *args], cwd=self.root, capture_output=True,
                              env=env or self.env(), **NO_WINDOW)
        if check:
            self.assertEqual(done.returncode, 0, f"git {args}: {done.stderr.decode('utf-8', 'replace')}")
        return done

    def without_lfs(self) -> dict[str, str]:
        """A station with no Git LFS filter: this repository's own one removed, the system and global ones out of sight."""
        self.git("config", "--local", "--remove-section", "filter.lfs")
        empty = self.tmp / "empty.gitconfig"
        empty.write_text("", encoding="utf-8")
        return self.env(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=str(empty))

    def attributes(self) -> str:
        return (self.root / ".gitattributes").read_bytes().decode("utf-8")

    def staged_content(self, rel: str) -> bytes:
        return self.git("cat-file", "blob", f":{rel}").stdout

    def attr(self, rel: str) -> str:
        return self.git("check-attr", "filter", "--", rel).stdout.decode("utf-8").strip().rsplit(": ", 1)[-1]


class SettleGitLfs(GitLfsSandbox):
    E, taken, settlement, refused = Settle.E, Settle.taken, Settle.settlement, Settle.refused

    def test_a_recording_goes_into_the_repository_through_git_lfs(self):
        self.taken("nagranie rozmowy.m4a", b"\x00\x01voice")
        target = "context/projects/KLIENT/archive/2026-10-13_nagranie-rozmowy.m4a"
        out = self.ok("settle", "nagranie rozmowy.m4a", "--kind", "recording", "--to", target, *self.E).stdout
        self.assertIn("into Git LFS by .gitattributes", out)
        self.assertIn(f"zrodla: {target}", out)
        self.assertEqual(self.attributes(), ATTRIBUTES, "a recording a pattern covers needs no line of its own")
        self.assertFalse(self.store().exists(), "nothing goes to the station's store")
        s = self.settlement()
        self.assertEqual((s["los"], s["dokad"]), ("w-repozytorium", target))
        self.git("add", "--", target)
        self.assertTrue(self.staged_content(target).startswith(I.POINTER_HEAD), "git stores a Git LFS pointer")
        self.assertIn("0 errors", self.validate())

    def test_a_recording_named_another_kind_still_goes_through_git_lfs(self):
        self.taken("memo.mp4", b"video")
        self.ok("settle", "memo.mp4", "--kind", "note", "--to", "context/projects/KLIENT/archive/memo.mp4", *self.E)
        self.assertEqual(self.settlement()["los"], "w-repozytorium")
        self.assertTrue((self.root / "context/projects/KLIENT/archive/memo.mp4").exists())

    def test_a_file_above_the_threshold_gets_a_git_lfs_line_for_its_path(self):
        self.taken("Oferta duża.pdf", BIG)
        target = "context/projects/KLIENT/archive/Oferta duża [v2].pdf"
        out = self.ok("settle", "Oferta duża.pdf", "--kind", "external-document", "--to", target, *self.E).stdout
        line = r"context/projects/KLIENT/archive/Oferta[[:space:]]duża[[:space:]]\[v2\].pdf" + LFS
        self.assertIn(f".gitattributes + {line}", out)
        self.assertIn("next: commit .gitattributes (scope repo) first, then the file", out)
        self.assertEqual(self.attributes(), ATTRIBUTES.replace("*.mp4" + LFS + "\n", "*.mp4" + LFS + "\n" + line + "\n"),
                         "the line goes right after the last Git LFS rule, ahead of the folder taken out of it")
        self.assertEqual(self.attr(target), "lfs")
        self.assertEqual(self.attr("context/projects/KLIENT/archive/Oferta duża [v3].pdf"), "unspecified",
                         "the line covers this one path")
        self.assertEqual(self.settlement()["los"], "w-repozytorium")
        self.git("add", "--", target)
        self.assertTrue(self.staged_content(target).startswith(I.POINTER_HEAD))

    def test_the_line_keeps_the_line_ends_of_the_file(self):
        (self.root / ".gitattributes").write_bytes(ATTRIBUTES.replace("\n", "\r\n").encode("utf-8"))
        self.taken("duzy.pdf", BIG)
        self.ok("settle", "duzy.pdf", "--kind", "external-document", "--to", "context/projects/KLIENT/archive/d.pdf",
                *self.E)
        text = self.attributes()
        self.assertIn("\r\ncontext/projects/KLIENT/archive/d.pdf" + LFS + "\r\n", text)
        self.assertNotIn("\n", text.replace("\r\n", ""), "no bare line end")

    def test_a_large_file_needs_a_target(self):
        self.taken("glos.m4a", b"v")
        self.refused("glos.m4a", "--kind", "recording", *self.E, reason="name the free path with --to", stays="glos.m4a")

    def test_a_folder_taken_out_of_git_lfs_is_refused(self):
        self.taken("film.mp4", b"video")
        self.refused("film.mp4", "--kind", "recording", "--to", "context/projects/MEDIA/film.mp4",
                     "--entities", "context/projects/MEDIA", "--by", "alice",
                     reason="takes this folder out of Git LFS", stays="film.mp4")
        self.assertEqual(self.attributes(), ATTRIBUTES)

    def test_a_target_git_ignores_is_refused(self):
        (self.root / ".gitignore").write_text("context/projects/KLIENT/archive/*.m4a\n", encoding="utf-8")
        self.taken("glos.m4a", b"v")
        self.refused("glos.m4a", "--kind", "recording", "--to", "context/projects/KLIENT/archive/glos.m4a", *self.E,
                     reason="git ignores this path", stays="glos.m4a")

    def test_a_station_without_git_lfs_is_refused(self):
        self.taken("duzy.pdf", BIG)
        env = self.without_lfs()
        before = len(self.entries())
        proc = self.run_inbox("settle", "duzy.pdf", "--kind", "external-document", "--to",
                              "context/projects/KLIENT/archive/d.pdf", *self.E, env=env)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("this station has no Git LFS filter", proc.stderr)
        self.assertIn("git lfs install --skip-repo", proc.stderr)
        self.assertTrue((self.inbox / "duzy.pdf").exists())
        self.assertEqual((len(self.entries()), self.attributes()), (before, ATTRIBUTES))

    def test_a_failed_write_takes_the_line_back(self):
        self.taken("duzy.pdf", BIG)
        broken = self.root / "events" / "2026" / "10" / "zepsuty-strumien.jsonl"
        broken.parent.mkdir(parents=True, exist_ok=True)
        broken.write_text("not json\n", encoding="utf-8")
        target = "context/projects/KLIENT/archive/d.pdf"
        proc = self.run_inbox("settle", "duzy.pdf", "--kind", "external-document", "--to", target, *self.E,
                              env=self.env(CLAUDE_CODE_SESSION_ID="zepsuty-strumien"))
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("the file is back in inbox/duzy.pdf; .gitattributes is back as it was", proc.stderr)
        self.assertEqual(self.attributes(), ATTRIBUTES)
        self.assertFalse((self.root / target).exists())

    def test_dry_run_names_the_line_and_writes_nothing(self):
        self.taken("duzy.pdf", BIG)
        plan = json.loads(self.ok("settle", "duzy.pdf", "--kind", "external-document", "--to",
                                  "context/projects/KLIENT/archive/d.pdf", *self.E, "--dry-run", "--json").stdout)
        self.assertEqual((plan["los"], plan["git_lfs"], plan["gitattributes"], plan["dry_run"]),
                         ("w-repozytorium", True, "context/projects/KLIENT/archive/d.pdf" + LFS, True))
        self.assertEqual(self.attributes(), ATTRIBUTES)
        self.assertTrue((self.inbox / "duzy.pdf").exists())

    def test_a_small_file_is_kept_as_before(self):
        self.taken("notatka.md", "treść")
        self.ok("settle", "notatka.md", "--kind", "note", "--to", "context/projects/KLIENT/archive/n.md", *self.E)
        self.assertEqual(self.attributes(), ATTRIBUTES)


class Track(GitLfsSandbox):
    def test_a_path_gets_its_line_once(self):
        rel = "data/sedzia/runs/porownanie-01.json"
        out = self.ok("track", rel).stdout
        self.assertIn(".gitattributes + " + rel + LFS, out)
        self.assertIn("next: git add .gitattributes && git add --renormalize -- " + rel, out)
        self.assertEqual(self.attr(rel), "lfs")
        self.assertIn("already goes through Git LFS — nothing written", self.ok("track", rel).stdout)
        self.assertEqual(self.attributes().count(rel), 1)

    def test_refusals_write_nothing(self):
        for args, reason in ((["context/projects/MEDIA/x.json"], "takes its folder out of Git LFS"),
                             (["../poza.json"], "a path relative to the repository root")):
            with self.subTest(args):
                proc = self.run_inbox("track", *args)
                self.assertEqual(proc.returncode, 1, proc.stdout)
                self.assertIn(reason, proc.stderr)
                self.assertEqual(self.attributes(), ATTRIBUTES)

    def test_no_git_lfs_rule_no_line(self):
        (self.root / ".gitattributes").write_text("*.txt text\n", encoding="utf-8")
        proc = self.run_inbox("track", "data/x.json")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("Git LFS is not switched on", proc.stderr)


class CheckStaged(GitLfsSandbox):
    def setUp(self):
        super().setUp()
        self.git("add", ".gitattributes")
        self.git("commit", "-qm", "git lfs on")

    def put(self, rel: str, content: bytes, env: dict[str, str] | None = None) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        self.git("add", "--", rel, env=env)

    def check(self, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        return self.run_inbox("check-staged", env=env)

    def test_nothing_staged_is_silent(self):
        proc = self.check()
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))

    def test_a_plain_blob_above_the_threshold_stops_and_the_fix_it_names_works(self):
        rel = "data/sedzia/runs/porownanie 01.json"
        self.put(rel, BIG)
        proc = self.check()
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn(f"{rel} — 10.0 MB, above the threshold of 10 MB; no Git LFS rule covers it", proc.stderr)
        self.assertIn("tools/py tools/inbox/inbox.py track 'data/sedzia/runs/porownanie 01.json'", proc.stderr)
        self.ok("track", rel)
        self.git("add", ".gitattributes")
        self.git("add", "--renormalize", "--", rel)
        self.assertTrue(self.staged_content(rel).startswith(I.POINTER_HEAD))
        proc = self.check()
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))

    def test_a_small_file_without_a_rule_passes(self):
        self.put("data/maly.json", b"{}")
        self.assertEqual(self.check().returncode, 0)

    def test_a_file_under_a_rule_stored_plain_by_a_station_without_git_lfs_stops(self):
        env = self.without_lfs()
        self.put("context/projects/KLIENT/archive/glos.m4a", b"voice", env=env)
        proc = self.check(env=env)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("a Git LFS rule covers it, but git on this station stored it as a plain blob", proc.stderr)
        self.assertIn("git add --renormalize -- context/projects/KLIENT/archive/glos.m4a", proc.stderr)

    def test_a_pointer_whose_rule_the_commit_does_not_hold_stops(self):
        rel = "data/duzy.bin"
        self.ok("track", rel)
        self.put(rel, BIG)                      # a pointer: the working tree's .gitattributes has the line
        proc = self.check()
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn(f"{rel} — a Git LFS pointer, but no Git LFS rule of this commit covers it", proc.stderr)
        self.git("add", ".gitattributes")
        self.assertEqual(self.check().returncode, 0)

    def test_a_file_in_a_folder_taken_out_of_git_lfs_names_its_department(self):
        rel = "context/projects/MEDIA/film.mov"
        self.put(rel, BIG)
        proc = self.check()
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("takes its folder out of Git LFS", proc.stderr)
        self.assertIn(f"git rm --cached -- {rel}", proc.stderr)

    def test_a_large_file_renamed_with_its_content_unchanged_passes(self):
        self.put(".gitattributes", b"*.txt text\n")
        self.put("data/stary.json", BIG)
        self.git("commit", "-qm", "before git lfs")
        self.put(".gitattributes", ATTRIBUTES.encode("utf-8"))
        self.git("commit", "-qm", "git lfs on again")
        self.git("mv", "data/stary.json", "data/nowy.json")
        proc = self.check()
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))

    def test_before_git_lfs_is_switched_on_nothing_stops(self):
        self.put(".gitattributes", b"*.txt text\n")
        self.put("data/duzy.json", BIG)
        self.assertEqual(self.check().returncode, 0)

    def test_a_commit_with_no_parent_is_checked_too(self):
        self.git("checkout", "-q", "--orphan", "od-nowa")      # HEAD unborn; the index keeps .gitattributes
        self.put("data/duzy.json", BIG)
        self.assertEqual(self.check().returncode, 1)


class SignalAndList(Sandbox):
    def foreign_intake(self) -> str:
        return self.append(f"""\
            typ: przyjecie
            encja: .
            plik: nagranie od klienta.m4a
            suma: sha256:{'c' * 64}
            bajty: 52428800
            stacja: macbook-bob
            """)[0]

    def test_an_empty_inbox_counts_zero(self):
        data = json.loads(self.ok("signal").stdout)
        self.assertEqual(data["value"], 0)
        self.assertEqual((data["details"]["not_taken"], data["details"]["other_stations_unsettled"]), (0, 0))
        self.assertEqual(data["items"], [])
        shutil.rmtree(self.inbox)
        self.assertEqual(json.loads(self.ok("signal").stdout)["details"]["inbox"], "absent")

    def test_a_file_waiting_on_another_station(self):
        # Bob's station took a file in and has not settled it; this station's inbox is empty.
        self.foreign_intake()
        data = json.loads(self.ok("signal").stdout)
        self.assertEqual(data["value"], 0)
        self.assertEqual(data["details"]["other_stations_unsettled"], 1)
        self.assertEqual(data["details"]["other_stations"], "macbook-bob 1")

    def test_files_here_with_their_age_and_whether_they_were_taken_in(self):
        self.drop("stary.md", "s", age_s=5 * 24 * HOUR)
        self.ok("intake")
        self.drop("nowy.pdf", b"n" * 2048, age_s=HOUR)
        data = json.loads(self.ok("signal").stdout)
        self.assertEqual(data["value"], 2)
        self.assertEqual((data["details"]["not_taken"], data["details"]["oldest_days"]), (1, 5))
        self.assertEqual([(i["name"], i["days"], i["taken"]) for i in data["items"]],
                         [("stary.md", 5, True), ("nowy.pdf", 0, False)])
        before = len(self.entries())
        self.ok("signal")
        self.assertEqual(len(self.entries()), before, "the signal writes nothing")

    def test_the_list_gives_each_file_its_intake_and_the_kinds(self):
        foreign = self.foreign_intake()
        self.drop("oferta.pdf", b"v1")
        self.ok("intake")
        self.drop("kopia.pdf", b"v1")
        self.ok("intake")
        self.drop("jeszcze nie.md", "x")
        data = json.loads(self.ok("list", "--json").stdout)
        rows = {r["file"]: r for r in data["files"]}
        self.assertEqual(rows["kopia.pdf"]["intake"]["duplikat_ref"], rows["oferta.pdf"]["intake"]["id"])
        self.assertIsNone(rows["jeszcze nie.md"]["intake"])
        self.assertEqual(rows["oferta.pdf"]["intake"]["bajty"], 2)
        self.assertEqual([e["id"] for e in data["elsewhere"]], [foreign])
        self.assertEqual(data["station"], STATION)
        self.assertIn("technical-copy", [k["id"] for k in data["kinds"]])
        (self.inbox / "oferta.pdf").unlink()
        self.assertEqual([e["plik"] for e in json.loads(self.ok("list", "--json").stdout)["gone"]], ["oferta.pdf"])


class Source(Sandbox):
    E = ["--entities", "context/projects/KLIENT", "--by", "alice"]

    def test_a_repository_path(self):
        (self.root / "context/projects/KLIENT/archive/a.md").write_text("a", encoding="utf-8")
        self.assertEqual(self.ok("source", "context/projects/KLIENT/archive/a.md").stdout.strip(),
                         "context/projects/KLIENT/archive/a.md")
        self.assertEqual(self.run_inbox("source", "context/projects/KLIENT/archive/nie-ma.md").returncode, 1)

    def test_an_original_in_this_stations_store(self):
        self.drop("glos.m4a", b"glos")
        self.ok("intake")
        intake = self.intakes()["glos.m4a"]["id"]
        found = json.loads(self.ok("source", f"przyjecie:{intake}", "--json").stdout)
        self.assertEqual(found["where"], "inbox", "not settled yet: it waits in the inbox")
        self.ok("settle", "glos.m4a", "--kind", "recording", *self.E)
        self.assertEqual(Path(self.ok("source", f"przyjecie:{intake}").stdout.strip()).parent, self.store())
        found = json.loads(self.ok("source", f"przyjecie:{intake}", "--json").stdout)
        self.assertEqual(found["where"], "store")
        self.assertTrue(Path(found["path"]).exists())

    def test_an_original_on_another_station_is_named_not_opened(self):
        intake = self.append(f"typ: przyjecie\nencja: .\nplik: nagranie.m4a\nsuma: sha256:{'d' * 64}\nbajty: 9\n"
                             "stacja: macbook-bob\n")[0]
        self.append(f"typ: rozliczenie_przyjecia\nencja: context/projects/KLIENT\nprzyjecie_ref: {intake}\n"
                    "rodzaj: recording\nlos: w-magazynie-stacji\nprzez: bob\n")
        proc = self.run_inbox("source", f"przyjecie:{intake}")
        self.assertEqual(proc.returncode, 3)
        self.assertIn("station macbook-bob", proc.stdout)

    def test_a_deleted_duplicate_leads_to_its_original(self):
        self.drop("a.md", "same")
        self.ok("intake")
        self.drop("b.md", "same")
        self.ok("intake")
        dup = self.intakes()["b.md"]["id"]
        self.ok("settle", "b.md", "--kind", "duplicate", *self.E)
        found = json.loads(self.ok("source", f"przyjecie:{dup}", "--json").stdout)
        self.assertEqual((found["where"], found["via"]), ("inbox", f"przyjecie:{self.intakes()['a.md']['id']}"))

    def test_an_unknown_intake(self):
        self.assertEqual(self.run_inbox("source", "przyjecie:EV-20261009T070000.000Z-alice-abcd").returncode, 1)

    def test_a_path_the_dead_link_tool_retargets_still_resolves(self):
        # `zrodla` is read from the repository root here, while the dead link tool wrote a
        # retargeted entry relative to the note — the entry it repaired led nowhere (09.10).
        archive = "context/projects/KLIENT/archive"
        for name in ("rozmowa.md", "rozmowa-2.md"):
            (self.root / archive / name).write_text("transkrypt\n", encoding="utf-8")
        for note, old in (("a.md", "stara.md"), ("b.md", "inna-stara.md")):
            (self.root / "context/projects/KLIENT/data" / note).write_text(
                f"---\nzrodla:\n  - {archive}/{old}\n---\n", encoding="utf-8")
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(self.root)]
        subprocess.run([*git, "add", "context"], check=True, capture_output=True, **NO_WINDOW)
        subprocess.run([*git, "commit", "-qm", "notes"], check=True, capture_output=True, **NO_WINDOW)
        root = str(self.root)
        links = relink.scan(root, ["context/projects/KLIENT/data"])
        relink.retarget(root, links, [(f"{archive}/stara.md", f"{archive}/rozmowa.md"),  # NEW from the root
                                      (f"{archive}/inna-stara.md", "../archive/rozmowa-2.md")])  # from the note
        relink.apply(root, links, own=[], kinds=("retargeted",))
        for note, original in (("a.md", "rozmowa.md"), ("b.md", "rozmowa-2.md")):
            lines = (self.root / "context/projects/KLIENT/data" / note).read_text(encoding="utf-8").split("\n")
            entries = [target for _no, _start, _end, target in relink.header_targets(lines)]
            self.assertEqual(entries, [f"{archive}/{original}"])
            self.assertEqual(I.resolve_source(self.root, entries[0]),
                             (0, {"ref": entries[0], "where": "repository", "path": entries[0]}))


class Paste(Sandbox):
    TEXT = "Podsumowanie rozmowy z kontrahentem\r\n\r\n- termin: piątek\n- kwota do potwierdzenia\n"

    def test_the_text_is_kept_verbatim_and_taken_in_with_its_provenance(self):
        proc = self.ok("paste", "--by", "bob", "--source", "podsumowanie rozmowy z kontrahentem z poniedziałku",
                       "--sender", "alice", stdin=self.TEXT)
        files = [p for p in self.inbox.iterdir() if "wklejka" in p.name]
        self.assertEqual(len(files), 1)
        self.assertRegex(files[0].name, r"^\d{4}-\d{2}-\d{2}-wklejka-podsumowanie-rozmowy-z-kontrahentem\.md$")
        self.assertEqual(files[0].read_bytes(), self.TEXT.encode("utf-8"), "verbatim, no header of its own")
        entry = self.intakes()[files[0].name]
        self.assertIn(entry["id"], proc.stdout)
        self.assertEqual((entry["zrodlo"], entry["opis"], entry["nadawca"]),
                         ("wklejka", "podsumowanie rozmowy z kontrahentem z poniedziałku", "alice"))
        self.assertIn("-bob-", entry["id"], "the person who pasted is the writer")

    def test_a_refused_paste_leaves_nothing_behind(self):
        for args in (["--by", "bob", "--source", "pierwsza linia\ndruga"],
                     ["--by", "bob", "--source", "ok", "--sender", "ktos-obcy"],
                     ["--by", "agent", "--source", "ok"]):
            with self.subTest(args):
                proc = self.run_inbox("paste", *args, stdin=self.TEXT)
                self.assertEqual(proc.returncode, 1, proc.stdout)
                self.assertEqual([p.name for p in self.inbox.iterdir()], ["README.md"])
        self.assertEqual(self.entries(), [])
        self.assertEqual(self.run_inbox("paste", "--by", "bob", "--source", "x", stdin="  \n").returncode, 1)

    def test_a_second_paste_on_the_same_day_gets_its_own_name(self):
        self.ok("paste", "--by", "alice", "--source", "notatka", "--slug", "pomysl", stdin="jeden")
        self.ok("paste", "--by", "alice", "--source", "notatka", "--slug", "pomysl", stdin="dwa")
        names = sorted(p.name[len("2026-10-09"):] for p in self.inbox.iterdir() if "wklejka" in p.name)
        self.assertEqual(names, ["-wklejka-pomysl-2.md", "-wklejka-pomysl.md"])


class SameMeeting(Sandbox):
    """A second pull of one meeting (2026-12-05): two exports of the same meeting differ byte for byte, so the checksum
    does not catch them; the meeting the transcript script names does — against earlier intakes, and against a
    transcript kept in the repository that came by another way."""
    MEETING = "claude-meetings:00000000-0000-7000-8000-000000000001"
    E = ["--entities", "context/projects/KLIENT", "--by", "alice"]
    KEPT = "context/projects/KLIENT/archive/2026-12-04-przeglad-transkrypt.md"

    def pull(self, text: str, meeting: str | None = MEETING, slug: str = "spotkanie") -> str:
        args = ["paste", "--by", "alice", "--source", "claude-meetings · spotkanie x · 2026-12-04 · Przegląd",
                "--slug", slug]
        if meeting:
            args += ["--meeting", meeting]
        self.ok(*args, stdin=text)
        return max(self.entries(I.INTAKE), key=lambda e: e.id).data["plik"]

    def keep(self, rel: str, text: str) -> None:
        """A file another person committed — tracked by git, never through this inbox."""
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))   # bytes: a text-mode write on Windows would add carriage returns
        subprocess.run(["git", "-C", str(self.root), "add", "--", rel], check=True, capture_output=True, **NO_WINDOW)

    def kept_transcript(self, meeting_id: str = "00000000-0000-7000-8000-000000000001") -> None:
        self.keep(self.KEPT, "---\nkind: transcript\ndate: 2026-12-04\nmeeting_source: claude-meetings\n"
                             f"meeting_id: {meeting_id}\n---\n\n# Przegląd\n\nPrzemek: dzień dobry\n")

    def test_a_second_pull_of_the_same_meeting_is_a_duplicate_of_the_first(self):
        first = self.pull("# Przegląd\n\nRoom: dzień dobry\n", slug="pierwsze")
        second = self.pull("# Przegląd — eksport 2\n\nPaweł: dzień dobry\n", slug="drugie")
        other = self.pull("# Inne spotkanie\n", meeting="claude-meetings:inne-1", slug="inne")
        found = self.intakes()
        self.assertEqual(found[first]["spotkanie"], self.MEETING)
        self.assertNotIn("duplikat_ref", found[first])
        self.assertEqual(found[second]["duplikat_ref"], found[first]["id"])
        self.assertNotIn("duplikat_ref", found[other])
        # A duplicate need not be deleted — the person may keep the second export — but may be, its original kept.
        out = self.ok("settle", second, "--kind", "duplicate", *self.E).stdout
        self.assertIn(f"zrodla: przyjecie:{found[first]['id']}", out)
        self.assertTrue((self.inbox / first).exists())
        self.assertIn("0 errors", self.validate())

    def test_an_intake_from_before_the_field_is_known_by_the_description_the_transcript_script_gave_it(self):
        self.append("typ: przyjecie\nencja: .\nplik: 2026-12-04-wklejka-stare.md\nsuma: sha256:" + "c" * 64 +
                    "\nbajty: 10\nzrodlo: wklejka\n"
                    "opis: claude-meetings · spotkanie 00000000-0000-7000-8000-000000000001 · 2026-12-04 · Przegląd\n")
        old = self.intakes()["2026-12-04-wklejka-stare.md"]["id"]
        again = self.pull("# Przegląd\n\nkolejny eksport\n")
        self.assertEqual(self.intakes()[again]["duplikat_ref"], old)
        listed = {f["file"]: f["intake"] for f in json.loads(self.ok("list", "--json").stdout)["files"]}
        self.assertEqual(listed[again]["spotkanie"], self.MEETING)

    def test_a_transcript_kept_in_the_repository_by_another_way_is_named_and_checked(self):
        self.kept_transcript()
        copy = self.pull("# Przegląd\n\nRoom: inne słowa tej samej rozmowy\n")
        intake = self.intakes()[copy]["id"]
        self.assertNotIn("duplikat_ref", self.intakes()[copy], "no other intake of the meeting")
        proc = self.run_inbox("settle", copy, "--kind", "duplicate", *self.E)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("--original <path>", proc.stderr)
        self.assertIn(self.KEPT, self.ok("settle", copy, "--kind", "duplicate", "--original", self.KEPT, "--dry-run",
                                         *self.E).stdout)
        self.assertTrue((self.inbox / copy).exists(), "a dry run moves nothing")
        out = self.ok("settle", copy, "--kind", "duplicate", "--original", self.KEPT, *self.E).stdout
        self.assertIn(f"zrodla: {self.KEPT}", out)
        self.assertFalse((self.inbox / copy).exists())
        s = self.entries(I.SETTLEMENT)[0].data
        self.assertEqual((s["los"], s["rodzaj"], s["duplikat_pliku"]), ("usuniety", "duplicate", self.KEPT))
        self.assertEqual(self.ok("source", f"przyjecie:{intake}").stdout.strip(), self.KEPT)
        self.assertIn("0 errors, 0 warnings", self.validate())

    def test_the_line_the_transcript_script_writes_names_the_meeting_too(self):
        self.keep(self.KEPT, "# Przegląd\n\nData spotkania: 2026-12-04 15:09 (UTC+01:00)\n"
                             "Źródło: claude-meetings, spotkanie 00000000-0000-7000-8000-000000000001\n\n---\n\ntreść\n")
        copy = self.pull("# Przegląd\n\neksport z innej stacji\n")
        self.ok("settle", copy, "--kind", "duplicate", "--original", self.KEPT, *self.E)
        self.assertFalse((self.inbox / copy).exists())

    def test_an_original_that_is_not_kept_or_not_the_same_meeting_is_refused(self):
        copy = self.pull("# Przegląd\n\nRoom: dzień dobry\n")
        cases = {
            "nie-ma.md": "no such file",
            f"inbox/{copy}": "not inside inbox/",
            "../poza.md": "without `..`",
        }
        loose = self.root / "context/projects/KLIENT/archive/luzem.md"
        loose.write_text("---\nmeeting_source: claude-meetings\nmeeting_id: 00000000-0000-7000-8000-000000000001\n---\n",
                         encoding="utf-8")
        cases["context/projects/KLIENT/archive/luzem.md"] = "git does not track it"
        self.kept_transcript(meeting_id="inne-spotkanie")
        cases[self.KEPT] = "does not name the meeting"
        for original, reason in cases.items():
            with self.subTest(original):
                proc = self.run_inbox("settle", copy, "--kind", "duplicate", "--original", original, *self.E)
                self.assertEqual(proc.returncode, 1, proc.stdout)
                self.assertIn(reason, proc.stderr)
                self.assertTrue((self.inbox / copy).exists())
        self.assertEqual(self.entries(I.SETTLEMENT), [], "a refusal writes nothing")
        # --original belongs to a deletion only.
        proc = self.run_inbox("settle", copy, "--kind", "transcript", "--to", "context/projects/KLIENT/archive/t.md",
                              "--original", self.KEPT, *self.E)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("--original", proc.stderr)

    def test_without_a_meeting_only_the_same_content_makes_a_kept_file_an_original(self):
        self.keep("context/projects/KLIENT/data/oferta.md", "oferta v1\n")
        self.drop("oferta.md", "oferta v1\n")
        self.drop("inna.md", "oferta v2\n")
        self.ok("intake")
        self.ok("settle", "oferta.md", "--kind", "duplicate", "--original", "context/projects/KLIENT/data/oferta.md", *self.E)
        proc = self.run_inbox("settle", "inna.md", "--kind", "duplicate", "--original",
                              "context/projects/KLIENT/data/oferta.md", *self.E)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("names no meeting", proc.stderr)
        self.assertTrue((self.inbox / "inna.md").exists())

    def test_a_malformed_meeting_is_refused_with_nothing_left_behind(self):
        for bad in ("01a24157", "Claude:01a", "claude-meetings:a b"):
            with self.subTest(bad):
                proc = self.run_inbox("paste", "--by", "alice", "--source", "x", "--meeting", bad, stdin="treść")
                self.assertEqual(proc.returncode, 1)
                self.assertIn("--meeting", proc.stderr)
        self.assertEqual([p.name for p in self.inbox.iterdir()], ["README.md"])
        self.assertEqual(self.entries(), [])


class Migrate(Sandbox):
    def setUp(self):
        super().setUp()
        shutil.rmtree(self.inbox)
        (self.root / "context/projects/KLIENT/inbox").mkdir()
        (self.root / "context/projects/KLIENT/inbox/.gitkeep").write_text("", encoding="utf-8")
        badania = self.root / "context/projects/MEDIA/inbox/Zrzuty klientki/cel"
        badania.mkdir(parents=True)
        (badania / "ekran 1.png").write_bytes(b"png")
        (self.root / "context/projects/MEDIA/inbox/pomysl.md").write_text("temat", encoding="utf-8")
        (self.root / "context/projects/MEDIA/archive/inbox").mkdir(parents=True)
        (self.root / "context/projects/MEDIA/archive/inbox/stary.md").write_text("x", encoding="utf-8")

    def test_dry_run_lists_and_changes_nothing(self):
        out = self.ok("migrate", "--dry-run").stdout
        self.assertIn("would remove context/projects/KLIENT/inbox (holds only .gitkeep)", out)
        self.assertIn("would move context/projects/MEDIA/inbox/Zrzuty klientki → inbox/Zrzuty klientki (1 file)", out)
        self.assertIn("would move context/projects/MEDIA/inbox/pomysl.md → inbox/pomysl.md", out)
        self.assertNotIn("archive/inbox", out)
        self.assertTrue((self.root / "context/projects/KLIENT/inbox/.gitkeep").exists())
        self.assertFalse(self.inbox.exists())

    def test_migration_moves_files_and_never_overwrites(self):
        self.inbox.mkdir()
        (self.inbox / "pomysl.md").write_text("inny", encoding="utf-8")
        self.ok("migrate")
        self.assertFalse((self.root / "context/projects/KLIENT/inbox").exists())
        self.assertFalse((self.root / "context/projects/MEDIA/inbox").exists())
        self.assertEqual((self.inbox / "pomysl.md").read_text(encoding="utf-8"), "inny")
        self.assertEqual((self.inbox / "MEDIA-pomysl.md").read_text(encoding="utf-8"), "temat")
        self.assertTrue((self.inbox / "Zrzuty klientki/cel/ekran 1.png").exists())
        self.assertTrue((self.root / "context/projects/MEDIA/archive/inbox/stary.md").exists())
        self.assertIn("nothing to migrate", self.ok("migrate").stdout)


class Configuration(unittest.TestCase):
    def test_the_shipped_list_deletes_only_duplicates_and_technical_copies(self):
        cfg = I.load_config()
        self.assertEqual(sorted(k.id for k in cfg.kinds.values() if k.fate == "deleted"), ["duplicate", "technical-copy"])
        self.assertEqual(cfg.technical_copy, L.load_contract()["technical_copy_kind"])
        self.assertTrue(cfg.kinds["recording"].large_file)
        self.assertEqual(cfg.threshold_bytes, 10 * 1024 * 1024)
        self.assertNotIn("nieznany", cfg.kinds, "no default kind")

    def test_a_list_deleting_anything_else_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            text = I.CONFIG_PATH.read_text(encoding="utf-8").replace(
                "  - id: note\n    name: notatka człowieka, pomysł\n    recognition: krótki tekst bez nadawcy z zewnątrz; wklejka\n"
                "    extensions: [.md, .txt]\n    fate: kept",
                "  - id: note\n    name: notatka człowieka, pomysł\n    recognition: krótki tekst bez nadawcy z zewnątrz; wklejka\n"
                "    extensions: [.md, .txt]\n    fate: deleted")
            self.assertIn("fate: deleted\n    place: \"`archive/` encji; wklejka", text, "the fixture edit applied")
            path.write_text(text, encoding="utf-8")
            with self.assertRaises(I.ConfigError) as caught:
                I.load_config(path)
            self.assertIn("kind note: deleted with no duplicate behind it", str(caught.exception))

    def test_the_old_name_of_the_large_file_flag_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            text = I.CONFIG_PATH.read_text(encoding="utf-8")
            self.assertEqual(text.count("    large_file: true\n"), 1)
            path.write_text(text.replace("    large_file: true\n", "    zawsze_magazyn: true\n"), encoding="utf-8")
            with self.assertRaises(I.ConfigError) as caught:
                I.load_config(path)
            self.assertIn("kind recording: `zawsze_magazyn` is now `large_file`", str(caught.exception))

    def test_a_kind_with_the_polish_keys_is_refused_by_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            text = I.CONFIG_PATH.read_text(encoding="utf-8")
            self.assertEqual(text.count("    large_file: true\n"), 1)
            path.write_text(text.replace("    large_file: true\n", "    duzy_plik: true\n"), encoding="utf-8")
            with self.assertRaises(I.ConfigError) as caught:
                I.load_config(path)
            self.assertIn("kind recording: renamed keys — `duzy_plik` is now `large_file`", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
