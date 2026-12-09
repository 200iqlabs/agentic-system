"""Tests for the interpreter entry point — run with `tools/py -m unittest tools/test_py.py`.

The choice between `python3`, `python` and `py -3` is tested on stand-ins: a directory
of fake interpreters is the whole PATH, and each fake either passes the version probe
or fails it the way the Windows Store stub and an old system `python3` do. What
reaches the chosen interpreter — arguments, stdin, the exit code — is tested on the
real one, because that is what a hook depends on.

The bundled packages — PyYAML and Python-Markdown today, whatever `_vendor/` holds
tomorrow — are tested the same two ways. Stand-ins check what the entry point does with
the probe's answer, and that the answer costs no second interpreter start. The real
interpreter checks the fallback end to end: behind a one-line `python3` wrapper that
adds `-S`, it starts without `site`, so it sees no site-packages and no installed
package at all — the state of a fresh Homebrew Python that PEP 668 keeps `pip` out of —
and must still import `yaml` and `markdown`, from `_vendor/`. A package "installed"
while another is missing is a copy of the bundled one in a directory of the caller's
PYTHONPATH: under `-S` that is the only place the interpreter could find it on its own.
"""

import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ENTRY = Path(__file__).resolve().parent / "py"
VENDOR = ENTRY.parent / "_vendor"
SH = shutil.which("sh")

# Fails the probe with `probe_rc`, otherwise says who ran and with what.
FAKE = """#!/bin/sh
for a in "$@"; do case "$a" in *version_info*) exit {probe_rc};; esac; done
echo "{name} $*"
"""


@unittest.skipIf(SH is None, "no sh on PATH")
class Choice(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bin = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def fake(self, name, probe_rc=0):
        path = self.bin / name
        path.write_text(FAKE.format(name=name, probe_rc=probe_rc), newline="\n")
        path.chmod(0o755)

    def run_entry(self, *args):
        env = dict(os.environ, PATH=str(self.bin))
        return subprocess.run([SH, str(ENTRY), *args], env=env,
                              capture_output=True, text=True, encoding="utf-8")

    def test_python3_first(self):
        self.fake("python3")
        self.fake("python")
        self.fake("py")
        out = self.run_entry("script.py", "a")
        self.assertEqual(out.stdout.strip(), "python3 script.py a")

    def test_python3_failing_probe_falls_through_to_python(self):
        # The Store stub exits 9009 (seen as 1 by sh on Windows); an old python3 exits 1.
        self.fake("python3", probe_rc=1)
        self.fake("python")
        out = self.run_entry("script.py")
        self.assertEqual(out.stdout.strip(), "python script.py")

    def test_py_launcher_gets_minus_3(self):
        self.fake("py")
        out = self.run_entry("script.py", "--flag")
        self.assertEqual(out.stdout.strip(), "py -3 script.py --flag")

    def test_py_launcher_after_both_names_fail(self):
        self.fake("python3", probe_rc=1)
        self.fake("python", probe_rc=1)
        self.fake("py")
        out = self.run_entry("script.py")
        self.assertEqual(out.stdout.strip(), "py -3 script.py")

    def test_nothing_usable_exits_127_and_says_so(self):
        self.fake("python3", probe_rc=1)
        out = self.run_entry("script.py")
        self.assertEqual(out.returncode, 127)
        self.assertEqual(out.stdout, "")
        self.assertIn("no Python 3.10 or newer", out.stderr)


@unittest.skipIf(SH is None, "no sh on PATH")
class PassThrough(unittest.TestCase):
    def run_entry(self, *args, stdin=None):
        return subprocess.run([SH, str(ENTRY), *args], input=stdin,
                              capture_output=True, text=True, encoding="utf-8")

    def test_arguments_arrive_unchanged(self):
        # Quoted by a shell script, as in a hook: handing them to sh from Python would
        # test Windows command-line quoting between Python and MSYS instead.
        args = ["a b", 'c"d', "", "$HOME"]
        code = "import json, sys; print(json.dumps(sys.argv[1:]))"
        with tempfile.TemporaryDirectory() as tmp:
            runner = Path(tmp) / "run.sh"
            words = [ENTRY.as_posix(), "-c", code, *args]
            runner.write_text("exec sh " + " ".join(map(shlex.quote, words)) + "\n", newline="\n")
            out = subprocess.run([SH, str(runner)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(json.loads(out.stdout), args)

    def test_stdin_reaches_the_script_not_the_probe(self):
        out = self.run_entry("-c", "import sys; print(sys.stdin.read())", stdin="payload")
        self.assertEqual(out.stdout.strip(), "payload")

    def test_utf8_mode_on_so_a_pipe_takes_any_character(self):
        env = {k: v for k, v in os.environ.items() if k != "PYTHONUTF8"}
        out = subprocess.run([SH, str(ENTRY), "-c", "print('\\u2705 zażółć')"],
                             env=env, capture_output=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.decode("utf-8").strip(), "✅ zażółć")

    def test_utf8_mode_set_by_caller_wins(self):
        env = dict(os.environ, PYTHONUTF8="0")
        out = subprocess.run([SH, str(ENTRY), "-c", "import sys; print(sys.flags.utf8_mode)"],
                             env=env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(out.stdout.strip(), "0")

    def test_exit_code_is_the_script_exit_code(self):
        out = self.run_entry("-c", "import sys; sys.exit(3)")
        self.assertEqual(out.returncode, 3)


# Logs every start; the probe prints `{answer}` — what a real probe prints is the new
# PYTHONPATH when PyYAML is missing and nothing when it is installed.
FAKE_YAML = """#!/bin/sh
echo start >> '{log}'
for a in "$@"; do case "$a" in *version_info*) printf %s '{answer}'; exit 0;; esac; done
echo "PYTHONPATH=${{PYTHONPATH-<unset>}}"
"""


@unittest.skipIf(SH is None, "no sh on PATH")
class YamlProbe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bin = Path(self.tmp.name)
        self.log = self.bin / "starts.log"

    def tearDown(self):
        self.tmp.cleanup()

    def run_fake(self, answer, pythonpath=None):
        path = self.bin / "python3"
        path.write_text(FAKE_YAML.format(log=self.log.as_posix(), answer=answer), newline="\n")
        path.chmod(0o755)
        env = env_without_pythonpath(PATH=str(self.bin))
        if pythonpath is not None:
            env["PYTHONPATH"] = pythonpath
        return subprocess.run([SH, str(ENTRY), "script.py"], env=env,
                              capture_output=True, text=True, encoding="utf-8")

    def starts(self):
        return len(self.log.read_text().splitlines())

    def test_yaml_found_leaves_pythonpath_alone(self):
        for caller, seen in ((None, "<unset>"), ("caller-dir", "caller-dir")):
            with self.subTest(caller=caller):
                self.log.unlink(missing_ok=True)
                out = self.run_fake("", pythonpath=caller)
                self.assertEqual(out.stdout.strip(), f"PYTHONPATH={seen}")
                self.assertEqual(self.starts(), 2, "one probe, one run")

    def test_yaml_missing_exports_what_the_probe_computed(self):
        out = self.run_fake("vendor-dir", pythonpath="caller-dir")
        self.assertEqual(out.stdout.strip(), "PYTHONPATH=vendor-dir")
        self.assertEqual(self.starts(), 2, "one probe, one run")


def env_without_pythonpath(**extra):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH" and not k.startswith("TOOLS_PY_")}
    env.update(extra)
    return env


@unittest.skipIf(SH is None, "no sh on PATH")
class HandedDown(unittest.TestCase):
    """`--resolve` answers once; the four variables let a caller skip the probe after that.

    The entry point is started from a shell script, the way a hook starts it, so the name
    it is called by — which the answer is tied to — is exactly the one the script used,
    with no conversion of a Windows path between Python and MSYS on the way.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bin = Path(self.tmp.name)
        self.log = self.bin / "starts.log"
        self.entry = ENTRY.as_posix()

    def tearDown(self):
        self.tmp.cleanup()

    def fake(self, name, answer=""):
        path = self.bin / name
        path.write_text(FAKE_YAML.format(log=self.log.as_posix(), answer=answer)
                        .replace("PYTHONPATH=", name + " $* PYTHONPATH="), newline="\n")
        path.chmod(0o755)

    def run_entry(self, *args, handed=None, pythonpath=None, entry=None):
        lines = []
        for key, value in (handed or {}).items():
            lines.append(f"{key}={shlex.quote(value)}; export {key}")
        if pythonpath is not None:
            lines.append(f"PYTHONPATH={shlex.quote(pythonpath)}; export PYTHONPATH")
        # PATH holds only the fakes, so the shell is named by its full path.
        lines.append("exec " + " ".join(map(shlex.quote, [Path(SH).as_posix(), entry or self.entry, *args])))
        runner = self.bin / "run.sh"
        runner.write_text("\n".join(lines) + "\n", newline="\n")
        env = env_without_pythonpath(PATH=str(self.bin))
        return subprocess.run([SH, str(runner)], env=env, capture_output=True, text=True, encoding="utf-8")

    def starts(self):
        return len(self.log.read_text().splitlines()) if self.log.exists() else 0

    def answer(self, cmd="python3", path="", base=""):
        return {"TOOLS_PY_CMD": cmd, "TOOLS_PY_PATH": path, "TOOLS_PY_FOR": self.entry,
                "TOOLS_PY_BASE": base}

    def test_resolve_prints_the_choice_and_starts_nothing(self):
        self.fake("python3", answer="vendor-dir")
        out = self.run_entry("--resolve")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.split("\n")[:2], ["python3", "vendor-dir"])
        self.assertEqual(self.starts(), 1, "the probe only")

    def test_resolve_names_the_launcher_with_its_flag(self):
        self.fake("py")
        out = self.run_entry("--resolve")
        self.assertEqual(out.stdout.split("\n")[:2], ["py -3", ""])

    def test_resolve_with_nothing_usable_exits_127(self):
        out = self.run_entry("--resolve")
        self.assertEqual(out.returncode, 127)
        self.assertEqual(out.stdout, "")

    def test_the_handed_down_answer_skips_the_probe(self):
        self.fake("python3", answer="probe-would-say-this")
        out = self.run_entry("script.py", "a", handed=self.answer(path="vendor-dir"))
        self.assertEqual(out.stdout.strip(), "python3 script.py a PYTHONPATH=vendor-dir")
        self.assertEqual(self.starts(), 1, "the run only, no probe")

    def test_an_empty_path_in_the_answer_leaves_pythonpath_alone(self):
        self.fake("python3")
        out = self.run_entry("script.py", handed=self.answer(base="caller-dir"),
                             pythonpath="caller-dir")
        self.assertEqual(out.stdout.strip(), "python3 script.py PYTHONPATH=caller-dir")
        self.assertEqual(self.starts(), 1)

    def test_the_launcher_handed_down_gets_its_flag(self):
        self.fake("py")
        out = self.run_entry("script.py", handed=self.answer(cmd="py -3"))
        self.assertEqual(out.stdout.strip(), "py -3 script.py PYTHONPATH=<unset>")
        self.assertEqual(self.starts(), 1)

    def test_an_answer_for_another_file_is_not_taken(self):
        self.fake("python3")
        handed = dict(self.answer(path="vendor-dir"), TOOLS_PY_FOR=self.entry + "-elsewhere")
        out = self.run_entry("script.py", handed=handed)
        self.assertEqual(out.stdout.strip(), "python3 script.py PYTHONPATH=<unset>")
        self.assertEqual(self.starts(), 2, "probed again")

    def test_an_answer_for_another_pythonpath_is_not_taken(self):
        self.fake("python3")
        out = self.run_entry("script.py", handed=self.answer(path="vendor-dir"),
                             pythonpath="changed-since")
        self.assertEqual(out.stdout.strip(), "python3 script.py PYTHONPATH=changed-since")
        self.assertEqual(self.starts(), 2, "probed again")

    def test_an_answer_naming_another_program_is_ignored(self):
        self.fake("python3")
        out = self.run_entry("script.py", handed=self.answer(cmd="rm -rf"))
        self.assertEqual(out.stdout.strip(), "python3 script.py PYTHONPATH=<unset>")
        self.assertEqual(self.starts(), 2, "probed as if nothing was handed down")

    def test_resolve_never_takes_the_handed_down_answer(self):
        # Asked to resolve, it asks the interpreters itself: an answer is never passed on unchecked.
        self.fake("python")
        out = self.run_entry("--resolve", handed=self.answer(cmd="python3"))
        self.assertEqual(out.stdout.split("\n")[:2], ["python", ""])


@unittest.skipIf(SH is None, "no sh on PATH")
class Remembered(unittest.TestCase):
    """TOOLS_PY_REMEMBER: the answer kept in `.py-answer` beside the entry point.

    The entry point runs from a copy in a temporary folder, so the file it writes lands there
    and never beside the real one; the copy gets a `_vendor/` of its own for the same reason.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.log = self.dir / "starts.log"
        self.entry = self.dir / "tools" / "py"
        self.entry.parent.mkdir()
        shutil.copyfile(ENTRY, self.entry)
        (self.entry.parent / "_vendor").mkdir()
        self.memo = self.entry.parent / ".py-answer"
        self.past(self.entry)
        self.past(self.entry.parent / "_vendor")

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def past(path):
        then = os.stat(path).st_mtime - 100
        os.utime(path, (then, then))

    @staticmethod
    def future(path):
        later = os.stat(path).st_mtime + 1000
        os.utime(path, (later, later))

    def fake(self, name, answer=""):
        path = self.bin / name
        path.write_text(FAKE_YAML.format(log=self.log.as_posix(), answer=answer)
                        .replace("PYTHONPATH=", name + " $* PYTHONPATH="), newline="\n")
        path.chmod(0o755)
        self.past(path)
        return path

    def run_entry(self, *args, remember=True, pythonpath=None, path=None):
        lines = []
        if remember:
            lines.append("TOOLS_PY_REMEMBER=1; export TOOLS_PY_REMEMBER")
        if pythonpath is not None:
            lines.append(f"PYTHONPATH={shlex.quote(pythonpath)}; export PYTHONPATH")
        # PATH goes in through the environment, where MSYS turns a Windows path into its own.
        lines.append("exec " + " ".join(map(shlex.quote, [Path(SH).as_posix(), self.entry.as_posix(), *args])))
        runner = self.dir / "run.sh"
        runner.write_text("\n".join(lines) + "\n", newline="\n")
        out = subprocess.run([SH, str(runner)], env=env_without_pythonpath(PATH=str(path or self.bin)),
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(out.stderr, "")
        return out

    def starts(self):
        n = len(self.log.read_text().splitlines()) if self.log.exists() else 0
        self.log.unlink(missing_ok=True)
        return n

    def remember_once(self, name="python3", answer=""):
        self.fake(name, answer=answer)
        self.run_entry("script.py")
        self.assertTrue(self.memo.is_file(), "the first call writes the answer")
        self.assertEqual(self.starts(), 2, "the first call asks: one probe, one run")

    def test_the_second_call_starts_the_interpreter_once(self):
        self.remember_once(answer="vendor-dir")
        out = self.run_entry("script.py", "a")
        self.assertEqual(out.stdout.strip(), "python3 script.py a PYTHONPATH=vendor-dir")
        self.assertEqual(self.starts(), 1, "the run only, no probe")

    def test_without_the_variable_nothing_is_written_or_read(self):
        self.fake("python3")
        self.run_entry("script.py", remember=False)
        self.assertFalse(self.memo.exists())
        self.assertEqual(self.starts(), 2)
        self.remember_once()
        self.run_entry("script.py", remember=False)
        self.assertEqual(self.starts(), 2, "an answer on the disk is not read without the variable")

    def test_another_path_asks_again_and_rewrites(self):
        self.remember_once()
        other = self.dir / "other"
        other.mkdir()
        shutil.copyfile(self.bin / "python3", other / "python3")
        (other / "python3").chmod(0o755)
        self.past(other / "python3")
        out = self.run_entry("script.py", path=other)
        self.assertEqual(out.stdout.strip(), "python3 script.py PYTHONPATH=<unset>")
        self.assertEqual(self.starts(), 2, "probed again")
        self.assertIn("/other/python3", self.memo.read_text())
        self.run_entry("script.py", path=other)
        self.assertEqual(self.starts(), 1, "the rewritten answer holds for the new PATH")

    def test_another_pythonpath_asks_again(self):
        self.remember_once(answer="vendor-dir")
        out = self.run_entry("script.py", pythonpath="changed-since")
        self.assertEqual(self.starts(), 2, "probed again")
        self.assertEqual(out.stdout.strip(), "python3 script.py PYTHONPATH=vendor-dir")

    def test_a_newer_interpreter_asks_again(self):
        self.remember_once()
        self.future(self.bin / "python3")
        self.run_entry("script.py")
        self.assertEqual(self.starts(), 2)

    def test_a_newer_entry_point_or_bundle_asks_again(self):
        for changed in (self.entry, self.entry.parent / "_vendor"):
            with self.subTest(changed=changed.name):
                before = os.stat(changed).st_mtime
                self.memo.unlink(missing_ok=True)
                self.remember_once()
                self.future(changed)
                self.run_entry("script.py")
                self.assertEqual(self.starts(), 2)
                os.utime(changed, (before, before))

    def test_an_interpreter_gone_is_not_started(self):
        self.remember_once()
        (self.bin / "python3").unlink()
        self.fake("python")
        out = self.run_entry("script.py")
        self.assertEqual(out.stdout.strip(), "python script.py PYTHONPATH=<unset>")
        self.assertEqual(self.starts(), 2, "probed again, the one left")

    def test_the_launcher_remembered_gets_its_flag(self):
        self.remember_once(name="py")
        out = self.run_entry("script.py")
        self.assertEqual(out.stdout.strip(), "py -3 script.py PYTHONPATH=<unset>")
        self.assertEqual(self.starts(), 1)

    def test_a_broken_or_foreign_answer_is_not_taken(self):
        self.remember_once()
        good = self.memo.read_text().splitlines()
        for broken in (good[:-1], good[:4] + ["rm -rf"] + good[5:], ["tools/py answer 0"] + good[1:]):
            with self.subTest(broken=broken[0] if broken[0] != good[0] else broken[4]):
                self.memo.write_text("\n".join(broken) + "\n", newline="\n")
                out = self.run_entry("script.py")
                self.assertEqual(out.stdout.strip(), "python3 script.py PYTHONPATH=<unset>")
                self.assertEqual(self.starts(), 2, "probed as if nothing was remembered")

    def test_resolve_never_takes_the_remembered_answer(self):
        self.remember_once(name="python3")
        (self.bin / "python3").write_text("#!/bin/sh\nexit 1\n", newline="\n")
        self.past(self.bin / "python3")
        self.fake("python")
        out = self.run_entry("--resolve")
        self.assertEqual(out.stdout.split("\n")[:2], ["python", ""])


# What `_vendor/` bundles, read the way the entry point reads it: package directories.
BUNDLED = sorted(p.name for p in VENDOR.iterdir() if (p / "__init__.py").is_file())


def installed_all():
    """Whether the interpreter running these tests has every bundled package of its own.

    One missing package is enough for the entry point to put `_vendor/` in front, so
    only then is an installed copy the one that gets imported.
    """
    return subprocess.run([sys.executable, "-c", "import " + ", ".join(BUNDLED)],
                          env=env_without_pythonpath(), capture_output=True).returncode == 0


# What the child reports: where `yaml` came from, whether it is the C-accelerated build,
# that it parses, and the PYTHONPATH it was started with.
REPORT = ("import json, os, yaml; print(json.dumps([yaml.__file__, yaml.__with_libyaml__, "
          "yaml.safe_load('a: [1, 2]'), os.environ.get('PYTHONPATH')]))")


class RealInterpreter:
    """Starts the real interpreter through the entry point, as the only `python3` on PATH."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bin = Path(self.tmp.name) / "bin"
        self.bin.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def run_real(self, *flags, pythonpath=None, code=REPORT, args=None):
        """Run `code` (or the entry point's `args`) on the real interpreter with `flags`."""
        wrapper = self.bin / "python3"
        words = [Path(sys.executable).as_posix(), *flags]
        wrapper.write_text("#!/bin/sh\nexec " + " ".join(map(shlex.quote, words)) + ' "$@"\n',
                           newline="\n")
        wrapper.chmod(0o755)
        env = env_without_pythonpath(PATH=str(self.bin))
        if pythonpath is not None:
            env["PYTHONPATH"] = pythonpath
        out = subprocess.run([SH, str(ENTRY), *(args or ["-c", code])], env=env,
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def assertBundled(self, module_file, package="yaml"):
        self.assertTrue(Path(module_file).resolve().is_relative_to((VENDOR / package).resolve()),
                        module_file)

    def installed_copy(self, package):
        """A directory holding a copy of the bundled `package`, to put on PYTHONPATH."""
        site = Path(self.tmp.name) / f"site-{package}"
        shutil.copytree(VENDOR / package, site / package,
                        ignore=shutil.ignore_patterns("__pycache__"))
        return site


@unittest.skipIf(SH is None, "no sh on PATH")
class BundledYaml(RealInterpreter, unittest.TestCase):

    @unittest.skipUnless(installed_all(), "this interpreter lacks a bundled package")
    def test_installed_yaml_is_used_and_pythonpath_untouched(self):
        yaml_file, _, parsed, pythonpath = self.run_real()
        self.assertFalse(Path(yaml_file).resolve().is_relative_to(VENDOR.resolve()), yaml_file)
        self.assertEqual(parsed, {"a": [1, 2]})
        self.assertIsNone(pythonpath)

    def test_missing_yaml_falls_back_to_the_bundled_pure_python_copy(self):
        yaml_file, with_libyaml, parsed, pythonpath = self.run_real("-S")
        self.assertBundled(yaml_file)
        self.assertIs(with_libyaml, False)
        self.assertEqual(parsed, {"a": [1, 2]})
        self.assertEqual(Path(pythonpath).resolve(), VENDOR.resolve())

    def test_missing_yaml_keeps_the_callers_pythonpath_behind_the_bundled_one(self):
        first, second = Path(self.tmp.name) / "first", Path(self.tmp.name) / "second"
        first.mkdir()
        second.mkdir()
        (second / "caller_marker.py").write_text("VALUE = 7\n")
        caller = os.pathsep.join([str(first), str(second)])
        # The marker module lives only in the caller's second directory: importing it
        # proves the caller's entries still reach sys.path, not just the variable.
        code = REPORT.replace("import json, os, yaml;", "import json, os, yaml, caller_marker;")
        yaml_file, _, _, pythonpath = self.run_real("-S", pythonpath=caller, code=code)
        self.assertBundled(yaml_file)
        head, *rest = pythonpath.split(os.pathsep)
        self.assertEqual(Path(head).resolve(), VENDOR.resolve())
        self.assertEqual(rest, [str(first), str(second)])


# Where `markdown` and `yaml` came from, that both work, and the PYTHONPATH it ran with.
MD_REPORT = ("import json, os, markdown, yaml; print(json.dumps([markdown.__file__, "
             "markdown.markdown('**x**'), yaml.__file__, yaml.safe_load('a: [1, 2]'), "
             "os.environ.get('PYTHONPATH')]))")

# A task body using what task files use: a table, a fenced block, a list.
TASK_BODY = "| a | b |\n|---|---|\n| 1 | 2 |\n\n```text\nfenced\n```\n\n- one\n- two\n"

# Renders TASK_BODY through the task view's own function. Written to a file rather than
# passed with -c, so the newlines in the body never cross a Windows command line.
RENDER = f"""import json, sys
sys.path.insert(0, {str(ENTRY.parent / "tasks")!r})
import markdown, serve
print(json.dumps([markdown.__file__, serve.MARKDOWN_ERROR, serve.render_body({TASK_BODY!r})]))
"""


@unittest.skipIf(SH is None, "no sh on PATH")
class BundledMarkdown(RealInterpreter, unittest.TestCase):
    @unittest.skipUnless(installed_all(), "this interpreter lacks a bundled package")
    def test_installed_markdown_is_used_and_pythonpath_untouched(self):
        md_file, html_out, _, _, pythonpath = self.run_real(code=MD_REPORT)
        self.assertFalse(Path(md_file).resolve().is_relative_to(VENDOR.resolve()), md_file)
        self.assertEqual(html_out, "<p><strong>x</strong></p>")
        self.assertIsNone(pythonpath)

    def test_missing_markdown_falls_back_to_the_bundled_copy(self):
        md_file, html_out, _, _, pythonpath = self.run_real("-S", code=MD_REPORT)
        self.assertBundled(md_file, "markdown")
        self.assertEqual(html_out, "<p><strong>x</strong></p>")
        self.assertEqual(Path(pythonpath).resolve(), VENDOR.resolve())

    def test_yaml_installed_markdown_missing_puts_the_bundle_in_front(self):
        # One missing package is enough for the whole directory to go first, so the
        # bundled PyYAML then shadows the installed one: acceptable, both import.
        site = self.installed_copy("yaml")
        md_file, html_out, yaml_file, parsed, pythonpath = self.run_real(
            "-S", pythonpath=str(site), code=MD_REPORT)
        self.assertBundled(md_file, "markdown")
        self.assertEqual(html_out, "<p><strong>x</strong></p>")
        self.assertEqual(parsed, {"a": [1, 2]})
        head, *rest = pythonpath.split(os.pathsep)
        self.assertEqual(Path(head).resolve(), VENDOR.resolve())
        self.assertEqual(rest, [str(site)], "the caller's PYTHONPATH stays, behind")

    def test_markdown_installed_yaml_missing_puts_the_bundle_in_front(self):
        site = self.installed_copy("markdown")
        _, _, yaml_file, parsed, pythonpath = self.run_real(
            "-S", pythonpath=str(site), code=MD_REPORT)
        self.assertBundled(yaml_file)
        self.assertEqual(parsed, {"a": [1, 2]})
        head, *rest = pythonpath.split(os.pathsep)
        self.assertEqual(Path(head).resolve(), VENDOR.resolve())
        self.assertEqual(rest, [str(site)])

    def test_task_view_renders_a_body_with_the_bundled_copy(self):
        # No site-packages means no dist-info, so no entry points: the extensions the
        # view asks for have to load by module path, not by their registered short name.
        script = Path(self.tmp.name) / "render.py"
        script.write_text(RENDER, encoding="utf-8")
        md_file, error, body = self.run_real("-S", args=[str(script)])
        self.assertBundled(md_file, "markdown")
        self.assertIsNone(error)
        self.assertIn("<table>", body)
        self.assertIn("<td>2</td>", body)
        self.assertIn('<pre><code class="language-text">fenced', body)
        self.assertIn("<li>one</li>", body)
        self.assertNotIn("shown as source", body)


# Prints the PYTHONPATH the script was started with.
SHOW_PYTHONPATH = "import json, os; print(json.dumps(os.environ.get('PYTHONPATH')))"


@unittest.skipIf(SH is None, "no sh on PATH")
class VendorIsTheList(unittest.TestCase):
    """The probe checks the packages `_vendor/` holds, not a list of names of its own.

    A copy of the entry point next to a `_vendor/` of the test's making, on the real
    interpreter with its site-packages: whatever it has installed, it has never heard
    of the package invented here.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tools = Path(self.tmp.name) / "tools"
        self.vendor = tools / "_vendor"
        self.vendor.mkdir(parents=True)
        self.entry = tools / "py"
        shutil.copyfile(ENTRY, self.entry)

    def tearDown(self):
        self.tmp.cleanup()

    def pythonpath(self):
        out = subprocess.run([SH, str(self.entry), "-c", SHOW_PYTHONPATH],
                             env=env_without_pythonpath(), capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_a_bundled_package_nobody_installed_puts_the_bundle_in_front(self):
        package = self.vendor / "zz_bundled_only_here"
        package.mkdir()
        (package / "__init__.py").write_text("")
        self.assertEqual(Path(self.pythonpath()).resolve(), self.vendor.resolve())

    def test_a_directory_without_init_is_not_a_bundled_package(self):
        (self.vendor / "notes").mkdir()
        (self.vendor / "README.md").write_text("not a package\n")
        self.assertIsNone(self.pythonpath())


BUNDLED_MODULE = ENTRY.parent / "bundled.py"

# Loads tools/bundled.py by its path, calls use(), and says what changed and where `yaml` came from.
USE_BUNDLED = f"""import importlib.util, json, os, sys
spec = importlib.util.spec_from_file_location("bundled_under_test", {str(BUNDLED_MODULE)!r})
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
used = module.use()
import yaml
print(json.dumps([used, os.environ.get("PYTHONPATH"), sys.path[0], yaml.__file__]))
"""


def load_bundled():
    spec = importlib.util.spec_from_file_location("bundled_in_test_py", BUNDLED_MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipIf(SH is None, "no sh on PATH")
class BundledFromPython(RealInterpreter, unittest.TestCase):
    """`tools/bundled.py` is the rule of the entry point for a script started past it — a script
    a scheduler starts. The probe inside `tools/py` and the
    module are two spellings of one rule, so both are asked the same question here and must agree."""

    def resolve(self, pythonpath=None):
        """The PYTHONPATH `tools/py` would start the `-S` interpreter with — `--resolve`'s second line."""
        wrapper = self.bin / "python3"
        words = [Path(sys.executable).as_posix(), "-S"]
        wrapper.write_text("#!/bin/sh\nexec " + " ".join(map(shlex.quote, words)) + ' "$@"\n', newline="\n")
        wrapper.chmod(0o755)
        env = env_without_pythonpath(PATH=str(self.bin))
        if pythonpath is not None:
            env["PYTHONPATH"] = pythonpath
        out = subprocess.run([SH, str(ENTRY), "--resolve"], env=env, capture_output=True, text=True,
                             encoding="utf-8")
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.split("\n")[1]

    def use(self, pythonpath=None):
        """What `use()` does in an interpreter started with `-S` and no help from the entry point."""
        env = env_without_pythonpath()
        if pythonpath is not None:
            env["PYTHONPATH"] = pythonpath
        out = subprocess.run([sys.executable, "-S", "-c", USE_BUNDLED], env=env, capture_output=True,
                             text=True, encoding="utf-8")
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    @staticmethod
    def parts(value):
        return [str(Path(p).resolve()) for p in (value or "").split(os.pathsep) if p]

    def test_a_missing_package_gives_the_answer_of_the_entry_point(self):
        first, second = Path(self.tmp.name) / "first", Path(self.tmp.name) / "second"
        first.mkdir()
        second.mkdir()
        caller = os.pathsep.join([str(first), str(second)])
        used, pythonpath, head, yaml_file = self.use(caller)
        self.assertTrue(used)
        self.assertEqual(self.parts(pythonpath), self.parts(self.resolve(caller)))
        self.assertEqual(self.parts(pythonpath), [str(VENDOR.resolve()), str(first.resolve()), str(second.resolve())])
        self.assertEqual(Path(head).resolve(), VENDOR.resolve())
        self.assertBundled(yaml_file)

    def test_every_package_installed_changes_nothing_as_with_the_entry_point(self):
        site = Path(self.tmp.name) / "site"
        for package in BUNDLED:
            shutil.copytree(VENDOR / package, site / package, ignore=shutil.ignore_patterns("__pycache__"))
        self.assertEqual(self.resolve(str(site)), "")
        used, pythonpath, _, yaml_file = self.use(str(site))
        self.assertFalse(used)
        self.assertEqual(pythonpath, str(site), "the caller's PYTHONPATH left exactly as it was")
        self.assertTrue(Path(yaml_file).resolve().is_relative_to(site.resolve()), yaml_file)

    def test_no_vendor_folder_changes_nothing(self):
        bundled = load_bundled()
        environ = {"PYTHONPATH": "kept"}
        before = list(sys.path)
        self.assertFalse(bundled.use(Path(self.tmp.name) / "no-vendor-here", environ=environ))
        self.assertEqual((environ, sys.path), ({"PYTHONPATH": "kept"}, before))

    def test_an_invented_package_puts_the_folder_in_front_once(self):
        bundled = load_bundled()
        vendor = Path(self.tmp.name) / "_vendor"
        (vendor / "zz_bundled_only_here").mkdir(parents=True)
        (vendor / "zz_bundled_only_here" / "__init__.py").write_text("")
        (vendor / "notes").mkdir()
        environ = {"PYTHONPATH": "kept"}
        saved = list(sys.path)
        try:
            self.assertEqual(bundled.packages(vendor), ["zz_bundled_only_here"])
            self.assertTrue(bundled.use(vendor, environ=environ))
            self.assertEqual(sys.path[0], str(vendor))
            self.assertEqual(environ["PYTHONPATH"], os.pathsep.join([str(vendor), "kept"]))
            self.assertFalse(bundled.use(vendor, environ=environ), "found now: a second call adds nothing")
            self.assertEqual(environ["PYTHONPATH"], os.pathsep.join([str(vendor), "kept"]))
        finally:
            sys.path[:] = saved


if __name__ == "__main__":
    unittest.main()
