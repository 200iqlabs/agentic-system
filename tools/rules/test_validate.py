"""Tests for validate.py (covering role, --staged) and the covering role in view.py —
run: tools/py -m unittest tools/rules/test_validate.py

Every test builds a throwaway git repository with a copy of the people registry reader,
so nothing touches the working tree.
"""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
READER = HERE.parent / "people" / "people_registry.py"

PEOPLE = """\
people:
  - id: alice
    role: Engineering
    git_identities: unsettled
    channels: unsettled
    preferences: unsettled
  - id: bob
    role: Sales
    git_identities: unsettled
    channels: unsettled
    preferences: unsettled
"""

RULE = """\
  - id: regula-{n}
    content: Reguła numer {n}
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: decision
      source: test
    home: {home}
    state: accepted
    counter: 1
"""


def store(home: str, role: str, rules: int = 1) -> str:
    return (f"schema: rule-store/1\nhome: {home}\ncovering_role: {role}\n"
            "last_updated: 2026-09-29\nrules:\n" + "".join(RULE.format(n=n, home=home) for n in range(rules)))


class RepoCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "T")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def with_registry(self) -> None:
        (self.root / "tools" / "people").mkdir(parents=True)
        shutil.copy(READER, self.root / "tools" / "people" / "people_registry.py")
        self.write("company/people.yaml", PEOPLE)

    def run_tool(self, tool: str, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(HERE / tool), "--root", str(self.root), *args],
                              capture_output=True, text=True, encoding="utf-8", cwd=self.root)


class CoveringRoleTest(RepoCase):
    def test_role_held_in_registry_passes_and_view_names_the_people(self):
        self.with_registry()
        self.write("rules.yaml", store("foundation", "Engineering"))
        result = self.run_tool("validate.py")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("0 error(s), 0 warning(s)", result.stdout)
        view = self.run_tool("view.py", "--compact").stdout
        self.assertIn("odpowiedzieć powinna rola obejmująca: Engineering (alice)", view)
        full = self.run_tool("view.py").stdout
        self.assertIn("odpowiedzieć powinna rola: *Engineering (alice)*", full)

    def test_role_nobody_holds_is_an_error(self):
        self.with_registry()
        self.write("rules.yaml", store("foundation", "Marketing"))
        result = self.run_tool("validate.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn("`covering_role: Marketing` is not a role anybody holds", result.stdout)

    def test_unsettled_role_is_a_warning(self):
        self.with_registry()
        self.write("rules.yaml", store("foundation", "unsettled"))
        result = self.run_tool("validate.py")
        self.assertEqual(result.returncode, 0)
        self.assertIn("no role covers this home", result.stdout)
        self.assertIn("rola obejmująca: unsettled.", self.run_tool("view.py", "--compact").stdout)

    def test_without_a_registry_the_role_is_not_checked(self):
        self.write("rules.yaml", store("foundation", "Engineering"))
        result = self.run_tool("validate.py")
        self.assertEqual(result.returncode, 0)
        self.assertIn("not checked — this repository has no people registry", result.stdout)


class RaisedFieldTest(RepoCase):
    def test_on_top_is_optional_and_must_be_a_boolean(self):
        self.write("rules.yaml", store("foundation", "unsettled", rules=2)
                   .replace("    counter: 1\n", "    counter: 1\n    on_top: true\n", 1))
        self.assertEqual(self.run_tool("validate.py").returncode, 0)
        self.write("rules.yaml", store("foundation", "unsettled")
                   .replace("    counter: 1\n", "    counter: 1\n    on_top: tak\n"))
        result = self.run_tool("validate.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn("`on_top`, when present, must be `true` or `false`", result.stdout)


WITHDRAWN = "    state: withdrawn\n    counter: 1\n    withdrawn_on: 2026-11-18\n    replaced_by: [regula-1]\n"
SUCCESSOR = "    state: accepted\n    counter: 1\n    replaces: [regula-0]\n"


def linked(withdrawn: str = WITHDRAWN, successor: str = SUCCESSOR) -> str:
    """Two rules: `regula-0` withdrawn, replaced by `regula-1`, each naming the other."""
    text = store("foundation", "unsettled", rules=3)
    first, second, third = text.split("  - id: ")[1:]
    head = text.split("  - id: ")[0]
    old = "    state: accepted\n    counter: 1\n"
    return (head + "  - id: " + first.replace(old, withdrawn) + "  - id: " + second.replace(old, successor)
            + "  - id: " + third)


class WithdrawnStateTest(RepoCase):
    """The withdrawn state and the links between a withdrawn rule and its successors."""

    def errors(self, text: str) -> list[str]:
        sys.path.insert(0, str(HERE))
        try:
            import store as rules_store
        finally:
            sys.path.remove(str(HERE))
        self.write("rules.yaml", text)
        home = rules_store.load(self.root / "rules.yaml", self.root)
        beside = rules_store.check_archive(home)       # the home judged whole, as validate.py does
        return home.errors + (beside.errors if beside is not None else [])

    def test_a_withdrawn_rule_and_its_successor_naming_each_other_validate(self):
        self.write("rules.yaml", linked())
        result = self.run_tool("validate.py")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("withdrawn 1", result.stdout)
        self.assertEqual(self.errors(linked(WITHDRAWN.replace("[regula-1]", "[]")
                                            + "    withdrawn_reason: Praktyka poszła inaczej.\n",
                                            "    state: accepted\n    counter: 1\n")), [])

    def test_replaced_by_without_replaces_is_an_error(self):
        errors = self.errors(linked(successor="    state: accepted\n    counter: 1\n"))
        self.assertTrue(any("`replaced_by` names `regula-1`, whose `replaces` does not name `regula-0` back" in e
                            for e in errors), errors)
        result = self.run_tool("validate.py")
        self.assertEqual(result.returncode, 1)

    def test_replaces_without_replaced_by_or_of_a_live_rule_is_an_error(self):
        errors = self.errors(linked(WITHDRAWN.replace("[regula-1]", "[regula-2]")))
        self.assertTrue(any("whose `replaced_by` does not name `regula-1` back" in e for e in errors), errors)
        self.assertTrue(any("`replaced_by` names `regula-2`, whose `replaces`" in e for e in errors), errors)
        errors = self.errors(linked("    state: accepted\n    counter: 1\n"))
        self.assertTrue(any("`replaces` names `regula-0`, which is not withdrawn" in e for e in errors), errors)
        errors = self.errors(linked(WITHDRAWN.replace("[regula-1]", "[regula-1, nie-ma]")))
        self.assertTrue(any("`replaced_by` names `nie-ma`, which is not a rule of this store" in e for e in errors),
                        errors)

    def test_the_fields_of_a_withdrawal_belong_to_a_withdrawn_rule_and_are_required_there(self):
        cases = {
            "no withdrawn_on": (WITHDRAWN.replace("    withdrawn_on: 2026-11-18\n", ""), "needs `withdrawn_on`"),
            "no replaced_by": (WITHDRAWN.replace("    replaced_by: [regula-1]\n", ""), "needs `replaced_by`"),
            "a bad date": (WITHDRAWN.replace("2026-11-18", "wczoraj"), "`withdrawn_on` must be an ISO date"),
            "no reason with no successor": (WITHDRAWN.replace("[regula-1]", "[]"), "needs `withdrawn_reason`"),
            "a reason beside successors": (WITHDRAWN + "    withdrawn_reason: Bo tak.\n", "written only when nothing"),
            "itself as successor": (WITHDRAWN.replace("[regula-1]", "[regula-0, regula-1]"), "names the rule itself"),
        }
        for why, (withdrawn, message) in cases.items():
            with self.subTest(why=why):
                errors = self.errors(linked(withdrawn))
                self.assertTrue(any(message in e for e in errors), errors)
        errors = self.errors(linked(SUCCESSOR + "    withdrawn_on: 2026-11-18\n"))
        self.assertTrue(any("`withdrawn_on` belongs only to a withdrawn rule" in e for e in errors), errors)
        errors = self.errors(linked(successor="    state: accepted\n    counter: 1\n    replaces: []\n"))
        self.assertTrue(any("`replaces` must be a non-empty list" in e for e in errors), errors)

    def test_the_latest_occurrence_of_the_signal_is_an_optional_text(self):
        text = store("foundation", "unsettled").replace("      source: test\n", "      source: test\n      last: znowu\n")
        self.assertEqual(self.errors(text), [])
        errors = self.errors(text.replace("last: znowu", "last: ''"))
        self.assertTrue(any("`source_signal.last`" in e for e in errors), errors)


def archive(home: str, *records: str) -> str:
    """An archive beside the store of `home` (README.md, "The archive"), holding `records`."""
    return f"schema: rule-archive/1\nhome: {home}\nlast_updated: 2026-11-21\nrules:\n" + "".join(records)


def record(n: int, home: str = "foundation", ending: str = "    state: refused\n    counter: 1\n") -> str:
    """Rule `regula-<n>` of `home`, its state and counter lines replaced by `ending`."""
    return RULE.format(n=n, home=home).replace("    state: accepted\n    counter: 1\n", ending)


class ArchiveTest(RepoCase):
    """The archive beside a store: never a second store of its home, judged with its store as one home."""

    def stdout_of_validate(self, code: int = 0) -> str:
        result = self.run_tool("validate.py")
        self.assertEqual(result.returncode, code, result.stdout)
        return result.stdout

    def test_an_archive_beside_its_store_is_not_a_second_store_of_the_home(self):
        self.write("rules.yaml", store("foundation", "unsettled", rules=2).replace(    # regula-0 succeeds regula-9
            "    state: accepted\n    counter: 1\n", "    state: accepted\n    counter: 1\n    replaces: [regula-9]\n", 1))
        self.write("rules.archive.yaml", archive("foundation", record(
            9, ending="    state: withdrawn\n    counter: 1\n    withdrawn_on: 2026-11-18\n    replaced_by: [regula-0]\n"),
            record(8)))
        out = self.stdout_of_validate()
        self.assertIn("rule stores: 1, rules: 2", out)
        self.assertIn("; archives: 1, rules: 2", out)
        self.assertIn("rules.archive.yaml  archive of foundation", out)
        self.assertNotIn("already the home", out)
        sys.path.insert(0, str(HERE))
        try:
            import store as rules_store
        finally:
            sys.path.remove(str(HERE))
        stores, skipped = rules_store.discover(self.root)
        self.assertEqual(([p.name for p in stores], skipped), (["rules.yaml"], []))
        loaded, _ = rules_store.load_all(self.root)
        self.assertEqual([r["id"] for s in loaded for r in s.rules], ["regula-0", "regula-1"])   # never the archive

    def test_the_same_id_in_the_store_and_its_archive_is_an_error(self):
        self.write("rules.yaml", store("foundation", "unsettled"))
        self.write("rules.archive.yaml", archive("foundation", record(0)))
        out = self.stdout_of_validate(1)
        self.assertIn("ERROR   rules.archive.yaml: rule `regula-0`: `id` is a rule of the store `rules.yaml` too", out)

    def test_an_archive_holds_only_rules_that_bind_no_more_in_the_home_of_its_store(self):
        self.write("rules.yaml", store("foundation", "unsettled"))
        self.write("rules.archive.yaml", archive("inny", record(1, ending="    state: accepted\n    counter: 1\n"),
                                                 record(2, ending="    state: proposed\n    counter: 1\n")))
        out = self.stdout_of_validate(1)
        self.assertIn("rule `regula-1`: `state: accepted` binds — an archive holds only refused and withdrawn", out)
        self.assertIn("rule `regula-2`: `state: proposed` binds", out)
        self.assertIn("header: `home: inny` differs from the home of its store `rules.yaml` (`foundation`)", out)
        self.write("rules.archive.yaml", "home: foundation\nrules: []\n")
        out = self.stdout_of_validate(1)
        self.assertIn("ERROR   rules.archive.yaml: header: missing `schema`", out)

    def test_links_across_the_store_and_its_archive_are_checked_both_ways(self):
        ended = "    state: withdrawn\n    counter: 1\n    withdrawn_on: 2026-11-18\n    replaced_by: [regula-0]\n"
        self.write("rules.archive.yaml", archive("foundation", record(9, ending=ended)))
        self.write("rules.yaml", store("foundation", "unsettled"))           # the successor does not name it back
        out = self.stdout_of_validate(1)
        self.assertIn("ERROR   rules.archive.yaml: rule `regula-9`: `replaced_by` names `regula-0`, whose `replaces` "
                      "does not name `regula-9` back", out)
        self.write("rules.yaml", store("foundation", "unsettled").replace(
            "    counter: 1\n", "    counter: 1\n    replaces: [regula-9, nie-ma]\n"))
        out = self.stdout_of_validate(1)
        self.assertIn("ERROR   rules.yaml: rule `regula-0`: `replaces` names `nie-ma`, which is not a rule of this store "
                      "or its archive", out)
        self.assertNotIn("regula-9", out.split("result:")[0].split("ERROR", 1)[-1])     # the link that holds is fine

    def test_an_archive_with_no_store_beside_it_is_an_error_and_another_name_needs_the_signature(self):
        self.write("dzial/rules.archive.yaml", archive("dzial", record(0, home="dzial")))
        out = self.stdout_of_validate(1)
        self.assertIn("dzial/rules.archive.yaml  archive with no store beside it", out)
        self.assertIn("no store `rules.yaml` lies beside it", out)
        (self.root / "dzial" / "rules.archive.yaml").unlink()
        self.write("inny/eksport.archive.yaml", "kolumny: [a, b]\n")             # another contract, no signature
        self.assertNotIn("eksport", self.stdout_of_validate())

    def test_the_archive_of_a_store_named_otherwise_lies_beside_it_under_its_name(self):
        self.write("registry/praktyki.yaml", store("praktyki", "unsettled").replace(
            "covering_role", "target_home: praktyki, przenosi go test\ncovering_role"))
        self.write("registry/praktyki.archive.yaml", archive("praktyki", record(5, home="praktyki")))
        out = self.stdout_of_validate()
        self.assertIn("registry/praktyki.archive.yaml  archive of praktyki", out)

    def test_a_rule_that_binds_no_more_left_in_the_store_is_a_warning_for_now(self):
        self.write("rules.yaml", store("foundation", "unsettled") + record(1))
        out = self.stdout_of_validate()
        self.assertIn("WARN    rules.yaml: 1 rule(s) refused or withdrawn still in the store", out)
        self.assertIn("example-department-1750", out)

    def test_staged_a_store_is_judged_with_its_archive_and_an_archive_with_its_store(self):
        self.write("rules.yaml", store("foundation", "unsettled"))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")
        self.write("rules.archive.yaml", archive("foundation", record(0)))          # staged: an id of the store
        self.git("add", "rules.archive.yaml")
        result = self.run_tool("validate.py", "--staged")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("`id` is a rule of the store `rules.yaml` too", result.stdout)
        self.write("rules.archive.yaml", archive("foundation", record(4)))
        self.git("add", "rules.archive.yaml")
        self.git("commit", "-q", "-m", "archive")
        self.write("rules.yaml", store("foundation", "unsettled", rules=5))         # staged: regula-4 again
        self.git("add", "rules.yaml")
        result = self.run_tool("validate.py", "--staged")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("rule `regula-4`: `id` is a rule of the store `rules.yaml` too", result.stdout)


class StagedTest(RepoCase):
    def setUp(self):
        super().setUp()
        self.with_registry()
        self.write("rules.yaml", store("foundation", "Engineering"))
        self.write("dzial/rules.yaml", store("dzial", "Sales"))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")

    def test_nothing_staged_says_nothing(self):
        result = self.run_tool("validate.py", "--staged")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def test_staged_error_blocks(self):
        self.write("dzial/rules.yaml", store("dzial", "Sales").replace("counter: 1", "counter: 0"))
        self.git("add", "dzial/rules.yaml")
        result = self.run_tool("validate.py", "--staged")
        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR   dzial/rules.yaml: rule `regula-0`: `counter` must be a whole number", result.stdout)

    def test_staged_content_counts_not_the_working_tree(self):
        broken = store("dzial", "Sales").replace("state: accepted", "state: moze")
        self.write("dzial/rules.yaml", broken)
        self.git("add", "dzial/rules.yaml")
        self.write("dzial/rules.yaml", store("dzial", "Sales"))  # fixed on disk, still broken in the index
        self.assertEqual(self.run_tool("validate.py", "--staged").returncode, 1)

    def test_another_sessions_unstaged_error_does_not_block(self):
        self.write("rules.yaml", "schema: rule-store/1\nhome: [zepsute\n")  # unstaged, broken
        self.write("dzial/rules.yaml", store("dzial", "Sales", rules=2))
        self.git("add", "dzial/rules.yaml")
        result = self.run_tool("validate.py", "--staged")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("dzial/rules.yaml", result.stdout)
        self.assertNotIn("ERROR", result.stdout)

    def test_new_store_taking_an_existing_home_is_an_error(self):
        self.write("inny/magazyn.yaml", store("dzial", "Sales").replace(
            "covering_role", "target_home: dzial, przenosi go test\ncovering_role"))
        self.git("add", "inny/magazyn.yaml")
        result = self.run_tool("validate.py", "--staged")
        self.assertEqual(result.returncode, 1)
        self.assertIn("home `dzial` is already the home of `dzial/rules.yaml`", result.stdout)

    def test_same_name_other_contract_and_sealed_directories_are_ignored(self):
        self.write("finanse/rules.yaml", "kategorie:\n  - czynsz\n")
        # the finance classification rules keep a `rules` list too, with no signature and no `home`
        self.write("klasyfikacja/rules.yaml", "rules:\n  - id: byteplus\n    pattern:\n      memo: byteplus\n")
        self.write("archive/rules.yaml", store("archive", "Nikt").replace("counter: 1", "counter: 0"))
        self.git("add", "finanse/rules.yaml", "klasyfikacja/rules.yaml", "archive/rules.yaml")
        result = self.run_tool("validate.py", "--staged")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")

    def test_rules_and_home_without_the_signature_is_a_broken_store(self):
        self.write("dzial/rules.yaml", store("dzial", "Sales").replace("schema: rule-store/1\n", ""))
        self.git("add", "dzial/rules.yaml")
        result = self.run_tool("validate.py", "--staged")
        self.assertEqual(result.returncode, 1)
        self.assertIn("header: missing `schema`", result.stdout)

    def test_a_store_in_the_shape_before_the_english_names_fails_instead_of_vanishing(self):
        old = "schemat: magazyn-regul/1\ndom: dzial\ncovering_role: Sales\nlast_updated: 2026-10-01\nreguly: []\n"
        for rel in ("dzial/rules.yaml", "inny/praktyki.yaml"):
            self.write(rel, old)
            self.git("add", rel)
        result = self.run_tool("validate.py", "--staged")
        self.assertEqual(result.returncode, 1)
        for rel in ("dzial/rules.yaml", "inny/praktyki.yaml"):
            self.assertIn(f"ERROR   {rel}: header: `schemat: magazyn-regul/1` is the store's shape before 22.10.2026",
                          result.stdout)


MIGRATE = ("migrate it: the licensor's migration of the fourth round of names: "
           "migruj_dom_regul.py . --write")


class OldRootHomeTest(RepoCase):
    """The root home was `fundament` until 23.10.2026 (D895): a root store that still says so is a store in the old
    shape — every tool that reads stores reports it, with the migration command, and refuses; none reads it as new."""

    def setUp(self):
        super().setUp()
        self.write("company/rules.yaml", store("company", "unsettled"))

    def old_root(self):
        self.write("rules.yaml", store("fundament", "unsettled", rules=2))

    def test_validate_fails_on_it_with_the_command(self):
        self.old_root()
        result = self.run_tool("validate.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"old shape — home fundament (now foundation); {MIGRATE}", result.stdout)
        self.assertNotIn("does not name the directory", result.stdout)     # one finding, not two

    def test_a_record_still_naming_the_old_home_in_a_migrated_store_is_named(self):
        self.write("rules.yaml", store("foundation", "unsettled", rules=2).replace("home: foundation\n    state",
                                                                                     "home: fundament\n    state", 1))
        result = self.run_tool("validate.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn("old shape — `home: fundament` (now `foundation`)", result.stdout)
        self.assertIn("by hand", result.stdout)

    def test_the_old_name_in_another_directory_is_an_ordinary_mismatch(self):
        self.write("rules.yaml", store("foundation", "unsettled"))
        self.write("dzial/rules.yaml", store("fundament", "unsettled"))
        result = self.run_tool("validate.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn("does not name the directory the store lies in", result.stdout)
        self.assertNotIn("old shape", result.stdout)

    def test_the_view_prints_nothing_says_why_and_exits_two(self):
        self.old_root()
        for args in (("--home", "foundation"), ("--home", "foundation", "--compact"), (), ("--compact",)):
            result = self.run_tool("view.py", *args)
            self.assertEqual(result.returncode, 2, args)
            self.assertEqual(result.stdout, "", args)
            self.assertIn(f"rules.yaml: old shape — home fundament (now foundation); {MIGRATE}", result.stderr, args)

    def test_the_view_of_the_company_alone_does_not_read_the_root_store(self):
        self.old_root()
        result = self.run_tool("view.py", "--home", "company", "--compact")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("magazyn company", result.stdout)

    def test_asking_a_migrated_store_for_the_old_name_is_refused_not_empty(self):
        self.write("rules.yaml", store("foundation", "unsettled"))
        for args in (("--home", "fundament"), ("--home", "fundament", "--compact"), ("--home", "company", "--home", "fundament")):
            result = self.run_tool("view.py", *args)
            self.assertEqual(result.returncode, 2, args)
            self.assertEqual(result.stdout, "", args)
            self.assertIn("`fundament` is the old name of the home of the root store", result.stderr)
            self.assertIn("ask for `foundation`", result.stderr)
        self.assertEqual(self.run_tool("view.py", "--home", "foundation", "--compact").returncode, 0)

    def test_collect_refuses_it(self):
        self.old_root()
        result = self.run_tool("collect.py")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn(MIGRATE, result.stderr)

    def test_the_counter_refuses_the_old_store_by_either_name(self):
        self.old_root()
        for home, code in (("foundation", 2), ("fundament", 1)):
            result = self.run_tool("counter.py", "--home", home, "--id", "regula-0", "--source", "test")
            self.assertEqual(result.returncode, code, (home, result.stderr))
            self.assertIn("old shape — home fundament (now foundation)", result.stderr)
        self.assertIn("home: fundament", (self.root / "rules.yaml").read_text(encoding="utf-8"))   # nothing written

    def test_the_counter_names_the_new_home_when_asked_for_the_old_one_on_a_migrated_store(self):
        self.write("rules.yaml", store("foundation", "unsettled"))
        result = self.run_tool("counter.py", "--home", "fundament", "--id", "regula-0", "--source", "test")
        self.assertEqual(result.returncode, 2)
        self.assertIn("ask for `foundation`", result.stderr)

    def test_a_migrated_store_validates_and_views_as_before(self):
        self.write("rules.yaml", store("foundation", "unsettled"))
        self.assertEqual(self.run_tool("validate.py").returncode, 0)
        view = self.run_tool("view.py", "--home", "foundation", "--compact")
        self.assertEqual(view.returncode, 0)
        self.assertIn("magazyn foundation", view.stdout)


RENAME_MIGRATE = ("migrate it: the licensor's migration of the fourth round of names: "
                  "migruj_reguly.py . --write")


class OldMarkerTest(RepoCase):
    """The marker of an unsettled field was `nieustalone` until 23.10.2026 (the fourth round of English names): a field
    whose whole value is the old word is the old shape — an error with the command, not a warning and not a value
    read as if it were new."""

    def test_the_old_marker_in_the_header_is_an_error_with_the_command(self):
        self.write("rules.yaml", store("foundation", "nieustalone"))
        result = self.run_tool("validate.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"old shape — `covering_role: nieustalone` (now `unsettled`); {RENAME_MIGRATE}", result.stdout)
        self.assertNotIn("is not a role anybody holds", result.stdout)          # one finding, not two

    def test_the_old_marker_in_a_text_field_is_an_error_with_the_command(self):
        self.write("rules.yaml", store("foundation", "unsettled").replace("anti_scope: nigdzie", "anti_scope: nieustalone"))
        result = self.run_tool("validate.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"rule `regula-0`: old shape — `anti_scope: nieustalone` (now `unsettled`); {RENAME_MIGRATE}",
                      result.stdout)

    def test_the_word_inside_a_sentence_is_text_not_a_marker(self):
        self.write("rules.yaml", store("foundation", "unsettled").replace(
            "anti_scope: nigdzie", "anti_scope: nigdzie, bo nieustalone jest tu słowem"))
        result = self.run_tool("validate.py")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("old shape", result.stdout)

    def test_the_new_marker_is_a_warning(self):
        self.write("rules.yaml", store("foundation", "unsettled").replace("anti_scope: nigdzie", "anti_scope: unsettled"))
        result = self.run_tool("validate.py")
        self.assertEqual(result.returncode, 0)
        self.assertIn("`anti_scope` is `unsettled` — the record is incomplete in substance", result.stdout)

    def test_the_view_still_shows_the_store_and_points_at_the_validator(self):
        self.write("rules.yaml", store("foundation", "nieustalone"))
        view = self.run_tool("view.py", "--home", "foundation")
        self.assertEqual(view.returncode, 0)
        self.assertIn("tools/py tools/rules/validate.py", view.stdout)


class RenamedGoodPracticesHomeTest(RepoCase):
    """The home of the store of good practices was `tworzenie-nowych-elementow` until 23.10.2026 (D897)."""

    OLD, NEW = "tworzenie-nowych-elementow", "element-building"

    def practices(self, home: str) -> str:
        return store(home, "unsettled").replace("last_updated: 2026-09-29\n", "last_updated: 2026-09-29\ntarget_home: rdzeń\n")

    def test_validate_fails_on_the_old_home_with_the_command(self):
        self.write("registry/praktyki.yaml", self.practices(self.OLD))
        result = self.run_tool("validate.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"old shape — home {self.OLD} (now {self.NEW}); {RENAME_MIGRATE}", result.stdout)

    def test_a_record_still_naming_the_old_home_in_a_new_store_is_named(self):
        self.write("registry/praktyki.yaml", self.practices(self.NEW).replace(f"home: {self.NEW}\n    state",
                                                                          f"home: {self.OLD}\n    state", 1))
        result = self.run_tool("validate.py")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"old shape — `home: {self.OLD}` (now `{self.NEW}`)", result.stdout)

    def test_view_and_collect_refuse_the_old_home_and_print_nothing(self):
        self.write("registry/praktyki.yaml", self.practices(self.OLD))
        for tool in ("view.py", "collect.py"):
            result = self.run_tool(tool)
            self.assertEqual(result.returncode, 2, (tool, result.stderr))
            self.assertEqual(result.stdout, "")
            self.assertIn(RENAME_MIGRATE, result.stderr)

    def test_asking_for_the_old_name_on_a_migrated_store_names_the_new_one(self):
        self.write("registry/praktyki.yaml", self.practices(self.NEW))
        for args in (("view.py", "--home", self.OLD), ("counter.py", "--home", self.OLD, "--id", "regula-0", "--source", "t")):
            result = self.run_tool(*args)
            self.assertEqual(result.returncode, 2, (args, result.stderr))
            self.assertIn(f"ask for `{self.NEW}`", result.stderr)

    def test_the_migrated_store_validates_and_views(self):
        self.write("registry/praktyki.yaml", self.practices(self.NEW))
        self.assertEqual(self.run_tool("validate.py").returncode, 0)
        view = self.run_tool("view.py", "--home", self.NEW, "--compact")
        self.assertEqual(view.returncode, 0)
        self.assertIn(f"magazyn {self.NEW}", view.stdout)


if __name__ == "__main__":
    unittest.main()
