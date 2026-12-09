"""Does the people registry refuse and report where it should? No network, no real repo.

    tools/py tools/people/test_people.py
    tools/py -m unittest discover -s tools/people -p test_people.py

Every case builds its own registry, team file and git repository in a temporary
directory, so nothing here reads or writes the working tree it ships in. Run as a script it
prints one line per case; `unittest` gets one test per case through `load_tests`.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check  # noqa: E402
import identity  # noqa: E402
import people_registry as reg  # noqa: E402
import regen_team  # noqa: E402
import register  # noqa: E402

CASES: list[tuple[str, object]] = []

ALICE = {"id": "alice", "role": "engineering", "git_identities": ["alice@example.com"],
         "channels": [{"channel": "telegram", "address": "42"}], "preferences": {"jezyk": "en"}}
BOB = {"id": "bob", "role": "sales", "git_identities": ["bob@example.com", "bob@home.example"],
       "channels": [{"channel": "whatsapp", "address": "Bob"}], "preferences": "unsettled"}
CAROL = {"id": "carol", "role": "content", "git_identities": "unsettled",
         "channels": "unsettled", "preferences": "unsettled"}


def case(name: str):
    def decorate(fn):
        CASES.append((name, fn))
        return fn

    return decorate


def write_registry(tmp: Path, people: list[dict]) -> Path:
    path = tmp / "people.yaml"
    path.write_text(yaml.safe_dump({"people": people}, allow_unicode=True), encoding="utf-8")
    return path


def refused(tmp: Path, people: list[dict], needle: str) -> None:
    try:
        reg.load(write_registry(tmp, people))
    except reg.RegistryError as exc:
        assert needle in str(exc), str(exc)
        return
    raise AssertionError(f"registry accepted, expected a refusal naming {needle!r}")


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)}: {proc.stderr}")
    return proc.stdout


def make_repo(tmp: Path, email: str = "alice@example.com") -> Path:
    repo = tmp / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Alice")
    git(repo, "config", "user.email", email)
    (repo / ".gitignore").write_text(f"{identity.IDENTITY_FILE}\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "seed")
    return repo


def commit_as(repo: Path, name: str, email: str, message: str) -> None:
    (repo / f"{message}.txt").write_text(message, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "-c", f"user.name={name}", "-c", f"user.email={email}", "commit", "-q", "-m", message)


def contract(tmp: Path, owners: list[str], shared: str = "everyone") -> Path:
    path = tmp / "schema.yaml"
    path.write_text(yaml.safe_dump({"owners": owners, "shared_owner": shared}), encoding="utf-8")
    return path


# --- 1. reader ---------------------------------------------------------------


@case("1.1 a valid registry loads; `unsettled` is an explicit unknown, not an error")
def _(tmp: Path):
    registry = reg.load(write_registry(tmp, [ALICE, BOB, CAROL]))
    assert registry.ids() == ("alice", "bob", "carol"), registry.ids()
    assert registry.person_for_email(" BOB@home.example ").id == "bob"
    assert registry.person_for_email("nobody@example.com") is None
    carol = registry.get("carol")
    assert carol.emails == () and carol.channels == () and carol.preferences is None
    assert carol.unset == ("git_identities", "channels", "preferences"), carol.unset
    assert registry.get("alice").channel("telegram").address == "42"


@case("1.2 a missing field is refused — the unknown has to be written, not left out")
def _(tmp: Path):
    entry = {k: v for k, v in BOB.items() if k != "preferences"}
    refused(tmp, [entry], "preferences")


@case("1.3 one address in two entries, and one id twice, are refused")
def _(tmp: Path):
    refused(tmp, [ALICE, {**BOB, "git_identities": ["Alice@example.com"]}], "alice@example.com")
    refused(tmp, [ALICE, {**BOB, "id": "alice"}], "two entries")


@case("1.4 an unknown field — in an entry or in a channel — is refused, so a token cannot ride in")
def _(tmp: Path):
    refused(tmp, [{**ALICE, "telefon": "123"}], "telefon")
    refused(tmp, [{**ALICE, "channels": [{"channel": "telegram", "address": "42", "token": "x"}]}], "token")


@case("1.5 an id that the task contract could not use, and `unsettled` as id, are refused")
def _(tmp: Path):
    refused(tmp, [{**ALICE, "id": "Alice Smith"}], "not an id")
    refused(tmp, [{**ALICE, "id": "unsettled"}], "unsettled")


@case("1.6 a numeric channel address written without quotes still reads as text")
def _(tmp: Path):
    path = tmp / "people.yaml"
    path.write_text(
        "people:\n  - id: alice\n    role: engineering\n    git_identities: [alice@example.com]\n"
        "    channels:\n      - channel: telegram\n        address: 4815162342\n"
        "    preferences: unsettled\n",
        encoding="utf-8",
    )
    assert reg.load(path).get("alice").channel("telegram").address == "4815162342"


# --- 2. team region -----------------------------------------------------------


@case("1.7 a role resolves to the people who hold it — whole first, then one joined function")
def _(tmp: Path):
    lead = dict(ALICE, role="CTO / Product")
    seller = dict(CAROL, id="dave", role="sales")
    registry = reg.load(write_registry(tmp, [lead, BOB, CAROL, seller]))
    assert [p.id for p in registry.holding("CTO / Product")] == ["alice"]
    assert [p.id for p in registry.holding("cto/product")] == ["alice"], "case and spacing do not count"
    assert [p.id for p in registry.holding("Product")] == ["alice"], "one function of a joined role"
    assert [p.id for p in registry.holding("Sales")] == ["bob", "dave"], "everybody who holds it, in order"
    assert registry.holding("Sale") == (), "nothing matches by substring"
    assert registry.holding("") == () and registry.holding(None) == ()
    assert registry.roles() == ("CTO / Product", "sales", "content"), registry.roles()
    # A role that exists whole is never widened by a part of somebody else's.
    both = reg.load(write_registry(tmp, [dict(ALICE, role="Product"), dict(BOB, role="Product / Sales")]))
    assert [p.id for p in both.holding("Product")] == ["alice"]


@case("1.8 the channels of a person keep the order they were written in — it is their priority")
def _(tmp: Path):
    two = dict(ALICE, channels=[{"channel": "whatsapp", "address": "Alice"}, {"channel": "telegram", "address": "42"}])
    registry = reg.load(write_registry(tmp, [two]))
    assert [c.name for c in registry.get("alice").channels] == ["whatsapp", "telegram"]
    two["channels"].reverse()
    registry = reg.load(write_registry(tmp, [two]))
    assert [c.name for c in registry.get("alice").channels] == ["telegram", "whatsapp"]


@case("1.9 `first_name` is an optional display name — read when written, absent or `unsettled` is None")
def _(tmp: Path):
    named = dict(ALICE, first_name="Alicja")
    unknown = dict(BOB, first_name="unsettled")
    registry = reg.load(write_registry(tmp, [named, unknown, CAROL]))
    assert registry.get("alice").name == "Alicja", registry.get("alice")
    assert registry.get("bob").name is None and "first_name" in registry.get("bob").unset
    assert registry.get("carol").name is None and "first_name" not in registry.get("carol").unset
    refused(tmp, [dict(ALICE, first_name=["Alicja"])], "first_name")


@case("1.10 `departments` is optional: a list of department folders, `[]` for none, absent or `unsettled` unknown")
def _(tmp: Path):
    registry = reg.load(write_registry(tmp, [dict(ALICE, departments=["SALES", "OPS"]), dict(BOB, departments=[]),
                                             dict(CAROL, departments="unsettled"), dict(ALICE, id="dave",
                                             git_identities=["dave@example.com"])]))
    assert registry.get("alice").departments == ("SALES", "OPS"), registry.get("alice")
    assert registry.get("bob").departments == (), "an empty list names no department — not unknown"
    assert registry.get("carol").departments is None and "departments" in registry.get("carol").unset
    assert registry.get("dave").departments is None and "departments" not in registry.get("dave").unset
    refused(tmp, [dict(ALICE, departments="SALES")], "departments")
    refused(tmp, [dict(ALICE, departments=["SALES", "SALES"])], "listed twice")
    refused(tmp, [dict(ALICE, departments=["departments/SALES"])], "not a department folder name")
    refused(tmp, [dict(ALICE, departments=[""])], "not a department folder name")


@case("1.11 `left_on` is optional: the first day without the company; absent means active, anything but a day is refused")
def _(tmp: Path):
    registry = reg.load(write_registry(tmp, [dict(ALICE, left_on="2020-01-01"),
                                             dict(BOB, left_on=date(2999, 1, 1)), CAROL]))
    alice = registry.get("alice")
    assert alice.left == date(2020, 1, 1), "a quoted day reads as a day"
    assert not alice.active_on(date(2020, 1, 1)) and alice.active_on(date(2019, 12, 31)), "the day itself is without"
    assert not alice.active_on()
    assert registry.get("bob").left == date(2999, 1, 1) and registry.get("bob").active_on(), "a planned departure"
    assert registry.get("carol").left is None and registry.get("carol").active_on()
    assert "left_on" not in alice.unset
    refused(tmp, [dict(ALICE, left_on="unsettled")], "left_on")
    refused(tmp, [dict(ALICE, left_on="wczoraj")], "left_on")
    refused(tmp, [dict(ALICE, left_on=20200101)], "left_on")
    refused(tmp, [dict(ALICE, left_on=datetime(2020, 1, 1, 10, 0))], "left_on")


@case("1.12 a person who left holds no role any more, yet still answers for their commits")
def _(tmp: Path):
    gone = dict(BOB, left_on="2020-01-01")
    registry = reg.load(write_registry(tmp, [ALICE, gone, dict(CAROL, role="engineering")]))
    assert registry.holding("sales") == (), "nobody active holds the role of the person who left"
    assert [p.id for p in registry.holding("engineering")] == ["alice", "carol"]
    assert registry.roles() == ("engineering",), registry.roles()
    assert registry.person_for_email("bob@home.example").id == "bob", "past commits still resolve"
    later = reg.load(write_registry(tmp, [ALICE, dict(BOB, left_on="2999-01-01")]))
    assert [p.id for p in later.holding("sales")] == ["bob"], "a planned departure counts from its day"


@case("1.13 `meeting_tools` is optional: a list of tool ids in the order written, `[]` for none, absent or `unsettled` unknown")
def _(tmp: Path):
    registry = reg.load(write_registry(tmp, [dict(ALICE, meeting_tools=["wispr-flow", "clickup-notetaker"]),
                                             dict(BOB, meeting_tools=[]), dict(CAROL, meeting_tools="unsettled"),
                                             dict(ALICE, id="dave", git_identities=["dave@example.com"])]))
    assert registry.get("alice").meeting_tools == ("wispr-flow", "clickup-notetaker"), registry.get("alice")
    assert registry.get("bob").meeting_tools == (), "an empty list names no tool — not unknown"
    assert registry.get("carol").meeting_tools is None and "meeting_tools" in registry.get("carol").unset
    assert registry.get("dave").meeting_tools is None and "meeting_tools" not in registry.get("dave").unset
    refused(tmp, [dict(ALICE, meeting_tools="wispr-flow")], "meeting_tools")
    refused(tmp, [dict(ALICE, meeting_tools=["wispr-flow", "wispr-flow"])], "listed twice")
    refused(tmp, [dict(ALICE, meeting_tools=["Wispr Flow"])], "not a tool id")
    refused(tmp, [dict(ALICE, meeting_tools=[""])], "not a tool id")


@case("1.14 a registry still holding `nieustalone` (the marker before 23.10.2026) is the old shape — refused with the places and the command, never read as new")
def _(tmp: Path):
    old_carol = {**CAROL, "git_identities": "nieustalone"}
    old_alice = {**ALICE, "channels": [{"channel": "telegram", "address": "nieustalone"}]}
    for people in ([old_carol], [BOB, old_alice], [CAROL, old_carol]):    # an old value alone, in a channel, next to a new one
        try:
            reg.load(write_registry(tmp, people))
        except reg.RegistryError as exc:
            text = str(exc)
            assert "old shape — `nieustalone` (now `unsettled`)" in text, text
            assert "migruj_unsettled.py . --write --paths" in text, text
        else:
            raise AssertionError(f"a registry with the old marker was read: {people}")
    try:
        reg.load(write_registry(tmp, [BOB, old_alice]))
    except reg.RegistryError as exc:
        assert "people[1] (alice).channels[0].address" in str(exc), str(exc)
    assert reg.load(write_registry(tmp, [BOB, ALICE, CAROL])).ids() == ("bob", "alice", "carol")
    # a sentence that merely contains the word is text, not the marker
    wordy = {**ALICE, "preferences": "Odpowiada wieczorem; godziny nieustalone."}
    assert reg.load(write_registry(tmp, [wordy])).get("alice").preferences.startswith("Odpowiada")


@case("1.15 the tools that resolve a person through the reader report the old shape instead of a wrong answer")
def _(tmp: Path):
    repo = make_repo(tmp)
    path = write_registry(tmp, [{**CAROL, "git_identities": "nieustalone"}])
    code = check.main(["--registry", str(path), "--schema", str(contract(tmp, ["carol", "everyone"])), "--repo", str(repo)])
    assert code == 2, code


@case("2.1 without markers the script refuses and names the two lines to add")
def _(tmp: Path):
    registry = reg.load(write_registry(tmp, [ALICE]))
    try:
        regen_team.replace_region("# Team\n\nprose\n", regen_team.render(registry), "team.md")
    except regen_team.MarkerError as exc:
        assert "<!-- PEOPLE:START -->" in str(exc) and "<!-- PEOPLE:END -->" in str(exc), str(exc)
        return
    raise AssertionError("team file without markers was rewritten")


@case("2.2 the region is rewritten, text outside it untouched, and a second run changes nothing")
def _(tmp: Path):
    registry = write_registry(tmp, [ALICE, CAROL])
    team = tmp / "team.md"
    before, after = "# Team\n\nIntro.\n\n", "\n\n## Hand-written\nKeep | this.\n"
    team.write_text(f"{before}<!-- PEOPLE:START -->\nstale\n<!-- PEOPLE:END -->{after}",
                    encoding="utf-8")
    assert regen_team.main(["--registry", str(registry), "--team", str(team), "--check"]) == 1
    assert regen_team.main(["--registry", str(registry), "--team", str(team)]) == 0
    text = team.read_text(encoding="utf-8")
    assert text.startswith(before) and text.endswith(after), text
    assert "stale" not in text and "| `alice` | engineering | alice@example.com | telegram |" in text
    assert "| `carol` | content | not established | not established | not established |" in text
    assert regen_team.main(["--registry", str(registry), "--team", str(team), "--check"]) == 0
    assert team.read_text(encoding="utf-8") == text


@case("2.3 two regions, or a marker in the middle of a line, are refused")
def _(tmp: Path):
    region = regen_team.render(reg.load(write_registry(tmp, [ALICE])))
    for text in (
        "<!-- PEOPLE:START -->\n<!-- PEOPLE:END -->\n<!-- PEOPLE:START -->\n<!-- PEOPLE:END -->\n",
        "see <!-- PEOPLE:START -->\n<!-- PEOPLE:END -->\n",
    ):
        try:
            regen_team.replace_region(text, region, "team.md")
        except regen_team.MarkerError:
            continue
        raise AssertionError(f"accepted: {text!r}")


@case("2.4 the team region keeps a person who left, with the day beside the role")
def _(tmp: Path):
    region = regen_team.render(reg.load(write_registry(
        tmp, [ALICE, dict(BOB, left_on="2020-01-01"), dict(CAROL, left_on="2999-01-01")])))
    assert "| `alice` | engineering |" in region, region
    assert "| `bob` | sales (left 2020-01-01) |" in region, region
    assert "| `carol` | content (leaves 2999-01-01) |" in region, region


# --- 3. check -----------------------------------------------------------------


@case("3.1 every owner and author resolves — exit 0, nothing missing")
def _(tmp: Path):
    repo = make_repo(tmp)
    commit_as(repo, "Bob", "bob@home.example", "bob-work")
    registry_path = write_registry(tmp, [ALICE, BOB])
    schema = contract(tmp, ["alice", "bob", "everyone"])
    report = check.run_check(reg.load(registry_path), schema, repo, "30.days")
    assert report.owners_checked == ["alice", "bob"], report.owners_checked
    assert report.missing_count == 0 and report.authors_unknown == [], report
    assert report.authors_resolved == {"alice@example.com": "alice", "bob@home.example": "bob"}
    with contextlib.redirect_stdout(io.StringIO()):
        code = check.main(["--registry", str(registry_path), "--schema", str(schema), "--repo", str(repo)])
    assert code == 0, code


@case("3.2 a new station and a missing owner are reported, and the exit code says so")
def _(tmp: Path):
    repo = make_repo(tmp)
    commit_as(repo, "Alice", "alice@laptop.example", "from-a-new-machine")
    registry_path = write_registry(tmp, [ALICE])
    schema = contract(tmp, ["alice", "dave", "everyone"])
    report = check.run_check(reg.load(registry_path), schema, repo, "30.days")
    assert report.owners_missing == ["dave"], report.owners_missing
    assert report.authors_unknown == ["alice@laptop.example"], report.authors_unknown
    assert report.missing_count == 2
    text = check.render(report, reg.load(registry_path))
    assert check.UNKNOWN_AUTHOR in text and "`dave`" in text, text
    code = check.main(["--registry", str(registry_path), "--schema", str(schema),
                       "--repo", str(repo)])
    assert code == check.MISSING_EXIT == 3, code  # a state described; 1 is a script that broke


@case("3.3 the shared owner is skipped as a person, and an entry for it is itself a finding")
def _(tmp: Path):
    repo = make_repo(tmp)
    everyone = {**CAROL, "id": "everyone"}
    registry = reg.load(write_registry(tmp, [ALICE, everyone]))
    report = check.run_check(registry, contract(tmp, ["alice", "everyone"]), repo, "30.days")
    assert report.owners_checked == ["alice"], report.owners_checked
    assert report.shared_owner_has_entry and report.missing_count == 1, report


@case("3.4 a deployment without a task contract still checks the commit authors")
def _(tmp: Path):
    repo = make_repo(tmp)
    report = check.run_check(reg.load(write_registry(tmp, [ALICE])), tmp / "absent.yaml",
                             repo, "30.days")
    assert not report.contract_found and report.missing_count == 0, report


@case("3.5 an agent's entry names the author of its commits and holds no role — nobody is addressed through it")
def _(tmp: Path):
    agent = {"id": "agent", "first_name": "Agent", "role": "unsettled", "git_identities": ["noreply@example.com"],
             "channels": "unsettled", "preferences": "unsettled"}
    repo = make_repo(tmp)
    commit_as(repo, "Agent", "noreply@example.com", "cloud-session")
    registry = reg.load(write_registry(tmp, [ALICE, agent]))
    report = check.run_check(registry, contract(tmp, ["alice", "everyone"]), repo, "30.days")
    assert report.authors_resolved["noreply@example.com"] == "agent", report.authors_resolved
    assert report.authors_unknown == [] and report.missing_count == 0, report
    assert registry.person_for_email("noreply@example.com").name == "Agent"
    assert registry.roles() == ("engineering",), "an entry with no role adds none to the roles somebody holds"
    assert registry.holding("unsettled") == () and registry.holding("Agent") == ()


def departments_contract(tmp: Path, repo: Path, owners: list[str], names: list[str]) -> Path:
    """A task contract with a department root in `repo`, and one folder with the marker per name."""
    for name in names:
        (repo / "departments" / name).mkdir(parents=True)
        (repo / "departments" / name / "box.yaml").write_text(f"name: {name}\n", encoding="utf-8")
    (repo / "departments" / "NOT_A_DEPARTMENT").mkdir(parents=True)
    path = tmp / "schema.yaml"
    path.write_text(yaml.safe_dump({"owners": owners, "shared_owner": "everyone",
                                    "departments": {"roots": ["departments"], "marker": "box.yaml"}}),
                    encoding="utf-8")
    return path


@case("3.6 a department a person names must be a department folder; owners with none set are listed")
def _(tmp: Path):
    repo = make_repo(tmp)
    schema = departments_contract(tmp, repo, ["alice", "bob", "carol", "everyone"], ["SALES", "OPS"])
    registry_path = write_registry(tmp, [dict(ALICE, departments=["SALES"]), dict(BOB, departments=[]), CAROL])
    report = check.run_check(reg.load(registry_path), schema, repo, "30.days")
    assert report.departments_known == ["OPS", "SALES"], report.departments_known
    assert report.departments_unknown == {} and report.missing_count == 0, report
    assert report.departments_not_set == ["carol"], "bob says none, carol says nothing"
    assert "`carol`" in check.render(report, reg.load(registry_path))
    registry_path = write_registry(tmp, [dict(ALICE, departments=["SALES", "NOT_A_DEPARTMENT", "Sales"]), BOB, CAROL])
    report = check.run_check(reg.load(registry_path), schema, repo, "30.days")
    assert report.departments_unknown == {"alice": ["NOT_A_DEPARTMENT", "Sales"]}, report.departments_unknown
    assert report.missing_count == 2, report.missing_count
    assert "UNKNOWN  `alice` names department `Sales`" in check.render(report, reg.load(registry_path))
    assert check.main(["--registry", str(registry_path), "--schema", str(schema), "--repo", str(repo)]) == 3


@case("3.7 without a task contract there is no department, so any name is unknown")
def _(tmp: Path):
    repo = make_repo(tmp)
    report = check.run_check(reg.load(write_registry(tmp, [dict(ALICE, departments=["SALES"])])),
                             tmp / "absent.yaml", repo, "30.days")
    assert report.departments_unknown == {"alice": ["SALES"]} and report.missing_count == 1, report


@case("3.9 a commit after its author left is a finding; an owner who left is listed as information")
def _(tmp: Path):
    repo = make_repo(tmp)
    commit_as(repo, "Bob", "bob@home.example", "after-leaving")
    registry_path = write_registry(tmp, [ALICE, dict(BOB, left_on="2020-01-01"), dict(CAROL, left_on="2999-01-01")])
    schema = contract(tmp, ["alice", "bob", "carol", "everyone"])
    report = check.run_check(reg.load(registry_path), schema, repo, "30.days")
    assert report.authors_resolved["bob@home.example"] == "bob", "the person who left still resolves"
    assert list(report.departed_commits) == ["bob"], report.departed_commits
    found = report.departed_commits["bob"]
    assert found["left"] == "2020-01-01" and found["count"] == 1 and found["emails"] == ["bob@home.example"], found
    assert report.owners_left == {"bob": "2020-01-01", "carol": "2999-01-01"}, report.owners_left
    assert report.missing_count == 1, "only the commit is a failure; the owners are information"
    text = check.render(report, reg.load(registry_path))
    assert "AFTER    `bob` left on 2020-01-01" in text and "access not revoked" in text, text
    assert "`carol` (2999-01-01)" in text, text
    assert check.main(["--registry", str(registry_path), "--schema", str(schema), "--repo", str(repo)]) == 3
    # Work done before the day the person leaves is no finding.
    registry_path = write_registry(tmp, [ALICE, dict(BOB, left_on="2999-01-01")])
    report = check.run_check(reg.load(registry_path), contract(tmp, ["alice", "bob", "everyone"]), repo, "30.days")
    assert report.departed_commits == {} and report.missing_count == 0, report


@case("3.10 a client's starting registry names the vendor's build, so its commits are no gap and no role")
def _(tmp: Path):
    raise unittest.SkipTest("(b) the client's starting registry is not part of the public version")
    starting = reg.TOOL_DIR.parent / "_client" / "company" / "people.yaml"
    repo = make_repo(tmp, email="proba@example.invalid")
    report = check.run_check(reg.load(starting), contract(tmp, ["alice", "bob", "shared"], shared="shared"),
                             repo, "30.days")
    assert report.authors_resolved.get("proba@example.invalid") == "budowa-repozytorium", report.authors_resolved
    assert not report.authors_unknown, report.authors_unknown
    build = reg.load(starting).get("budowa-repozytorium")
    assert build.role is None and build.channels == (), "the build approves nothing and is reached by nobody"


@case("3.11 --signal hands the heartbeat one item per finding and exits 0 whatever it found")
def _(tmp: Path):
    repo = make_repo(tmp)
    commit_as(repo, "Alice", "alice@laptop.example", "from-a-new-machine")
    registry_path = write_registry(tmp, [ALICE])
    schema = contract(tmp, ["alice", "dave", "everyone"])
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = check.main(["--registry", str(registry_path), "--schema", str(schema),
                           "--repo", str(repo), "--signal"])
    assert code == 0, code
    reading = json.loads(out.getvalue())
    assert reading["value"] == 2 == len(reading["items"]), reading
    assert reading["details"]["owners_missing"] == 1 and reading["details"]["authors_unknown"] == 1, reading
    assert {(i["kind"], i["who"]) for i in reading["items"]} == {
        ("owner-missing", "dave"), ("author-unknown", "alice@laptop.example")}, reading
    # An input that cannot be read stays exit 2: the heartbeat shows a signal it could not compute.
    with contextlib.redirect_stdout(io.StringIO()):
        broken = check.main(["--registry", str(tmp / "absent.yaml"), "--schema", str(schema),
                             "--repo", str(repo), "--signal"])
    assert broken == 2, broken
@case("3.12 a check that breaks ends with 1, never with the code of a finding")
def _(tmp: Path):
    # Exit 1 is what Python gives a script that broke; a finding is 3, so whoever reads the code can tell them apart.
    repo = make_repo(tmp)
    argv = ["--registry", str(write_registry(tmp, [ALICE])), "--schema", str(contract(tmp, ["alice", "everyone"])),
            "--repo", str(repo)]
    program = ("import sys; sys.path.insert(0, sys.argv[1]); import check\n"
               "def broken(*_args): raise RuntimeError('a bug in the check')\n"
               "check.run_check = broken\n"
               "sys.exit(check.main(sys.argv[2:]))\n")
    proc = subprocess.run([sys.executable, "-c", program, str(reg.TOOL_DIR), *argv],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert proc.returncode == 1 != check.MISSING_EXIT, (proc.returncode, proc.stderr)
    assert "RuntimeError: a bug in the check" in proc.stderr, proc.stderr


# --- 4. station identity --------------------------------------------------------


def run_identity(repo: Path, registry: Path, *args: str) -> int:
    return identity.main([*args, "--repo", str(repo), "--registry", str(registry)])


@case("4.1 no identity file is a gap, with the person git suggests")
def _(tmp: Path):
    repo = make_repo(tmp)
    station = identity.inspect(reg.load(write_registry(tmp, [ALICE, BOB])), repo)
    assert [c for c, _ in station.gaps] == [identity.GAP_NO_FILE], station.gaps
    assert station.git_person == "alice" and "alice" in station.gaps[0][1]


@case("4.2 --init writes one line of data; a second run changes nothing; read joins the entry")
def _(tmp: Path):
    repo = make_repo(tmp)
    registry = write_registry(tmp, [ALICE, BOB])
    assert run_identity(repo, registry, "--init", "alice") == 0
    text = (repo / identity.IDENTITY_FILE).read_text(encoding="utf-8")
    assert text.count("person: alice") == 1 and "engineering" not in text, text
    assert run_identity(repo, registry, "--init", "alice") == 0
    assert (repo / identity.IDENTITY_FILE).read_text(encoding="utf-8") == text
    station = identity.inspect(reg.load(registry), repo)
    assert station.person.role == "engineering" and station.gaps == [], station
    assert git(repo, "status", "--porcelain") == "", "identity file is not ignored"


@case("4.3 the user's own notes survive: appended to, and only the person line is replaced")
def _(tmp: Path):
    repo = make_repo(tmp)
    registry = write_registry(tmp, [ALICE, BOB])
    notes = "# My notes\n\nPrefer short answers.\n"
    (repo / identity.IDENTITY_FILE).write_text(notes, encoding="utf-8")
    assert run_identity(repo, registry, "--init", "alice") == 0
    text = (repo / identity.IDENTITY_FILE).read_text(encoding="utf-8")
    assert text.startswith(notes) and text.rstrip().endswith("person: alice"), text
    assert run_identity(repo, registry, "--init", "bob") == 1  # a different id needs --force
    assert run_identity(repo, registry, "--init", "bob", "--force") == 1  # gap: git says alice
    replaced = (repo / identity.IDENTITY_FILE).read_text(encoding="utf-8")
    assert replaced == text.replace("person: alice", "person: bob"), replaced


@case("4.4 an unknown id, and a file git would not ignore, are refused before writing")
def _(tmp: Path):
    repo = make_repo(tmp)
    registry = write_registry(tmp, [ALICE])
    assert run_identity(repo, registry, "--init", "zoe") == 1
    (repo / ".gitignore").write_text("", encoding="utf-8")
    assert run_identity(repo, registry, "--init", "alice") == 1
    assert not (repo / identity.IDENTITY_FILE).exists()


@case("4.5 a station whose git address belongs to someone else, or to nobody, is a gap")
def _(tmp: Path):
    repo = make_repo(tmp, email="bob@example.com")
    registry = write_registry(tmp, [ALICE, BOB])
    (repo / identity.IDENTITY_FILE).write_text("person: alice\n", encoding="utf-8")
    station = identity.inspect(reg.load(registry), repo)
    assert [c for c, _ in station.gaps] == [identity.GAP_GIT_OTHER], station.gaps
    git(repo, "config", "user.email", "alice@new-laptop.example")
    station = identity.inspect(reg.load(registry), repo)
    assert [c for c, _ in station.gaps] == [identity.GAP_GIT_UNREGISTERED], station.gaps


@case("4.6 a linked worktree resolves the identity written in the main working tree")
def _(tmp: Path):
    repo = make_repo(tmp)
    registry = write_registry(tmp, [ALICE])
    assert run_identity(repo, registry, "--init", "alice") == 0
    sibling = tmp / "sibling"
    git(repo, "worktree", "add", "-q", str(sibling))
    path, person_id = identity.find_identity(sibling)
    assert person_id == "alice" and path == (repo / identity.IDENTITY_FILE).resolve(), path


@case("4.7 --station names the machine once, beside the person, and keeps the user's notes")
def _(tmp: Path):
    repo = make_repo(tmp)
    registry = write_registry(tmp, [ALICE])
    assert run_identity(repo, registry, "--init", "alice") == 0
    station = identity.inspect(reg.load(registry), repo)
    assert station.name is None and station.gaps == [], station    # no name is not a gap
    assert "Station name: not set" in identity.render(station)
    path = repo / identity.IDENTITY_FILE
    path.write_text(path.read_text(encoding="utf-8") + "\n## My notes\n\nPrefer short answers.\n", encoding="utf-8")
    assert run_identity(repo, registry, "--station", "alices-mac") == 0
    text = path.read_text(encoding="utf-8")
    assert "person: alice\nstation: alices-mac\n" in text and text.count("station: alices-mac") == 1, text
    assert text.rstrip().endswith("Prefer short answers."), text
    assert identity.inspect(reg.load(registry), repo).name == "alices-mac"
    assert run_identity(repo, registry, "--station", "alices-mac") == 0
    assert (repo / identity.IDENTITY_FILE).read_text(encoding="utf-8") == text
    assert run_identity(repo, registry, "--station", "other-mac") == 1            # given once
    assert run_identity(repo, registry, "--station", "Alice's Mac") == 1          # not a name
    assert run_identity(repo, registry, "--station", "other-mac", "--force") == 0
    replaced = (repo / identity.IDENTITY_FILE).read_text(encoding="utf-8")
    assert replaced == text.replace("station: alices-mac", "station: other-mac"), replaced


@case("4.8 a person named by STATION_PERSON is no gap, and the output says where it came from")
def _(tmp: Path):
    repo = make_repo(tmp)
    registry = write_registry(tmp, [ALICE, BOB])
    (repo / identity.IDENTITY_FILE).write_text("person: bob\n", encoding="utf-8")
    os.environ[identity.PERSON_ENV] = "alice"
    try:
        station = identity.inspect(reg.load(registry), repo)
        assert station.person_id == "alice" and station.identity_file is None, station
        assert station.gaps == [], station.gaps
        assert "Station identity: alice (from $STATION_PERSON)" in identity.render(station)
        assert '"person_from": "$STATION_PERSON"' in identity.as_json(station)
    finally:
        os.environ.pop(identity.PERSON_ENV, None)


@case("4.9 GIT_AUTHOR_EMAIL wins over git config, as it does for git — and the output says where the address came from")
def _(tmp: Path):
    repo = make_repo(tmp, email="bob@example.com")        # the config names somebody else, like the agent's in a cloud session
    registry = write_registry(tmp, [ALICE, BOB])
    (repo / identity.IDENTITY_FILE).write_text("person: alice\n", encoding="utf-8")
    try:
        os.environ[identity.AUTHOR_EMAIL_ENV] = "alice@example.com"
        station = identity.inspect(reg.load(registry), repo)
        assert station.gaps == [] and station.git_person == "alice", station
        assert "This station's $GIT_AUTHOR_EMAIL: alice@example.com -> `alice`" in identity.render(station)
        assert '"git_email_from": "$GIT_AUTHOR_EMAIL"' in identity.as_json(station)
        os.environ[identity.AUTHOR_EMAIL_ENV] = "bob@example.com"
        station = identity.inspect(reg.load(registry), repo)
        assert [c for c, _ in station.gaps] == [identity.GAP_GIT_OTHER], station.gaps
        assert "$GIT_AUTHOR_EMAIL bob@example.com belongs to `bob`" in station.gaps[0][1], station.gaps
        os.environ[identity.AUTHOR_EMAIL_ENV] = "   "      # blank counts as unset: git config answers
        station = identity.inspect(reg.load(registry), repo)
        assert station.git_email_from == identity.FROM_CONFIG, station
        assert "git user.email bob@example.com belongs to `bob`" in station.gaps[0][1], station.gaps
    finally:
        os.environ.pop(identity.AUTHOR_EMAIL_ENV, None)


@case("4.10 a station with no git address yet: --init and --station still write and exit 0, the gap names the command")
def _(tmp: Path):
    repo = make_repo(tmp)
    git(repo, "config", "--unset", "user.email")
    registry = write_registry(tmp, [ALICE, BOB])
    isolated = {"GIT_CONFIG_GLOBAL": str(tmp / "no-global-config"), "GIT_CONFIG_NOSYSTEM": "1"}
    saved = {k: os.environ.get(k) for k in isolated}
    os.environ.update(isolated)                 # a clean station: no address in the user's or the system's config
    try:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert run_identity(repo, registry, "--init", "alice") == 0, out.getvalue()
            assert run_identity(repo, registry, "--station", "alice-pc") == 0, out.getvalue()
        assert "git config user.email alice@example.com" in out.getvalue(), out.getvalue()
        assert "not a failure of the write" in out.getvalue(), out.getvalue()
        assert "person: alice" in (repo / identity.IDENTITY_FILE).read_text(encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            assert run_identity(repo, registry) == 1          # read alone: the gap is still a gap
        git(repo, "config", "user.email", "alice@example.com")
        with contextlib.redirect_stdout(io.StringIO()):
            assert run_identity(repo, registry) == 0
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


# --- 5. writing to the registry -------------------------------------------------------

# Hand-written, as the real registry is: comments at the top and inside an entry, blank lines
# between entries, a quoted numeric address, one entry with departments, one with meeting tools.
REGISTRY_TEXT = """\
# The people registry of a test deployment — this comment is kept byte for byte.
#
# Rules: every entry carries five fields; `unsettled` for what is not known.

people:
  - id: alice
    first_name: Alicja
    role: CTO / Product
    meeting_tools: [wispr-flow]
    git_identities:
      - alice@example.com
    channels:
      # a comment inside an entry, above its channel
      - channel: telegram
        address: "42"
    preferences: unsettled

  - id: bob
    first_name: Bob
    role: Sales
    departments: [SALES]
    git_identities:
      - bob@example.com
    channels:
      - channel: whatsapp
        address: Bob
    preferences: unsettled

  # Not a person: the vendor's support, a standing addressee.
  - id: support
    role: Vendor support
    git_identities: unsettled
    channels:
      - channel: github-issues
        address: acme/repo
    preferences: unsettled
"""


def register_fixture(tmp: Path, text: str = REGISTRY_TEXT) -> tuple[Path, Path, Path]:
    """A hand-written registry, and a task contract whose layout has the departments SALES and OPS."""
    path = tmp / "people.yaml"
    path.write_bytes(text.encode("utf-8"))
    repo = tmp / "repo"
    schema = departments_contract(tmp, repo, ["alice", "bob", "everyone"], ["SALES", "OPS"])
    return path, schema, repo


def run_register(path: Path, schema: Path, repo: Path, *args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = register.main([*args, "--registry", str(path), "--schema", str(schema), "--repo", str(repo)])
        except SystemExit as exc:  # argparse refuses a mistaken call through SystemExit
            code = exc.code
    return code, out.getvalue(), err.getvalue()


ADD_CAROL = ("add", "--id", "carol", "--role", "Content", "--name", "Karolina", "--git", "Carol@Example.com",
             "--channel", "telegram=4815162342", "--channel", "email", "--departments", "SALES,OPS",
             "--meeting-tools", "wispr-flow")

CAROL_ENTRY = """
  - id: carol
    first_name: Karolina
    role: Content
    departments: [SALES, OPS]
    meeting_tools: [wispr-flow]
    git_identities:
      - carol@example.com
    channels:
      - channel: telegram
        address: "4815162342"
      - channel: email
    preferences: unsettled
"""


@case("5.1 without --write the plan is a diff and the file stays as it was")
def _(tmp: Path):
    path, schema, repo = register_fixture(tmp)
    code, out, _ = run_register(path, schema, repo, *ADD_CAROL)
    assert code == 0, code
    assert out.startswith("--- a/") and "+  - id: carol" in out and "+    departments: [SALES, OPS]" in out, out
    assert "nothing written" in out, out
    code, out, _ = run_register(path, schema, repo, "set", "support", "--departments", "OPS")
    assert code == 0 and "+    departments: [OPS]" in out, out
    assert path.read_bytes() == REGISTRY_TEXT.encode("utf-8"), "a plan wrote to the registry"


@case("5.2 add --write appends one entry in the entries' style; the rest is byte for byte, the file still loads")
def _(tmp: Path):
    path, schema, repo = register_fixture(tmp)
    code, out, err = run_register(path, schema, repo, *ADD_CAROL, "--write")
    assert code == 0, err
    assert "added `carol`" in out and "check.py" in out and len(out.strip().splitlines()) == 1, out
    assert path.read_text(encoding="utf-8") == REGISTRY_TEXT + CAROL_ENTRY, path.read_text(encoding="utf-8")
    carol = reg.load(path).get("carol")
    assert carol.name == "Karolina" and carol.role == "Content" and carol.emails == ("carol@example.com",)
    assert [(c.name, c.address) for c in carol.channels] == [("telegram", "4815162342"), ("email", None)]
    assert carol.departments == ("SALES", "OPS") and carol.meeting_tools == ("wispr-flow",)
    assert carol.unset == ("preferences",), carol.unset
    assert sorted(p.name for p in tmp.iterdir()) == ["people.yaml", "repo", "schema.yaml"], "a temporary file was left"


@case("5.3 what the command was not given is written `unsettled`, never guessed")
def _(tmp: Path):
    path, schema, repo = register_fixture(tmp)
    code, _, err = run_register(path, schema, repo, "add", "--id", "dave", "--role", "Ops", "--write")
    assert code == 0, err
    assert path.read_text(encoding="utf-8").endswith(
        "\n\n  - id: dave\n    role: Ops\n    git_identities: unsettled\n    channels: unsettled\n"
        "    preferences: unsettled\n"), path.read_text(encoding="utf-8")
    dave = reg.load(path).get("dave")
    assert dave.unset == ("git_identities", "channels", "preferences") and dave.departments is None, dave


@case("5.4 add refuses an id that exists, another person's e-mail, an id of the wrong shape and the shared owner")
def _(tmp: Path):
    path, schema, repo = register_fixture(tmp)
    for args, needle in (
        (("--id", "bob", "--role", "Sales"), "already has an entry"),
        (("--id", "dave", "--role", "Ops", "--git", "BOB@example.com"), "already belongs to `bob`"),
        (("--id", "Dave Smith", "--role", "Ops"), "is not an id"),
        (("--id", "everyone", "--role", "Ops"), "shared owner"),
        (("--id", "dave", "--role", "Ops", "--departments", "SALES,MARKETING"), "no department `MARKETING`"),
        (("--id", "dave", "--role", "Ops", "--git", "dave@example.com", "--git", "dave@example.com"), "listed twice"),
        (("--id", "dave", "--role", "Ops", "--channel", "telegram=1", "--channel", "telegram=2"), "listed twice"),
        (("--id", "dave", "--role", "Ops", "--channel", "telegram="), "the address is empty"),
        (("--id", "dave", "--role", "Ops", "--git", "not-an-address"), "not an e-mail address"),
    ):
        code, _, err = run_register(path, schema, repo, "add", *args, "--write")
        assert code == 1 and needle in err, (args, code, err)
    code, _, _ = run_register(path, schema, repo, "add", "--id", "dave", "--write")  # --role missing
    assert code == 1, code
    assert path.read_bytes() == REGISTRY_TEXT.encode("utf-8"), "a refused call wrote to the registry"


@case("5.5 set inserts a missing field where the registry keeps it — under the role, departments before meeting tools")
def _(tmp: Path):
    path, schema, repo = register_fixture(tmp)
    assert run_register(path, schema, repo, "set", "alice", "--departments", "SALES", "--write")[0] == 0
    expected = REGISTRY_TEXT.replace("    role: CTO / Product\n", "    role: CTO / Product\n    departments: [SALES]\n", 1)
    assert path.read_text(encoding="utf-8") == expected, path.read_text(encoding="utf-8")
    assert run_register(path, schema, repo, "set", "bob", "--meeting-tools", "wispr-flow,new-tool", "--write")[0] == 0
    expected = expected.replace("    departments: [SALES]\n    git_identities:\n      - bob@",
                                "    departments: [SALES]\n    meeting_tools: [wispr-flow, new-tool]\n"
                                "    git_identities:\n      - bob@", 1)
    assert path.read_text(encoding="utf-8") == expected, path.read_text(encoding="utf-8")
    code, _, err = run_register(path, schema, repo, "set", "support", "--meeting-tools", "", "--departments", "OPS",
                                "--write")
    assert code == 0, err
    expected = expected.replace("    role: Vendor support\n",
                                "    role: Vendor support\n    departments: [OPS]\n    meeting_tools: []\n", 1)
    assert path.read_text(encoding="utf-8") == expected, path.read_text(encoding="utf-8")
    support = reg.load(path).get("support")
    assert support.departments == ("OPS",) and support.meeting_tools == (), support


@case("5.6 set --departments \"\" writes `[]` in place; the same list again changes nothing")
def _(tmp: Path):
    path, schema, repo = register_fixture(tmp)
    code, out, _ = run_register(path, schema, repo, "set", "bob", "--departments", "SALES", "--write")
    assert code == 0 and "no change" in out, out
    assert path.read_bytes() == REGISTRY_TEXT.encode("utf-8")
    assert run_register(path, schema, repo, "set", "bob", "--departments", "", "--write")[0] == 0
    assert path.read_text(encoding="utf-8") == REGISTRY_TEXT.replace("    departments: [SALES]\n", "    departments: []\n")
    assert reg.load(path).get("bob").departments == ()


@case("5.7 set refuses an unknown department, a folder without the marker, a person with no entry and nothing to set")
def _(tmp: Path):
    path, schema, repo = register_fixture(tmp)
    for args, needle in (
        (("set", "bob", "--departments", "SALES,MARKETING"), "no department `MARKETING`"),
        (("set", "bob", "--departments", "NOT_A_DEPARTMENT"), "no department `NOT_A_DEPARTMENT`"),
        (("set", "bob", "--departments", "SALES,,OPS"), "an empty name"),
        (("set", "bob", "--meeting-tools", "Wispr Flow"), "not a tool id"),
        (("set", "zoe", "--departments", "SALES"), "has no entry"),
        (("set", "bob"), "nothing to set"),
    ):
        code, _, err = run_register(path, schema, repo, *args, "--write")
        assert code == 1 and needle in err, (args, code, err)
    assert path.read_bytes() == REGISTRY_TEXT.encode("utf-8"), "a refused call wrote to the registry"
    # Without a task contract there is no department to name.
    code, _, err = run_register(path, tmp / "absent.yaml", repo, "set", "bob", "--departments", "OPS")
    assert code == 1 and "the departments are none" in err, err


@case("5.8 a list written as a block is replaced by one flow line; the comment after it stays")
def _(tmp: Path):
    text = REGISTRY_TEXT.replace("    departments: [SALES]\n", "    departments:\n      - SALES\n      - OPS  # since May\n")
    path, schema, repo = register_fixture(tmp, text)
    assert run_register(path, schema, repo, "set", "bob", "--departments", "OPS", "--write")[0] == 0
    assert path.read_text(encoding="utf-8") == REGISTRY_TEXT.replace(
        "    departments: [SALES]\n", "    departments: [OPS]  # since May\n"), path.read_text(encoding="utf-8")


@case("5.9 add after an entry ending in a block mapping, into an empty list, and into a file with CRLF line breaks")
def _(tmp: Path):
    text = REGISTRY_TEXT.replace("    address: acme/repo\n    preferences: unsettled\n",
                                 "    address: acme/repo\n    preferences:\n      jezyk: en\n\n# end of the registry\n")
    path, schema, repo = register_fixture(tmp, text)
    assert run_register(path, schema, repo, *ADD_CAROL, "--write")[0] == 0
    assert path.read_text(encoding="utf-8") == text.replace(
        "      jezyk: en\n", "      jezyk: en\n" + CAROL_ENTRY, 1), path.read_text(encoding="utf-8")
    for empty in ("# header\npeople: []  # nobody yet\n", "# header\npeople:\n"):
        path.write_text(empty, encoding="utf-8")
        assert run_register(path, schema, repo, "add", "--id", "dave", "--role", "Ops", "--write")[0] == 0
        assert reg.load(path).ids() == ("dave",), path.read_text(encoding="utf-8")
        assert path.read_text(encoding="utf-8").startswith("# header\npeople:"), path.read_text(encoding="utf-8")
    crlf = REGISTRY_TEXT.replace("\n", "\r\n")
    path.write_bytes(crlf.encode("utf-8"))
    assert run_register(path, schema, repo, "set", "support", "--departments", "SALES", "--write")[0] == 0
    assert path.read_bytes() == crlf.replace("    role: Vendor support\r\n",
                                             "    role: Vendor support\r\n    departments: [SALES]\r\n").encode("utf-8")


@case("5.10 an unreadable registry is exit 2, and nothing is written")
def _(tmp: Path):
    path, schema, repo = register_fixture(tmp, REGISTRY_TEXT.replace("    preferences: unsettled\n", "", 1))
    code, _, err = run_register(path, schema, repo, *ADD_CAROL, "--write")
    assert code == 2 and "preferences" in err, err
    code, _, _ = run_register(tmp / "absent.yaml", schema, repo, "set", "bob", "--departments", "OPS")
    assert code == 2, code


@case("5.11 set --add-git and --add-channel append one item each in the list's own indentation; the plan comes first")
def _(tmp: Path):
    path, schema, repo = register_fixture(tmp)
    args = ("set", "bob", "--add-git", " Bob@Second.example ", "--add-channel", "email=bob@x.example")
    code, out, _ = run_register(path, schema, repo, *args)
    assert code == 0 and "+      - bob@second.example" in out and "+      - channel: email" in out, out
    assert path.read_bytes() == REGISTRY_TEXT.encode("utf-8"), "a plan wrote to the registry"
    code, out, err = run_register(path, schema, repo, *args, "--write")
    assert code == 0 and "git_identities + bob@second.example, channels + email for `bob`" in out, (out, err)
    expected = REGISTRY_TEXT.replace(
        "      - bob@example.com\n    channels:\n      - channel: whatsapp\n        address: Bob\n",
        "      - bob@example.com\n      - bob@second.example\n    channels:\n      - channel: whatsapp\n        address: Bob\n"
        "      - channel: email\n        address: bob@x.example\n", 1)
    assert path.read_text(encoding="utf-8") == expected, path.read_text(encoding="utf-8")
    bob = reg.load(path).get("bob")
    assert bob.emails == ("bob@example.com", "bob@second.example"), bob.emails
    assert [(c.name, c.address) for c in bob.channels] == [("whatsapp", "Bob"), ("email", "bob@x.example")]
    # after a comment above the channels, a quoted numeric address stays quoted
    assert run_register(path, schema, repo, "set", "alice", "--add-channel", "signal=4815162342", "--write")[0] == 0
    assert '      - channel: telegram\n        address: "42"\n      - channel: signal\n        address: "4815162342"\n' \
        in path.read_text(encoding="utf-8"), path.read_text(encoding="utf-8")


@case("5.12 an addition turns `unsettled` into a block list; what the person has is no change; the rest is refused")
def _(tmp: Path):
    path, schema, repo = register_fixture(tmp)
    assert run_register(path, schema, repo, "set", "support", "--add-git", "help@acme.example", "--write")[0] == 0
    assert "    role: Vendor support\n    git_identities:\n      - help@acme.example\n    channels:\n" \
        in path.read_text(encoding="utf-8"), path.read_text(encoding="utf-8")
    before = path.read_bytes()
    for args in (("--add-git", "BOB@example.com"), ("--add-channel", "whatsapp=Bob"),
                 ("--add-git", "bob@example.com", "--add-channel", "whatsapp=Bob", "--departments", "SALES")):
        code, out, _ = run_register(path, schema, repo, "set", "bob", *args, "--write")
        assert code == 0 and "no change" in out, (args, out)
    assert path.read_bytes() == before, "no change wrote to the registry"
    for args, needle in (
        (("set", "bob", "--add-git", "alice@example.com"), "already belongs to `alice`"),
        (("set", "bob", "--add-git", "not-an-address"), "not an e-mail address"),
        (("set", "bob", "--add-channel", "whatsapp=Robert"), "already a channel of `bob`, with another address"),
        (("set", "bob", "--add-channel", "email=a@x.example", "--add-channel", "email=b@x.example"),
         "already a channel of `bob`, with another address"),
        (("set", "bob", "--add-channel", "telegram="), "the address is empty"),
    ):
        code, _, err = run_register(path, schema, repo, *args, "--write")
        assert code == 1 and needle in err, (args, code, err)
    assert path.read_bytes() == before, "a refused call wrote to the registry"
    text = REGISTRY_TEXT.replace("    git_identities:\n      - bob@example.com\n", "    git_identities: [bob@example.com]\n")
    (tmp / "flow").mkdir()
    path, schema, repo = register_fixture(tmp / "flow", text)
    code, _, err = run_register(path, schema, repo, "set", "bob", "--add-git", "bob@second.example", "--write")
    assert code == 1 and "flow style" in err, err
    assert path.read_text(encoding="utf-8") == text


DATED = REGISTRY_TEXT.replace(
    "#\n# Rules:", "#\n# Last updated: 2026-01-02\n# Review cycle: with every new person\n#\n# Rules:", 1).replace(
    "      # a comment inside an entry, above its channel\n",
    "      # a comment inside an entry, above its channel\n      # Last updated: 2026-01-02 (not the header's)\n", 1)


@case("5.13 every write dates the header's `Last updated` line — only its date; a plan shows it, no change leaves it")
def _(tmp: Path):
    path, schema, repo = register_fixture(tmp, DATED)
    with mock.patch.object(register, "today", return_value=date(2030, 5, 6)):
        code, out, _ = run_register(path, schema, repo, "set", "bob", "--add-git", "bob@second.example")
        assert "-# Last updated: 2026-01-02\n+# Last updated: 2030-05-06\n" in out, out
        assert run_register(path, schema, repo, "set", "bob", "--add-git", "bob@second.example", "--write")[0] == 0
        text = path.read_text(encoding="utf-8")
        assert text == DATED.replace("# Last updated: 2026-01-02\n# Review", "# Last updated: 2030-05-06\n# Review", 1) \
            .replace("      - bob@example.com\n", "      - bob@example.com\n      - bob@second.example\n", 1), text
        assert "      # Last updated: 2026-01-02 (not the header's)\n" in text     # a comment in an entry stays
        code, out, _ = run_register(path, schema, repo, "set", "bob", "--departments", "SALES", "--write")
        assert code == 0 and "no change" in out and path.read_text(encoding="utf-8") == text, out
    with mock.patch.object(register, "today", return_value=date(2030, 7, 8)):
        assert run_register(path, schema, repo, "add", "--id", "dave", "--role", "Ops", "--write")[0] == 0
        assert "# Last updated: 2030-07-08\n# Review cycle: with every new person\n" in path.read_text(encoding="utf-8")
        assert path.read_text(encoding="utf-8").count("2030-07-08") == 1
    # a registry without the line gets none
    (tmp / "plain").mkdir()
    path, schema, repo = register_fixture(tmp / "plain")
    assert run_register(path, schema, repo, "set", "support", "--departments", "OPS", "--write")[0] == 0
    assert "Last updated" not in path.read_text(encoding="utf-8")


def run_case(fn) -> None:
    """One case as main() runs it: in a temporary directory of its own, with no person or commit
    author named by the environment — a session in the cloud may name both, and the cases build
    their own stations."""
    with mock.patch.dict(os.environ):
        os.environ.pop(identity.PERSON_ENV, None)
        os.environ.pop(identity.AUTHOR_EMAIL_ENV, None)
        with tempfile.TemporaryDirectory() as raw:
            fn(Path(raw).resolve())


def load_tests(loader, tests, pattern):
    """`unittest` finds no test class here, so a run of the test suites counted this file as
    zero tests and never ran it (item 16). One test per case, each run as main() runs it."""
    suite = unittest.TestSuite()
    for name, fn in CASES:
        suite.addTest(unittest.FunctionTestCase(lambda fn=fn: run_case(fn), description=name))
    return suite


def main() -> int:
    # A session in the cloud may name its person and its commit author in the environment; the cases build their own stations.
    os.environ.pop(identity.PERSON_ENV, None)
    os.environ.pop(identity.AUTHOR_EMAIL_ENV, None)
    failures = []
    for name, fn in CASES:
        with tempfile.TemporaryDirectory() as raw:
            try:
                fn(Path(raw).resolve())
            except AssertionError as e:
                failures.append(name)
                print(f"FAIL   {name}\n        {e}")
                continue
            except Exception as e:  # noqa: BLE001 — the report names every error
                failures.append(name)
                print(f"ERROR  {name}\n        {type(e).__name__}: {e}")
                continue
        print(f"ok     {name}")
    print(f"\nCases: {len(CASES)}, failures: {len(failures)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
