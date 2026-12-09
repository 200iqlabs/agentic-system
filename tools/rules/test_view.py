"""Tests for view.py --compact, --index and --session — run: tools/py -m unittest tools/rules/test_view.py"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent

RULE = """\
  - id: regula-{n}
    content: Reguła numer {n} — {pad}
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: ŚCIEŻKA-WYJĄTKU-{n}
    source_signal:
      kind: decision
      source: test
    home: foundation
    state: {state}
    counter: 1
"""


class CompactViewTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        rules = "".join(RULE.format(n=n, pad="x" * 300, state="refused" if n == 0 else "accepted")
                        for n in range(30))
        (self.root / "rules.yaml").write_text(
            "schema: rule-store/1\nhome: foundation\ncovering_role: unsettled\n"
            "last_updated: 2026-09-28\nrules:\n" + rules, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_view(self, *args: str) -> str:
        return subprocess.run(
            [sys.executable, str(HERE / "view.py"), "--root", str(self.root), *args],
            capture_output=True, text=True, encoding="utf-8", check=True,
        ).stdout

    def test_compact_leaves_out_exception_paths_and_refused(self):
        out = self.run_view("--compact", "--state", "accepted", "--state", "proposed")
        self.assertIn("Reguła numer 29", out)
        self.assertNotIn("ŚCIEŻKA-WYJĄTKU", out)
        self.assertNotIn("Reguła numer 0 ", out)

    def test_max_chars_is_never_exceeded_and_names_what_was_cut(self):
        out = self.run_view("--compact", "--state", "accepted", "--max-chars", "3000")
        self.assertLessEqual(len(out), 3000)
        self.assertIn("więcej — nie zmieściły się", out)
        self.assertIn("view.py --home foundation", out)

    def test_no_cut_note_when_everything_fits(self):
        out = self.run_view("--compact", "--state", "accepted", "--max-chars", "100000")
        self.assertNotIn("więcej —", out)

    def test_stats_count_what_the_limit_cut(self):
        import json
        stats = json.loads(self.run_view("--compact", "--state", "accepted", "--max-chars", "3000", "--stats"))
        view = self.run_view("--compact", "--state", "accepted", "--max-chars", "3000")
        self.assertEqual(stats["homes"], ["foundation"])
        self.assertEqual(stats["rules"], 29)
        self.assertEqual(stats["shown"], sum(1 for line in view.splitlines()
                                             if line.startswith("- ") and not line.startswith("- …")))
        self.assertEqual(stats["cut"], 29 - stats["shown"])
        self.assertGreater(stats["cut"], 0)
        self.assertEqual((stats["chars"], stats["limit"], stats["room"]), (len(view), 3000, None))

    def test_stats_room_when_nothing_is_cut(self):
        import json
        whole = len(self.run_view("--compact", "--state", "accepted"))
        stats = json.loads(self.run_view("--compact", "--state", "accepted", "--max-chars", str(whole + 2000), "--stats"))
        self.assertEqual(stats["cut"], 0)
        self.assertGreaterEqual(stats["room"], 4)  # about 2 000 characters for rules of about 330
        self.assertLessEqual(stats["room"], 6)


ORDERED = """\
  - id: {rid}
    content: Treść {rid}. Zdanie dopełniające tak, żeby jedna reguła była dłuższa niż wiersz o cięciu widoku, jak w prawdziwych magazynach.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: decision
      source: test
    home: foundation
    state: accepted
    counter: {count}
{extra}"""


class OrderTest(unittest.TestCase):
    """Raised by hand first, in the order of the file; then by counter, highest first; ties in
    the order of the file — in the compact view, the light one and the full one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        rules = [("raz-a", 1, ""), ("trzy", 3, ""), ("raz-b", 1, ""), ("dwa", 2, ""),
                 ("podniesiona", 1, "    on_top: true\n"), ("raz-c", 1, "    on_top: false\n")]
        (self.root / "rules.yaml").write_text(
            "schema: rule-store/1\nhome: foundation\ncovering_role: unsettled\n"
            "last_updated: 2026-10-06\nrules:\n"
            + "".join(ORDERED.format(rid=r, count=c, extra=e) for r, c, e in rules), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def ids(self, *args: str) -> list[str]:
        out = subprocess.run([sys.executable, str(HERE / "view.py"), "--root", str(self.root), *args],
                             capture_output=True, text=True, encoding="utf-8", check=True).stdout
        return [line.rsplit("`", 2)[-2] for line in out.splitlines() if line.startswith("- ")]

    def test_compact_light_and_full_views_share_the_order(self):
        expected = ["podniesiona", "trzy", "dwa", "raz-a", "raz-b", "raz-c"]
        self.assertEqual(self.ids("--compact"), expected)
        self.assertEqual(self.ids(), expected)
        self.assertEqual(self.ids("--full"), expected)

    def test_the_limit_cuts_the_rules_least_often_met(self):
        def view(*args: str) -> str:
            return subprocess.run([sys.executable, str(HERE / "view.py"), "--root", str(self.root), "--compact",
                                   *args], capture_output=True, text=True, encoding="utf-8", check=True).stdout

        limit = len(view()) - 1  # one character short of the whole view
        out = view("--max-chars", str(limit))
        self.assertLessEqual(len(out), limit)
        self.assertIn("`podniesiona`", out)
        self.assertNotIn("`raz-c`", out)
        self.assertIn("więcej — nie zmieściły się", out)

    def test_full_view_says_which_rule_was_raised(self):
        out = subprocess.run([sys.executable, str(HERE / "view.py"), "--root", str(self.root), "--full",
                              "--id", "podniesiona", "--id", "raz-c"], capture_output=True, text=True, encoding="utf-8",
                             check=True).stdout
        self.assertEqual(out.count("Na górze widoku"), 1)


EMPTY_STORE = ("schema: rule-store/1\nhome: {home}\ncovering_role: unsettled\n"
               "last_updated: 2026-10-09\nrules: []\n")


class FixedHomesTest(unittest.TestCase):
    """A view of only the homes that bind in every session reads their fixed paths without walking
    the repository; a fixed path that is missing or holds another home falls back to discovery."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.write("rules.yaml", "foundation")
        self.write("company/rules.yaml", "company")
        sys.path.insert(0, str(HERE))
        import store
        import view
        self.store, self.view = store, view
        self.real_discover = store.discover
        self.walks = 0

        def counting(root):
            self.walks += 1
            return self.real_discover(root)

        store.discover = counting

    def tearDown(self):
        self.store.discover = self.real_discover
        sys.path.remove(str(HERE))
        self.tmp.cleanup()

    def write(self, rel: str, home: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(EMPTY_STORE.format(home=home), encoding="utf-8")

    def homes(self, *homes: str) -> list[str]:
        return [s.home for s in self.view.load_homes(self.root, [], list(homes))]

    def test_the_homes_of_every_session_are_read_without_a_walk(self):
        self.assertEqual(self.homes("company", "foundation"), ["foundation", "company"])
        self.assertEqual(self.homes("foundation"), ["foundation"])
        self.assertEqual(self.walks, 0)

    def test_another_home_is_discovered(self):
        self.write("SPRZEDAZ/rules.yaml", "SPRZEDAZ")
        self.assertEqual(self.homes("SPRZEDAZ"), ["SPRZEDAZ"])
        self.assertEqual(self.walks, 1)

    def test_a_fixed_path_holding_another_home_falls_back_to_discovery(self):
        self.write("company/rules.yaml", "inny")
        self.write("x/rules.yaml", "company")
        self.assertEqual(self.homes("company"), ["company"])
        self.assertEqual(self.walks, 1)

    def test_a_missing_fixed_path_falls_back_to_discovery(self):
        (self.root / "company" / "rules.yaml").unlink()
        self.assertEqual(self.homes("company"), [])
        self.assertEqual(self.walks, 1)


SESSION_RULE = """\
  - id: {rid}
    content: '{content}'
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: decision
      source: test
    home: foundation
    state: {state}
    counter: {count}
"""


def store_text(rules: list[tuple]) -> str:
    """A foundation store from (id, content, state, counter) tuples."""
    return ("schema: rule-store/1\nhome: foundation\ncovering_role: unsettled\nlast_updated: 2026-11-14\nrules:\n"
            + "".join(SESSION_RULE.format(rid=r, content=c, state=s, count=n) for r, c, s, n in rules))


def long_rule(n: int, state: str = "accepted", count: int = 1, word: str = "Treść") -> tuple:
    return (f"regula-{n:02d}", f"{word} reguły {n}: " + "zdanie dopełniające " * 12, state, count)


class IndexTest(unittest.TestCase):
    """--index: the rules whose content does not fit are named by id, and the limit still holds."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        rules = [long_rule(n) for n in range(30)]
        rules[25] = long_rule(25, state="proposed")
        (self.root / "rules.yaml").write_text(store_text(rules), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_view(self, *args: str) -> str:
        return subprocess.run([sys.executable, str(HERE / "view.py"), "--root", str(self.root), "--compact", *args],
                              capture_output=True, text=True, encoding="utf-8", check=True).stdout

    def test_every_rule_is_named_within_the_limit(self):
        out = self.run_view("--max-chars", "3000", "--index")
        self.assertLessEqual(len(out), 3000)
        for n in range(30):
            self.assertIn(f"`regula-{n:02d}`", out)
        self.assertIn("Bez treści, tylko nazwą — ", out)
        self.assertNotIn("nie zmieściły się", out)
        self.assertIn("💡`regula-25`", out)  # a proposal keeps its mark in the index

    def test_stats_count_the_rules_named_by_id(self):
        stats = json.loads(self.run_view("--max-chars", "3000", "--index", "--stats"))
        view = self.run_view("--max-chars", "3000", "--index")
        full = sum(1 for line in view.splitlines() if line.startswith("- ") and not line.startswith("- Bez treści"))
        self.assertEqual(stats["shown"], full)
        self.assertGreater(stats["indexed"], 0)
        self.assertEqual(stats["indexed"], stats["cut"])
        self.assertEqual(stats["shown"] + stats["indexed"], stats["rules"])
        self.assertEqual(stats["chars"], len(view))

    def test_ids_that_do_not_fit_fall_back_to_the_plain_cut(self):
        out = self.run_view("--max-chars", "700", "--index")
        self.assertLessEqual(len(out), 700)
        self.assertIn("nie zmieściły się", out)
        self.assertNotIn("Bez treści", out)

    def test_nothing_changes_when_everything_fits(self):
        self.assertEqual(self.run_view("--max-chars", "100000", "--index"), self.run_view("--max-chars", "100000"))


class Transcript:
    """A conversation's transcript as Claude Code writes it: one compact JSON entry per line, `parentUuid` first."""

    def __init__(self, path: Path):
        self.path = path
        self.newest = None
        self.count = 0
        self.path.write_text("", encoding="utf-8")

    def add(self, entry: dict, parent="newest") -> str:
        self.count += 1
        uid = f"00000000-0000-4000-8000-{self.count:012d}"
        line = {"parentUuid": self.newest if parent == "newest" else parent, "isSidechain": False, **entry,
                "uuid": uid, "timestamp": "2026-11-14T22:00:00.000Z"}
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n")
        self.newest = uid
        return uid

    def message(self, text: str = "dalej", parent="newest") -> str:
        return self.add({"type": "user", "message": {"role": "user", "content": text}}, parent)

    def hook_output(self, text: str, source: str = "startup") -> str:
        # the harness keeps the hook's stdout without its closing newline
        return self.add({"type": "attachment", "attachment": {
            "type": "hook_success", "hookName": f"SessionStart:{source}", "hookEvent": "SessionStart",
            "content": text.rstrip("\n"), "stdout": text, "exitCode": 0, "command": "view.py"}})

    def boundary(self) -> str:
        previous, self.newest = self.newest, None
        return self.add({"type": "system", "subtype": "compact_boundary", "content": "Conversation compacted",
                         "logicalParentUuid": previous}, parent=None)


class SessionViewTest(unittest.TestCase):
    """--session: the whole view at a start, only what changed at a resume the transcript proves, and the whole
    view whenever the state is missing, broken or not proven."""

    LIMIT = "3500"   # about eleven of the sixteen rules with their content, the rest by id

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.rules = [long_rule(n, count=30 - n) for n in range(16)]
        self.write_store()
        self.transcripts: dict[str, Transcript] = {}

    def tearDown(self):
        self.tmp.cleanup()

    def write_store(self) -> None:
        (self.root / "rules.yaml").write_text(store_text(self.rules), encoding="utf-8")

    def transcript(self, session: str) -> Transcript:
        if session not in self.transcripts:
            self.transcripts[session] = Transcript(self.root / f"{session}.jsonl")
            self.transcripts[session].message("pierwsza wiadomość")
        return self.transcripts[session]

    def argv(self, *extra: str) -> list[str]:
        return [sys.executable, str(HERE / "view.py"), "--root", str(self.root), "--state", "accepted",
                "--state", "proposed", "--compact", "--max-chars", self.LIMIT, "--index", "--session",
                "--state-dir", str(self.state), *extra]

    def hook(self, session: str, source: str, *extra: str, record: bool = True) -> str:
        """Run the hook as the harness does, and — unless told otherwise — add its output to the transcript."""
        transcript = self.transcript(session)
        event = {"session_id": session, "transcript_path": str(transcript.path), "source": source,
                 "hook_event_name": "SessionStart", "cwd": str(self.root)}
        proc = subprocess.run(self.argv(*extra), input=json.dumps(event).encode("utf-8"), capture_output=True,
                              check=True, timeout=60)
        self.assertNotIn(b"\r", proc.stdout)
        out = proc.stdout.decode("utf-8")
        if record and out:
            transcript.hook_output(out, source)
        if record:
            transcript.message()
        return out

    def plain(self) -> str:
        return subprocess.run([sys.executable, str(HERE / "view.py"), "--root", str(self.root), "--state", "accepted",
                               "--state", "proposed", "--compact", "--max-chars", self.LIMIT, "--index"],
                              capture_output=True, text=True, encoding="utf-8", check=True).stdout

    def test_a_start_prints_the_whole_view_and_keeps_its_state(self):
        self.assertEqual(self.hook("s1", "startup"), self.plain())
        self.assertTrue((self.state / "s1--foundation.json").is_file())

    def test_a_resume_with_nothing_changed_prints_nothing(self):
        self.hook("s1", "startup")
        self.assertEqual(self.hook("s1", "resume"), "")
        self.assertEqual(self.hook("s1", "resume"), "")

    def test_a_resume_prints_only_new_and_changed_rules(self):
        self.hook("s1", "startup")
        self.rules[0] = long_rule(0, count=30, word="Zmieniona treść")
        self.rules.append(("nowa-regula", "Nowa reguła, której rozmowa nie widziała.", "proposed", 1))
        self.write_store()
        out = self.hook("s1", "resume")
        self.assertIn("zmiany od widoku z", out)
        self.assertIn("Zmieniona treść reguły 0", out)
        self.assertIn("💡 Nowa reguła, której rozmowa nie widziała. `nowa-regula`", out)
        self.assertNotIn("`regula-01`", out)
        self.assertLess(len(out), len(self.plain()))
        # the next resume counts on the changes it printed, and has nothing to add
        self.assertEqual(self.hook("s1", "resume"), "")

    def test_a_changed_rule_seen_only_by_name_is_not_repeated(self):
        self.hook("s1", "startup")
        self.rules[15] = long_rule(15, count=15, word="Inna treść")   # the last rule: in the index, by id only
        self.write_store()
        self.assertIn("`regula-15`", self.plain().splitlines()[-1])
        self.assertEqual(self.hook("s1", "resume"), "")

    def test_a_resume_names_the_rules_that_stopped_binding(self):
        self.hook("s1", "startup")
        rid, content, _, count = self.rules[2]
        self.rules[2] = (rid, content, "refused", count)
        self.write_store()
        out = self.hook("s1", "resume")
        self.assertIn("Przestały wiązać — odrzucone, wycofane albo usunięte z magazynu: `regula-02`", out)

    def test_a_withdrawn_rule_stops_binding_and_its_successor_is_new(self):
        self.hook("s1", "startup")
        rid, content, _, count = self.rules[1]
        text = store_text(self.rules)
        old = SESSION_RULE.format(rid=rid, content=content, state="accepted", count=count)
        ended = old.replace("state: accepted", "state: withdrawn") + "    withdrawn_on: 2026-11-18\n" \
            "    replaced_by: [nastepczyni]\n"
        successor = SESSION_RULE.format(rid="nastepczyni", content="Następczyni drugiej reguły.", state="accepted",
                                        count=count) + f"    replaces: [{rid}]\n"
        (self.root / "rules.yaml").write_text(text.replace(old, ended + successor), encoding="utf-8")
        out = self.hook("s1", "resume")
        self.assertIn("Przestały wiązać — odrzucone, wycofane albo usunięte z magazynu: `regula-01`", out)
        self.assertIn("Następczyni drugiej reguły. `nastepczyni`", out)

    def test_no_state_gives_the_whole_view(self):
        self.assertEqual(self.hook("s1", "resume"), self.plain())

    def test_a_broken_state_gives_the_whole_view_and_is_written_anew(self):
        self.hook("s1", "startup")
        path = self.state / "s1--foundation.json"
        for broken in ("{nie json", "[]", json.dumps({"version": 99})):
            path.write_text(broken, encoding="utf-8")
            self.assertEqual(self.hook("s1", "resume"), self.plain())
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["version"], 1)

    def test_a_state_of_another_view_gives_the_whole_view(self):
        self.hook("s1", "startup")
        self.LIMIT = "5000"
        self.assertEqual(self.hook("s1", "resume"), self.plain())

    def test_an_output_missing_from_the_transcript_gives_the_whole_view(self):
        # the hook printed, but the harness never added it — cut by the deadline, say
        self.hook("s1", "startup", record=False)
        self.transcript("s1").message()
        self.assertEqual(self.hook("s1", "resume"), self.plain())

    def test_a_compaction_start_prints_the_whole_view(self):
        self.hook("s1", "startup")
        self.transcript("s1").boundary()
        self.assertEqual(self.hook("s1", "compact"), self.plain())
        # what the compaction start printed is proven after the boundary
        self.assertEqual(self.hook("s1", "resume"), "")

    def test_a_compaction_the_hook_did_not_see_gives_the_whole_view(self):
        self.hook("s1", "startup")
        transcript = self.transcript("s1")
        transcript.boundary()
        transcript.message("po kompakcji")
        self.assertEqual(self.hook("s1", "resume"), self.plain())

    def test_a_rewound_branch_does_not_count(self):
        transcript = self.transcript("s1")
        self.hook("s1", "startup")
        fork_point = transcript.newest
        self.rules.append(("nowa-regula", "Nowa reguła.", "accepted", 1))
        self.write_store()
        self.assertIn("`nowa-regula`", self.hook("s1", "resume"))
        # the person rewinds to before that resume: the newest entry continues from the fork point
        transcript.message("inna gałąź", parent=fork_point)
        self.rules.append(("druga-nowa", "Druga nowa reguła.", "accepted", 1))
        self.write_store()
        self.assertEqual(self.hook("s1", "resume"), self.plain())

    def test_two_sessions_at_once_keep_their_own_state(self):
        self.hook("a", "startup")
        self.rules.append(("nowa-regula", "Nowa reguła.", "accepted", 1))
        self.write_store()
        self.hook("b", "startup")                 # b starts after the change: its whole view holds the new rule
        self.assertIn("`nowa-regula`", self.hook("a", "resume"))
        self.assertEqual(self.hook("b", "resume"), "")
        self.assertEqual({p.name for p in self.state.glob("*.json")}, {"a--foundation.json", "b--foundation.json"})

    def test_many_starts_of_one_session_at_once_leave_a_whole_state(self):
        transcript = self.transcript("s1")
        event = json.dumps({"session_id": "s1", "transcript_path": str(transcript.path), "source": "startup"})
        procs = [subprocess.Popen(self.argv(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                 for _ in range(8)]
        for proc in procs:
            out, _ = proc.communicate(event.encode("utf-8"), timeout=60)
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(out.decode("utf-8"), self.plain())
        self.assertEqual(json.loads((self.state / "s1--foundation.json").read_text(encoding="utf-8"))["version"], 1)
        self.assertEqual(list(self.state.glob("*.tmp")), [])

    def test_a_stdin_that_never_ends_gives_the_whole_view_without_state(self):
        proc = subprocess.Popen(self.argv(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            proc.wait(timeout=30)                    # stdin stays open: the view must not wait for it
            out = proc.stdout.read()
        finally:
            proc.kill()
            proc.stdin.close()
            proc.stdout.close()
            proc.stderr.close()
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(out.decode("utf-8"), self.plain())
        self.assertFalse(self.state.exists())

    def test_stats_beside_session_read_no_input(self):
        proc = subprocess.Popen(self.argv("--stats"), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        out = proc.stdout.readline()                # answered while stdin is still open
        proc.stdin.close()
        proc.wait(timeout=30)
        self.assertEqual(json.loads(out)["homes"], ["foundation"])
        self.assertFalse(self.state.exists())

    def test_a_state_folder_that_cannot_be_written_still_prints_the_view(self):
        self.state.write_text("to plik, nie folder", encoding="utf-8")
        self.assertEqual(self.hook("s1", "startup"), self.plain())

    def test_a_session_id_that_is_not_plain_keeps_no_state(self):
        self.assertEqual(self.hook("../poza", "startup"), self.plain())
        self.assertFalse(self.state.exists())


WITHDRAWN_STORE = """\
schema: rule-store/1
home: foundation
covering_role: unsettled
last_updated: 2026-11-18
rules:
  - id: stara-regula
    content: Stara treść, która przestała wiązać.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: operator-correction
      source: Pierwsze wystąpienie, 2026-09-01.
      last: Ostatnie wystąpienie, 2026-11-10.
    home: foundation
    state: withdrawn
    counter: 7
    withdrawn_on: 2026-11-18
    replaced_by: [nowa-pierwsza, nowa-druga]
  - id: nowa-pierwsza
    content: Pierwsza następczyni.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: operator-correction
      source: Pierwsze wystąpienie, 2026-09-01.
    home: foundation
    state: accepted
    counter: 7
    replaces: [stara-regula]
  - id: nowa-druga
    content: Druga następczyni.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: operator-correction
      source: Pierwsze wystąpienie, 2026-09-01.
    home: foundation
    state: proposed
    counter: 7
    replaces: [stara-regula]
  - id: skonczona
    content: Reguła bez następcy.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: incident
      source: test
    home: foundation
    state: withdrawn
    counter: 1
    withdrawn_on: 2026-11-17
    replaced_by: []
    withdrawn_reason: Praktyka poszła inaczej.
"""


class WithdrawnViewTest(unittest.TestCase):
    """A withdrawn rule: never in a compact view unasked, shown with its state and
    successors when asked by id, counted apart in the light view."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "rules.yaml").write_text(WITHDRAWN_STORE, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_view(self, *args: str) -> str:
        return subprocess.run([sys.executable, str(HERE / "view.py"), "--root", str(self.root), *args],
                              capture_output=True, text=True, encoding="utf-8", check=True).stdout

    def test_the_hook_view_never_shows_a_withdrawn_rule(self):
        for args in (("--home", "foundation", "--state", "accepted", "--state", "proposed", "--compact", "--max-chars",
                      "9500", "--index"),
                     ("--home", "foundation", "--compact", "--max-chars", "9500", "--index"),
                     ("--compact",)):
            with self.subTest(args=args):
                out = self.run_view(*args)
                self.assertNotIn("stara-regula", out)
                self.assertNotIn("skonczona", out)
                self.assertIn("Pierwsza następczyni. `nowa-pierwsza`", out)
                self.assertIn("💡 Druga następczyni. `nowa-druga`", out)
                self.assertIn("2 reguły", out)
        self.assertIn("⏹️ Stara treść", self.run_view("--compact", "--state", "withdrawn"))

    def test_asked_by_id_it_shows_its_state_and_successors(self):
        out = self.run_view("--id", "stara-regula")
        self.assertIn("- ⏹️ ~~Stara treść, która przestała wiązać.~~ `stara-regula` — wycofana 2026-11-18, "
                      "zastąpiona przez: `nowa-pierwsza`, `nowa-druga`", out)
        self.assertIn("⏹️ wycofana", out)
        out = self.run_view("--id", "skonczona")
        self.assertIn("wycofana 2026-11-17, bez następcy: Praktyka poszła inaczej.", out)
        self.assertIn("⏹️ Stara treść", self.run_view("--compact", "--id", "stara-regula"))

    def test_the_full_view_names_the_withdrawal_the_successor_link_and_the_latest_occurrence(self):
        out = self.run_view("--full")
        self.assertIn("  - ⏹️ Wycofana 2026-11-18, zastąpiona przez: `nowa-pierwsza`, `nowa-druga`", out)
        self.assertIn("  - 🔀 Zastępuje: `stara-regula`", out)
        self.assertIn("Pierwsze wystąpienie, 2026-09-01. · ostatnio: Ostatnie wystąpienie, 2026-11-10. · 🔁 7×", out)

    def test_the_light_view_counts_the_withdrawn_rules_and_a_store_without_any_reads_as_before(self):
        out = self.run_view()
        self.assertIn("✖️ 0 odrzuconych · ⏹️ 2 wycofane", out)
        self.assertIn("✅ 1 · 💡 1 · ✖️ 0 · ⏹️ 2 · zmianę", out)
        (self.root / "rules.yaml").write_text(store_text([long_rule(1)]), encoding="utf-8")
        out = self.run_view()
        self.assertNotIn("⏹️", out)
        self.assertNotIn("wycofan", out)


_HEAD, _OLD, _FIRST, _SECOND, _ENDED = WITHDRAWN_STORE.split("  - id: ")
REFUSED_RECORD = """\
  - id: odrzucona-propozycja
    content: Pomysł, którego osoba nie przyjęła.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: incident
      source: test
    home: foundation
    state: refused
    counter: 3
"""
# The same home after the migration (README.md, "The archive"): the successors bind in the store, the withdrawn and
# refused rules lie in the archive beside it.
ARCHIVED_STORE = _HEAD + "  - id: " + _FIRST + "  - id: " + _SECOND
ARCHIVE = ("schema: rule-archive/1\nhome: foundation\nlast_updated: 2026-11-18\nrules:\n"
           + "  - id: " + _OLD + "  - id: " + _ENDED + REFUSED_RECORD)


class ArchiveViewTest(unittest.TestCase):
    """The archive beside a store is read by `--id` alone, outside `--compact`; every other view — what the
    session-start hooks are handed above all — is the same with an archive and without it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "rules.yaml").write_text(ARCHIVED_STORE, encoding="utf-8")
        (self.root / "rules.archive.yaml").write_text(ARCHIVE, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_view(self, *args: str, stdin: str | None = None) -> str:
        return subprocess.run([sys.executable, str(HERE / "view.py"), "--root", str(self.root), *args], input=stdin,
                              capture_output=True, text=True, encoding="utf-8", check=True).stdout

    def test_by_id_a_rule_the_store_does_not_hold_comes_from_its_archive_with_its_state_and_successors(self):
        out = self.run_view("--id", "stara-regula")
        self.assertIn("📁 Z archiwum `rules.archive.yaml` — te reguły już nie wiążą: wycofane albo odrzucone", out)
        self.assertIn("- ⏹️ ~~Stara treść, która przestała wiązać.~~ `stara-regula` — wycofana 2026-11-18, "
                      "zastąpiona przez: `nowa-pierwsza`, `nowa-druga`", out)
        self.assertIn("📁 z archiwum: 1 reguła", out)
        self.assertIn("⏹️ wycofana", out)                                   # the legend names the state shown
        self.assertIn("wycofana 2026-11-17, bez następcy: Praktyka poszła inaczej.", self.run_view("--id", "skonczona"))
        out = self.run_view("--id", "odrzucona-propozycja")
        self.assertIn("- ✖️ ~~Pomysł, którego osoba nie przyjęła.~~ `odrzucona-propozycja` — odrzucona: propozycja, "
                      "której osoba nie przyjęła", out)
        out = self.run_view("--id", "stara-regula", "--full")
        self.assertIn("  - ⏹️ Wycofana 2026-11-18, zastąpiona przez: `nowa-pierwsza`, `nowa-druga`", out)
        self.assertIn("  - ↪️ zapytaj", out)
        out = self.run_view("--id", "nowa-pierwsza", "--id", "stara-regula")
        self.assertLess(out.index("`nowa-pierwsza`"), out.index("📁 Z archiwum"))   # the store's own come first
        self.assertNotIn("## 🏠", self.run_view("--id", "nie-ma"))
        self.assertNotIn("📁", self.run_view("--id", "stara-regula", "--state", "refused"))    # the state filter holds

    def test_no_view_but_by_id_reads_the_archive(self):
        forms = [("--home", "foundation", "--state", "accepted", "--state", "proposed", "--compact", "--max-chars",
                  "9500", "--index"),
                 ("--compact", "--max-chars", "9500", "--index", "--stats"),
                 ("--compact", "--state", "withdrawn"),
                 ("--compact", "--id", "stara-regula"),
                 ("--home", "foundation"),
                 ("--full",),
                 ()]
        with_archive = [self.run_view(*args) for args in forms]
        session = self.run_view("--compact", "--max-chars", "9500", "--index", "--session", "--state-dir",
                                str(self.root / "s1"), stdin="{}")
        (self.root / "rules.archive.yaml").unlink()
        for args, before in zip(forms, with_archive):
            with self.subTest(args=args):
                self.assertEqual(self.run_view(*args), before)
                self.assertNotIn("Stara treść", before if "--id" not in args else "")
        self.assertEqual(self.run_view("--compact", "--max-chars", "9500", "--index", "--session", "--state-dir",
                                       str(self.root / "s2"), stdin="{}"), session)

    def test_after_a_withdrawal_the_hook_view_leaves_the_rule_out_and_the_id_view_finds_it_in_the_archive(self):
        (self.root / "rules.archive.yaml").unlink()
        (self.root / "rules.yaml").write_text(store_text([long_rule(1), long_rule(2)]), encoding="utf-8")
        successor = self.root / "nastepczyni.yaml"
        successor.write_text("- id: nastepczyni-reguly\n  content: Nowa treść.\n  scope: wszędzie\n"
                             "  anti_scope: nigdzie\n  exception_path: zapytaj\n", encoding="utf-8")
        done = subprocess.run([sys.executable, str(HERE / "change.py"), "withdraw", "--root", str(self.root), "--home",
                               "foundation", "--id", "regula-01", "--successors", str(successor)],
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        hook = self.run_view("--home", "foundation", "--compact", "--max-chars", "9500", "--index")
        self.assertNotIn("`regula-01`", hook)
        self.assertIn("`nastepczyni-reguly`", hook)
        out = self.run_view("--id", "regula-01")
        self.assertIn("📁 Z archiwum `rules.archive.yaml`", out)
        self.assertIn("`regula-01` — wycofana", out)
        self.assertIn("zastąpiona przez: `nastepczyni-reguly`", out)


if __name__ == "__main__":
    unittest.main()
