"""Tests of `onboarding.py measure` (tools/onboarding/measure.py): the window, the counts and the minutes of an
onboarding, read from synthetic Claude Code transcripts built in a temporary folder. No repository, no probe, no
network; the real transcripts of the station are never touched."""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent
sys.path.insert(0, str(TOOL))

import measure as M  # noqa: E402
import onboarding as O  # noqa: E402

T0 = datetime(2026, 10, 28, 10, 0, 0, tzinfo=timezone.utc)


def at(minutes: float) -> str:
    return (T0 + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def user_text(m, text, **extra) -> dict:
    return {"type": "user", "timestamp": at(m), "isSidechain": False, "userType": "external",
            "message": {"role": "user", "content": text}, **extra}


def command(m, name="/sa-onboarding", **extra) -> dict:
    return user_text(m, f"<command-message>{name.lstrip('/')}</command-message>\n"
                        f"<command-name>{name}</command-name>\n<command-args></command-args>", **extra)


def assistant(m, *blocks, **extra) -> dict:
    return {"type": "assistant", "timestamp": at(m), "isSidechain": False,
            "message": {"role": "assistant", "content": list(blocks) or [{"type": "text", "text": "ok"}]}, **extra}


def skill_call(m, skill, **extra) -> dict:
    return assistant(m, {"type": "tool_use", "id": f"s{m}", "name": "Skill", "input": {"skill": skill}}, **extra)


def ask(m, tool_id, questions, **extra) -> dict:
    return assistant(m, {"type": "tool_use", "id": tool_id, "name": "AskUserQuestion",
                         "input": {"questions": [{"question": q, "options": []} for q in questions]}}, **extra)


def result(m, tool_id, text="answer", **extra) -> dict:
    return {"type": "user", "timestamp": at(m), "isSidechain": False, "userType": "external",
            "sourceToolAssistantUUID": "u-1",
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_id, "content": text}]},
            **extra}


def write_transcript(folder: Path, name: str, records: list[dict], raw_lines: tuple[str, ...] = ()) -> Path:
    path = folder / f"{name}.jsonl"
    lines = [json.dumps(r) for r in records] + list(raw_lines)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def run_cli(*argv: str, env: dict | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
            mock.patch.dict(os.environ, env or {}):
        try:
            code = O.main(["measure", *argv])
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def transcript(self, name: str, records: list[dict], **kwargs) -> Path:
        return write_transcript(self.dir, name, records, **kwargs)

    def measure_json(self, *argv: str) -> dict:
        code, out, _ = run_cli(*argv, "--json")
        self.assertIn(code, (0, 1))
        return json.loads(out)

    def one(self, records: list[dict], *extra: str) -> dict:
        path = self.transcript("s1", records)
        return self.measure_json("--transcript", str(path), *extra)["transcripts"][0]


class Start(Base):
    def test_slash_command_starts_the_window(self):
        row = self.one([user_text(0, "an earlier message"), command(2), assistant(3), user_text(4, "tak")])
        self.assertEqual(row["window"], {"start": "2026-10-28T10:02:00Z", "end": "2026-10-28T10:04:00Z"})
        self.assertEqual(row["typed_replies"], 1)          # the message before the start and the command itself do not count

    def test_slash_is_optional(self):
        rec = user_text(0, "<command-message>sa-onboarding</command-message>\n<command-name>sa-onboarding</command-name>")
        self.assertIsNotNone(self.one([rec, assistant(1)])["window"])

    def test_plugin_prefix_of_a_command_is_ignored(self):
        self.assertIsNotNone(self.one([command(0, "/ss:sa-onboarding"), assistant(1)])["window"])

    def test_skill_tool_use_with_prefixed_name_starts_the_window(self):
        row = self.one([user_text(0, "start onboarding"), skill_call(1, "plugin:sa-onboarding"), assistant(2)])
        self.assertEqual(row["window"]["start"], "2026-10-28T10:01:00Z")
        self.assertEqual(row["typed_replies"], 0)          # what the person typed to ask for it is before the window

    def test_setup_skill_and_default_alias_start_the_window(self):
        for record in (command(0, "/sa-onboarding-setup"), command(0, "/setup"), skill_call(0, "setup")):
            with self.subTest(record=record["type"]):
                self.assertIsNotNone(self.one([record, assistant(1)])["window"])

    def test_alias_from_the_configuration(self):
        config = self.dir / "config.yaml"
        config.write_text("session:\n  onboarding_skill: my-onb\n  setup_skill: my-setup\n"
                          "  setup_aliases: [old-setup]\n", encoding="utf-8")
        path = self.transcript("s1", [command(0, "/old-setup"), assistant(1)])
        other = self.transcript("s2", [command(0, "/sa-onboarding"), assistant(1)])
        rows = self.measure_json("--transcript", str(path), "--transcript", str(other),
                                 "--config", str(config))["transcripts"]
        self.assertIsNotNone(rows[0]["window"])
        self.assertIsNone(rows[1]["window"])               # the shipped name is not a name of this configuration

    def test_other_commands_and_skills_do_not_start_it(self):
        records = [command(0, "/update-tools"), skill_call(1, "sa-tasks"), assistant(2), user_text(3, "tak")]
        self.assertIsNone(self.one(records)["window"])

    def test_no_start_is_excluded_and_exits_one(self):
        path = self.transcript("s1", [user_text(0, "hello"), assistant(1)])
        code, out, _ = run_cli("--transcript", str(path))
        self.assertEqual(code, 1)
        self.assertIn("s1  no onboarding start", out)
        self.assertIn("no transcript has an onboarding window", out)

    def test_transcript_without_start_stays_out_of_the_totals(self):
        a = self.transcript("a", [command(0), assistant(10)])
        b = self.transcript("b", [user_text(0, "hello"), assistant(100)])
        report = self.measure_json("--transcript", str(a), "--transcript", str(b))
        self.assertEqual(report["total"]["with_window"], 1)
        self.assertEqual(report["total"]["without_window"], 1)
        self.assertEqual(report["total"]["wall_minutes"], 10.0)

    def test_start_record_without_a_timestamp_takes_the_previous_one(self):
        start = command(0)
        del start["timestamp"]
        row = self.one([user_text(1, "earlier"), start, assistant(5)])
        self.assertEqual(row["window"]["start"], "2026-10-28T10:01:00Z")


class Sidechain(Base):
    def test_sidechain_records_are_ignored_entirely(self):
        records = [
            command(0),
            ask(1, "main-q", ["one?"]),
            result(2, "main-q"),
            ask(3, "side-q", ["a?", "b?"], isSidechain=True),
            user_text(4, "typed in a sidechain", isSidechain=True),
            assistant(500, isSidechain=True),
            assistant(5),
        ]
        row = self.one(records)
        self.assertEqual((row["choice_rounds"], row["choice_questions"], row["typed_replies"]), (1, 1, 0))
        self.assertEqual(row["window"]["end"], "2026-10-28T10:05:00Z")

    def test_a_start_in_a_sidechain_is_no_start(self):
        self.assertIsNone(self.one([command(0, isSidechain=True), skill_call(1, "sa-onboarding", isSidechain=True),
                                    assistant(2)])["window"])


class Counts(Base):
    def test_one_round_with_three_questions(self):
        row = self.one([command(0), ask(1, "q1", ["a?", "b?", "c?"]), result(2, "q1")])
        self.assertEqual((row["choice_rounds"], row["choice_questions"], row["typed_replies"], row["questions"]),
                         (1, 3, 0, 3))

    def test_questions_is_choice_questions_plus_typed_replies(self):
        row = self.one([command(0), ask(1, "q1", ["a?", "b?"]), result(2, "q1"), ask(3, "q2", ["c?"]),
                        result(4, "q2"), user_text(5, "free text answer"), assistant(6), user_text(7, "and another")])
        self.assertEqual((row["choice_rounds"], row["choice_questions"], row["typed_replies"], row["questions"]),
                         (2, 3, 2, 5))

    def test_what_is_not_a_typed_reply(self):
        noise = [
            result(1, "bash-1", "command output"),
            user_text(2, "injected by the harness", isMeta=True),
            user_text(3, "<system-reminder>\nthe date changed\n</system-reminder>"),
            user_text(4, "<local-command-stdout>done</local-command-stdout>"),
            user_text(5, "<task-notification>finished</task-notification>"),
            user_text(6, "[Request interrupted by user]"),
            user_text(7, "   "),
            user_text(8, "from a program", turnOrigin="task_notification"),
            user_text(9, "compaction", isCompactSummary=True),
            user_text(10, "from another source", userType="internal"),
            {**user_text(11, ""), "message": {"role": "user", "content": [
                {"type": "text", "text": "text beside a result"}, {"type": "tool_result", "tool_use_id": "x"}]}},
            {**user_text(12, ""), "message": {"role": "user", "content": [{"type": "image"}]}},
        ]
        row = self.one([command(0), *noise, assistant(13)])
        self.assertEqual(row["typed_replies"], 0)

    def test_what_is_a_typed_reply(self):
        listed = {**user_text(2, ""), "message": {"role": "user", "content": [
            {"type": "text", "text": "<system-reminder>x</system-reminder>"}, {"type": "text", "text": "the answer"}]}}
        human = user_text(3, "typed by a person", turnOrigin="human")
        row = self.one([command(0), listed, human, user_text(4, "plain")])
        self.assertEqual(row["typed_replies"], 3)

    def test_questions_asked_before_the_start_are_not_counted(self):
        row = self.one([ask(0, "early", ["a?"]), result(1, "early"), command(2), assistant(3)])
        self.assertEqual((row["choice_rounds"], row["choice_questions"]), (0, 0))

    def test_malformed_lines_are_skipped(self):
        path = self.transcript("s1", [command(0), assistant(4)], raw_lines=("not json", "[1, 2]", ""))
        self.assertEqual(self.measure_json("--transcript", str(path))["transcripts"][0]["window"]["end"],
                         "2026-10-28T10:04:00Z")


class Minutes(Base):
    SCRIPT = [command(0), ask(1, "q1", ["a?", "b?", "c?"]), result(3, "q1"), assistant(4), user_text(6, "reply"),
              assistant(7), user_text(37, "after a long pause"), assistant(38)]

    def test_wall_minutes_run_from_start_to_the_last_timestamp(self):
        self.assertEqual(self.one(self.SCRIPT)["wall_minutes"], 38.0)

    def test_idle_gap_clips_a_long_pause(self):
        row = self.one(self.SCRIPT, "--idle-gap", "10")
        # 1 + 2 + 1 + 2 + 1 + 10 (the 30-minute pause, clipped) + 1
        self.assertEqual((row["wall_minutes"], row["active_minutes"]), (38.0, 18.0))

    def test_person_and_agent_minutes_split(self):
        row = self.one(self.SCRIPT, "--idle-gap", "10")
        # the person's: 2 (the answer) + 2 (the first reply) + 10 (the clipped pause before the second reply)
        self.assertEqual((row["person_minutes"], row["agent_minutes"]), (14.0, 4.0))
        self.assertEqual(row["active_minutes"], row["person_minutes"] + row["agent_minutes"])

    def test_a_wide_gap_clips_nothing(self):
        row = self.one(self.SCRIPT, "--idle-gap", "60")
        self.assertEqual((row["active_minutes"], row["person_minutes"]), (38.0, 34.0))

    def test_a_narrow_gap_clips_everything_to_it(self):
        row = self.one(self.SCRIPT, "--idle-gap", "0.5")
        self.assertEqual(row["active_minutes"], 3.5)       # seven gaps of half a minute

    def test_records_without_a_timestamp_add_no_time_but_are_counted(self):
        bare = ask(0, "q1", ["a?", "b?"])
        del bare["timestamp"]
        row = self.one([command(0), bare, result(2, "q1"), assistant(3)])
        self.assertEqual((row["choice_questions"], row["wall_minutes"], row["active_minutes"]), (2, 3.0, 3.0))

    def test_a_timestamp_that_goes_back_adds_no_time(self):
        row = self.one([command(0), assistant(4), assistant(3), assistant(5)])
        self.assertEqual((row["wall_minutes"], row["active_minutes"]), (5.0, 5.0))

    def test_minutes_are_rounded_to_one_decimal_in_the_output_only(self):
        records = [command(0), assistant(0.25), user_text(0.5, "reply")]       # 15 s + 15 s
        row = self.one(records)
        self.assertEqual(row["wall_minutes"], 0.5)
        records = [command(0), assistant(1 / 3), user_text(2 / 3, "reply")]    # 20 s + 20 s = 0.666... min
        row = self.one(records)
        self.assertEqual(row["wall_minutes"], 0.7)

    def test_default_idle_gap_is_read_from_the_session_register(self):
        config = self.dir / "sessions.yaml"
        config.write_text("idle_gap_minutes: 7\n", encoding="utf-8")
        self.assertEqual(M.default_idle_gap(config), (7.0, "tools/sessions/config.yaml"))
        self.assertEqual(M.default_idle_gap(self.dir / "absent.yaml"), (10.0, "default"))
        config.write_text("other: 1\n", encoding="utf-8")
        self.assertEqual(M.default_idle_gap(config), (10.0, "default"))

    def test_the_gap_used_is_in_the_output(self):
        path = self.transcript("s1", self.SCRIPT)
        report = self.measure_json("--transcript", str(path), "--idle-gap", "4")
        self.assertEqual((report["idle_gap_minutes"], report["idle_gap_source"]), (4.0, "--idle-gap"))
        _, out, _ = run_cli("--transcript", str(path), "--idle-gap", "4")
        self.assertIn("idle gap used: 4 min (--idle-gap)", out)
        self.assertIn("questions = choice questions + typed replies", out)
        report = self.measure_json("--transcript", str(path))                  # the register's value, 5 at the time of writing
        self.assertEqual(report["idle_gap_minutes"], M.default_idle_gap()[0])


class Totals(Base):
    def test_two_transcripts_add_up(self):
        a = self.transcript("a", [command(0), ask(1, "q", ["x?", "y?"]), result(3, "q"), user_text(4, "t"),
                                  assistant(5)])
        b = self.transcript("b", [command(60), ask(61, "q", ["x?"]), result(62, "q"), assistant(70)])
        report = self.measure_json("--transcript", str(a), "--transcript", str(b), "--idle-gap", "10")
        rows, total = report["transcripts"], report["total"]
        self.assertEqual([r["session"] for r in rows], ["a", "b"])             # the order given
        for key in ("choice_rounds", "choice_questions", "typed_replies", "questions", "wall_minutes",
                    "active_minutes", "person_minutes", "agent_minutes"):
            self.assertAlmostEqual(total[key], rows[0][key] + rows[1][key], places=6, msg=key)
        self.assertEqual((total["choice_rounds"], total["choice_questions"], total["typed_replies"],
                          total["questions"]), (2, 3, 1, 4))
        self.assertEqual(total["wall_minutes"], 15.0)                          # 5 + 10, not the span between them
        self.assertEqual(total["window"], {"start": "2026-10-28T10:00:00Z", "end": "2026-10-28T11:10:00Z"})
        self.assertEqual((total["transcripts"], total["with_window"], total["without_window"]), (2, 2, 0))

    def test_text_output_has_a_line_per_transcript_and_a_total(self):
        a = self.transcript("aaa", [command(0), assistant(5)])
        b = self.transcript("bbb", [assistant(0)])
        code, out, _ = run_cli("--transcript", str(a), "--transcript", str(b))
        lines = out.splitlines()
        self.assertEqual(code, 0)
        self.assertTrue(lines[0].startswith("aaa  2026-10-28T10:00:00Z .. 2026-10-28T10:05:00Z"))
        self.assertEqual(lines[1], "bbb  no onboarding start")
        self.assertTrue(lines[2].startswith("total (1 of 2 transcripts with a window)"))
        self.assertTrue(lines[3].startswith("idle gap used:"))

    def test_json_shape(self):
        a = self.transcript("a", [command(0), assistant(5)])
        b = self.transcript("b", [assistant(0)])
        report = self.measure_json("--transcript", str(a), "--transcript", str(b))
        self.assertEqual(set(report), {"idle_gap_minutes", "idle_gap_source", "transcripts", "total"})
        numbers = {"choice_rounds", "choice_questions", "typed_replies", "questions", "wall_minutes",
                   "active_minutes", "person_minutes", "agent_minutes"}
        self.assertEqual(set(report["transcripts"][0]), {"session", "window", *numbers})
        self.assertEqual(set(report["transcripts"][0]["window"]), {"start", "end"})
        self.assertIsNone(report["transcripts"][1]["window"])
        self.assertTrue(all(report["transcripts"][1][k] is None for k in numbers))
        self.assertEqual(set(report["total"]),
                         {"transcripts", "with_window", "without_window", "window", *numbers})


class Repo(Base):
    def setUp(self):
        super().setUp()
        self.config_dir = self.dir / "claude-config"
        self.checkout = self.dir / "work" / "my repo"                           # a name that needs munging
        self.projects = self.config_dir / "projects" / re.sub(r"[^A-Za-z0-9-]", "-", os.path.abspath(self.checkout))
        self.projects.mkdir(parents=True)
        self.env = {"CLAUDE_CONFIG_DIR": str(self.config_dir)}

    def test_every_transcript_of_the_repository_in_time_order(self):
        write_transcript(self.projects, "zzz-early", [command(0), assistant(5)])
        write_transcript(self.projects, "aaa-late", [command(100), assistant(104)])
        write_transcript(self.projects, "mmm-none", [assistant(0)])
        sub = self.projects / "zzz-early" / "subagents"
        sub.mkdir(parents=True)
        write_transcript(sub, "agent-1", [command(0), assistant(999)])          # a subagent's file is not a session
        code, out, _ = run_cli("--repo", str(self.checkout), "--json", env=self.env)
        report = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual([r["session"] for r in report["transcripts"]], ["zzz-early", "aaa-late", "mmm-none"])
        self.assertEqual(report["total"]["wall_minutes"], 9.0)

    def test_missing_directory_exits_two_with_one_line(self):
        code, out, err = run_cli("--repo", str(self.dir / "nowhere"), env=self.env)
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertIn("no Claude Code projects directory", err)

    def test_empty_directory_exits_two(self):
        code, _, err = run_cli("--repo", str(self.checkout), env=self.env)
        self.assertEqual(code, 2)
        self.assertIn("no transcripts", err)

    def test_repository_without_a_window_exits_one(self):
        write_transcript(self.projects, "s1", [user_text(0, "hello"), assistant(1)])
        code, out, _ = run_cli("--repo", str(self.checkout), env=self.env)
        self.assertEqual(code, 1)
        self.assertIn("no onboarding start", out)

    def test_fallback_rules_when_the_session_register_is_not_beside_the_tool(self):
        write_transcript(self.projects, "s1", [command(0), assistant(2)])
        with mock.patch.object(M, "HERE", self.dir / "elsewhere" / "onboarding"):
            code, out, _ = run_cli("--repo", str(self.checkout), "--json", env=self.env)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["transcripts"][0]["session"], "s1")


class Refusals(Base):
    def test_repo_and_transcript_exclude_each_other(self):
        path = self.transcript("s1", [command(0)])
        code, _, err = run_cli("--repo", str(self.dir), "--transcript", str(path))
        self.assertEqual(code, 2)
        self.assertIn("not allowed with", err)

    def test_one_of_them_is_required(self):
        code, _, err = run_cli()
        self.assertEqual(code, 2)
        self.assertIn("required", err)

    def test_unreadable_transcript_exits_two(self):
        good = self.transcript("good", [command(0), assistant(1)])
        code, out, err = run_cli("--transcript", str(good), "--transcript", str(self.dir / "absent.jsonl"))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("absent.jsonl", err)
        code, _, _ = run_cli("--transcript", str(self.dir))                    # a directory
        self.assertEqual(code, 2)

    def test_idle_gap_must_be_positive(self):
        path = self.transcript("s1", [command(0)])
        for value in ("0", "-3"):
            code, _, err = run_cli("--transcript", str(path), "--idle-gap", value)
            self.assertEqual(code, 2, value)
            self.assertIn("--idle-gap", err)
        code, _, _ = run_cli("--transcript", str(path), "--idle-gap", "ten")
        self.assertEqual(code, 2)

    def test_json_error_object(self):
        code, out, _ = run_cli("--transcript", str(self.dir / "absent.jsonl"), "--json")
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["command"], "measure")


class NoContent(Base):
    def test_the_output_carries_no_conversation_content(self):
        typed, asked, tooled = "CANARY-TYPED-7f3a91", "CANARY-ASKED-c20b64", "CANARY-RESULT-5d18e0"
        path = self.transcript("s1", [
            command(0, "/sa-onboarding", ),
            ask(1, "q1", [f"{asked} one?", f"{asked} two?"]),
            result(2, "q1", f"{tooled} chose A"),
            assistant(3, {"type": "text", "text": "CANARY-ASSISTANT-11aa22"}),
            user_text(4, f"{typed} my free answer"),
        ])
        for argv in (("--transcript", str(path)), ("--transcript", str(path), "--json")):
            code, out, err = run_cli(*argv)
            self.assertEqual(code, 0)
            self.assertIn("s1", out)
            for canary in (typed, asked, tooled, "CANARY-ASSISTANT"):
                self.assertNotIn(canary, out + err)


class FromAnyDirectory(Base):
    def test_runs_as_a_script_from_a_folder_that_is_no_repository(self):
        path = self.transcript("s1", [command(0), ask(1, "q", ["a?"]), result(2, "q"), assistant(3)])
        done = subprocess.run([sys.executable, str(TOOL / "onboarding.py"), "measure", "--transcript", str(path),
                               "--json"], cwd=self.dir, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["total"]["choice_questions"], 1)

    def test_skill_names_come_from_the_shipped_configuration(self):
        self.assertEqual(M.skill_names(TOOL / "config.yaml"),
                         frozenset({"sa-onboarding", "sa-onboarding-setup", "setup"}))
        self.assertEqual(M.skill_names(None), frozenset(M.FALLBACK_SKILLS))
        self.assertEqual(M.skill_names(self.dir / "absent.yaml"), frozenset(M.FALLBACK_SKILLS))
        bad = self.dir / "bad.yaml"
        bad.write_text("session: [unclosed\n", encoding="utf-8")
        self.assertEqual(M.skill_names(bad), frozenset(M.FALLBACK_SKILLS))


if __name__ == "__main__":
    unittest.main()
