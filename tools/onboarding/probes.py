"""The probes: each kind looks at one thing on the station or in the repository and answers with one of
four states — present, missing, person (a person's act is needed: consent, a login, a decision) or
unknown (the probe could not run, with the reason).

A probe only reads. Commands run without a shell, from the root, under a time limit, with their output
captured; the same argv runs once per invocation however many checks use it. A probe never returns or
prints a value it read from `.env`, and of `.claude/settings.local.json` it reads two keys by name.
"""
from __future__ import annotations

import ast
import glob as globmod
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import yaml

import registry as R

PRESENT, MISSING, PERSON, UNKNOWN = "present", "missing", "person", "unknown"
STATES = (PRESENT, MISSING, PERSON, UNKNOWN)
COMMAND_KINDS = ("command", "mcp_station")
STATION_SETTINGS = ".claude/settings.local.json"
ENABLED_KEY, DISABLED_KEY = "enabledMcpjsonServers", "disabledMcpjsonServers"
PLAN_LINE = re.compile(r"enabledMcpjsonServers\s+(\[.*?\])\s+and\s+disabledMcpjsonServers\s+(\[.*\])\s*$")
REASON_KEYS = ("gaps", "errors", "problems", "findings")
ITEM_TEXT_KEYS = ("message", "reason", "text", "fix", "code")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class Result:
    state: str
    reason: str = ""


@dataclass
class CommandResult:
    code: int | None
    stdout: str = ""
    stderr: str = ""
    error: str | None = None     # set when the command did not run to an exit code
    timed_out: bool = False      # it ran past its time limit — the session hook then says nothing


class Unresolved(Exception):
    """A placeholder has no value for this check; the message is the reason."""


@dataclass
class Context:
    config: R.Config
    layout: R.Layout
    person: str | None
    entry: dict | None
    entry_error: str | None
    skills: dict[str, str]
    timeout: float
    commands: dict[tuple, CommandResult] = field(default_factory=dict)
    timed_out: bool = False      # a git call ran past the time limit (commands carry their own flag)
    repository_files: list[str] | None = None   # the working tree's files, listed once for `placement_home`

    @property
    def root(self) -> Path:
        return self.config.root

    @property
    def ran_out_of_time(self) -> bool:
        """Whether anything this context ran went past its time limit — the answer is then incomplete."""
        return self.timed_out or any(r.timed_out for r in self.commands.values())

    def values(self, check: R.Check) -> dict[str, str | None]:
        return {
            "root": str(self.root),
            "company": self.layout.company,
            "department": check.department_dir,
            "person": self.person,
            "people_registry": self.config.people_registry,
            "task_contract": self.config.task_contract,
        }


# --- placeholders ------------------------------------------------------------------------------------------

WHY_UNSET = {
    "company": "no company declared in the task contract",
    "department": "no department for this check file",
    "person": "the station names no person (pass --person, set STATION_PERSON or write `person:` in CLAUDE.local.md)",
}


def expand(value, values: dict[str, str | None]):
    if isinstance(value, str):
        def one(match):
            name = match.group(1)
            if name not in values:
                raise Unresolved(f"unknown placeholder {{{name}}}")
            if values[name] is None:
                raise Unresolved(WHY_UNSET.get(name, f"no value for {{{name}}}"))
            return str(values[name])
        return R.PLACEHOLDER_RE.sub(one, value)
    if isinstance(value, list):
        return [expand(v, values) for v in value]
    if isinstance(value, dict):
        return {k: expand(v, values) for k, v in value.items()}
    return value


# --- commands ----------------------------------------------------------------------------------------------


def command_argv(check: R.Check, ctx: Context) -> list[str]:
    """The argv a command-kind probe runs, placeholders expanded, interpreter added — or Unresolved."""
    probe = check.probe
    template = ctx.config.commands.get(probe["run"]) if "run" in probe else probe.get("argv")
    if not template:
        raise Unresolved(f"command `{probe.get('run')}` is not named in the configuration")
    return resolve_argv(ctx.config, expand(list(template), ctx.values(check)))


def resolve_argv(config: R.Config, argv: list[str]) -> list[str]:
    """An argv as this machine starts it — or Unresolved: a `.py` script (from the root) runs on the
    interpreter running this tool, a path with `/` runs as it is, a bare name is a program on PATH."""
    first = argv[0]
    if first.endswith(".py"):
        path = config.at(first)
        if not path.is_file():
            raise Unresolved(f"script not found: {first}")
        return [sys.executable, str(path), *argv[1:]]
    if "/" in first:
        path = config.at(first)
        if not path.is_file():
            raise Unresolved(f"script not found: {first}")
        return [str(path), *argv[1:]]
    if shutil.which(first) is None:
        raise Unresolved(f"command not found: {first}")
    return list(argv)


def run_command(argv: list[str], root: Path, timeout: float) -> CommandResult:
    try:
        proc = subprocess.run(argv, cwd=str(root), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, stdin=subprocess.DEVNULL,
                              creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return CommandResult(None, error=f"timed out after {timeout:g} s", timed_out=True)
    except OSError as exc:
        return CommandResult(None, error=f"cannot start: {exc.__class__.__name__}: {exc}")
    return CommandResult(proc.returncode, proc.stdout or "", proc.stderr or "")


def prefetch(checks: list[R.Check], ctx: Context) -> None:
    """Run every distinct command the checks need, all in one process (`batch.py`); the results wait in
    `ctx.commands`. Until 6.12.2026 each command was a Python of its own, side by side — nine at a session
    start on one station, 2.26 s of processor; in one process the same answers took 1.11 s. Where that
    process cannot be started, the commands run side by side as before."""
    wanted: list[tuple] = []
    for check in checks:
        if check.probe.get("kind") not in COMMAND_KINDS:
            continue
        try:
            key = tuple(command_argv(check, ctx))
        except Unresolved:
            continue
        if key not in ctx.commands and key not in wanted:
            wanted.append(key)
    if not wanted:
        return
    results = run_batch(wanted, ctx.root, ctx.timeout)
    if results is None:
        with ThreadPoolExecutor(max_workers=min(8, len(wanted))) as pool:
            results = list(pool.map(lambda key: run_command(list(key), ctx.root, ctx.timeout), wanted))
    ctx.commands.update(zip(wanted, results))


BATCH = Path(__file__).resolve().parent / "batch.py"
# The batch's own process group, so that past the time limit the command it is running stops with it.
GROUP = ({"creationflags": NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
         else {"start_new_session": True})


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True,
                           creationflags=NO_WINDOW)
        else:
            os.killpg(proc.pid, 9)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def run_batch(keys: list[tuple], root: Path, timeout: float) -> list[CommandResult] | None:
    """The commands' results from one process running them in turn, under one time limit for all of them:
    a command the limit cut short, and every one after it, is `timed_out` — the session hook then says
    nothing, as it did when one command ran past its own limit. None when the process cannot be started."""
    job = json.dumps({"root": str(root), "commands": [list(k) for k in keys]}, ensure_ascii=False)
    try:
        proc = subprocess.Popen([sys.executable, str(BATCH)], cwd=str(root), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **GROUP)
    except OSError:
        return None
    timed_out = False
    try:
        out, _err = proc.communicate(job.encode("utf-8"), timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_group(proc)
        out, _err = proc.communicate()
    answers: list[CommandResult] = []
    for line in (out or b"").decode("utf-8", "replace").splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            break
        answers.append(CommandResult(item.get("code"), item.get("stdout") or "", item.get("stderr") or "",
                                     item.get("error")))
    if not timed_out and len(answers) < len(keys):
        if not answers:
            return None   # the batch itself failed before its first answer: run the commands as before
        cause = "the batch of commands stopped before it"
        answers += [CommandResult(None, error=cause) for _ in keys[len(answers):]]
    while len(answers) < len(keys):
        answers.append(CommandResult(None, error=f"timed out after {timeout:g} s", timed_out=True))
    return answers


def _command(check: R.Check, ctx: Context) -> CommandResult:
    key = tuple(command_argv(check, ctx))
    if key not in ctx.commands:
        ctx.commands[key] = run_command(list(key), ctx.root, ctx.timeout)
    return ctx.commands[key]


def first_line(res: CommandResult) -> str:
    """What a command said, in one line: the first item of a JSON report's gaps or errors, else the first
    line of its error stream, else the first line of its output."""
    try:
        data = json.loads(res.stdout)
    except ValueError:
        data = None
    if isinstance(data, dict):
        for key in REASON_KEYS:
            items = data.get(key)
            if isinstance(items, list) and items:
                item = items[0]
                if isinstance(item, dict):
                    said = next((item[k] for k in ITEM_TEXT_KEYS if isinstance(item.get(k), str) and item[k]), None)
                    text = said or json.dumps(item, ensure_ascii=False)
                else:
                    text = str(item)
                return _clip(text) + (f" (+{len(items) - 1} more)" if len(items) > 1 else "")
    for stream in (res.stderr, "" if data is not None else res.stdout):
        for line in stream.splitlines():
            if line.strip():
                return _clip(line.strip())
    return f"exit code {res.code}"


def _clip(text: str, width: int = 160) -> str:
    return text if len(text) <= width else text[:width - 1] + "…"


# --- values in documents -----------------------------------------------------------------------------------


def lookup(doc, key: str) -> list:
    """Every value at a dotted key path; `name[]` steps into every element of a list."""
    current = [doc]
    for part in str(key).split("."):
        many = part.endswith("[]")
        name = part[:-2] if many else part
        nxt = []
        for node in current:
            if name == "" and many and isinstance(node, list):
                nxt.extend(node)
            elif isinstance(node, dict) and name in node:
                value = node[name]
                if many:
                    if isinstance(value, list):
                        nxt.extend(value)
                else:
                    nxt.append(value)
        current = nxt
    return current


def same(a, b) -> bool:
    if a == b:
        return True
    if isinstance(a, bool) or isinstance(b, bool):
        return str(a).lower() == str(b).lower()
    return str(a) == str(b)


def filled(value, unset_marker: str) -> bool:
    if value is None or value == "" or value == [] or value == {}:
        return False
    return not (unset_marker and isinstance(value, str) and value == unset_marker)


def _show(value) -> str:
    return _clip(json.dumps(value, ensure_ascii=False, default=str), 60)


# --- the kinds ---------------------------------------------------------------------------------------------


def probe_command(check, ctx, probe) -> Result:
    res = _command(check, ctx)
    if res.error:
        return Result(UNKNOWN, res.error)
    ok, person, missing = R.code_lists(probe)
    if res.code in ok:
        if "json" in probe:
            try:
                data = json.loads(res.stdout)
            except ValueError:
                return Result(UNKNOWN, "the output is not JSON")
            found = lookup(data, probe["json"])
            if "equals" in probe:
                good = any(same(v, probe["equals"]) for v in found)
                cond = f"equal {_show(probe['equals'])}"
            elif "empty" in probe:
                good = all(not filled(v, "") for v in found)
                cond = "be empty"
            else:
                good = any(filled(v, "") for v in found)
                cond = "be non-empty"
            if not good:
                return Result(MISSING, f"`{probe['json']}` does not {cond}")
        if probe.get("stdout_empty") and res.stdout.strip():
            return Result(MISSING, f"output not empty: {_clip(res.stdout.strip().splitlines()[0])}")
        return Result(PRESENT, "")
    if res.code in person:
        return Result(PERSON, first_line(res))
    if res.code in missing:
        return Result(MISSING, first_line(res))
    return Result(UNKNOWN, f"exit code {res.code}: {first_line(res)}")


def probe_file(check, ctx, probe) -> Result:
    path = ctx.config.at(probe["path"])
    shown = probe["path"]
    if not path.exists():
        return Result(MISSING, f"no file {shown}")
    if not path.is_file():
        return Result(MISSING, f"{shown} is not a file")
    need = probe.get("min_bytes") or 0
    size = path.stat().st_size
    if size < need:
        return Result(MISSING, f"{shown} has {size} bytes, needs at least {need}")
    return Result(PRESENT, "")


def _glob(ctx, pattern: str) -> list[str]:
    return sorted(globmod.glob(str(ctx.root / pattern), recursive=True))


def probe_glob(check, ctx, probe) -> Result:
    need = probe.get("min", 1)
    found = _glob(ctx, probe["pattern"])
    if len(found) >= need:
        return Result(PRESENT, f"{len(found)} match(es)")
    return Result(MISSING, f"{len(found)} match(es) of {probe['pattern']}, needs {need}")


def read_record(path: Path):
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".md":
        return R.frontmatter(text)
    if path.suffix in (".yaml", ".yml"):
        return R.load_yaml_text(text)
    return None


def record_matches(doc, where: dict) -> bool:
    """Every condition holds. A list value is met by one list at the key, or by the single values a `[]` path
    reaches taken together (`"umowy[].rodzaj": [nda, dpa]` — the register has an entry of each kind)."""
    if not isinstance(doc, dict):
        return False
    for key, want in where.items():
        found = lookup(doc, key)
        if isinstance(want, list):
            pools = [v for v in found if isinstance(v, list)]
            single = [v for v in found if not isinstance(v, list)]
            if single:
                pools.append(single)
            if not any(all(any(same(item, w) for item in got) for w in want) for got in pools):
                return False
        elif not any(same(v, want) for v in found):
            return False
    return True


def old_shape_of(doc, where: dict) -> list[str]:
    """The old keys (`schemat`) a record still has at its top, unless the condition itself asks for one."""
    if not isinstance(doc, dict):
        return []
    return [key for key in R.OLD_KEYS if key in doc and key not in where]


def old_shape_detail(ctx, found: list[tuple[Path, list[str]]]) -> str:
    """The reason of a record that does not match only because it is in the old shape: never a plain miss."""
    path, keys = found[0]
    text = R.old_shape_error(R.rel(ctx.config.root, path), keys, ctx.config.old_shape_migration)
    return text if len(found) == 1 else f"{text} (and {len(found) - 1} more)"


def probe_record(check, ctx, probe) -> Result:
    need = probe.get("min", 1)
    matched = unreadable = 0
    old: list[tuple[Path, list[str]]] = []
    files = [Path(p) for p in _glob(ctx, probe["pattern"]) if Path(p).suffix in (".md", ".yaml", ".yml")]
    for path in files:
        try:
            doc = read_record(path)
        except (OSError, UnicodeError, yaml.YAMLError):
            unreadable += 1
            continue
        if record_matches(doc, probe["where"]):
            matched += 1
        elif old_shape_of(doc, probe["where"]):
            old.append((path, old_shape_of(doc, probe["where"])))
    if matched >= need:
        return Result(PRESENT, f"{matched} of {len(files)} records match")
    if old:
        return Result(MISSING, old_shape_detail(ctx, old))
    extra = f"; {unreadable} unreadable" if unreadable else ""
    return Result(MISSING, f"{matched} of {len(files)} records match, needs {need}{extra}")


def probe_yaml_value(check, ctx, probe) -> Result:
    shown, key = probe["path"], probe["key"]
    try:
        doc = R.read_yaml(ctx.config.at(shown))
    except FileNotFoundError:
        return Result(UNKNOWN, f"cannot read {shown}: no such file")
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        return Result(UNKNOWN, f"cannot read {shown} ({exc.__class__.__name__})")
    found = lookup(doc, key)
    marker = ctx.config.unset_marker
    if "present" in probe:
        return Result(PRESENT, "") if found else Result(MISSING, f"`{key}` is absent from {shown}")
    if "absent" in probe:
        return Result(PRESENT, "") if not found else Result(MISSING, f"`{key}` is still in {shown}")
    if "equals" in probe:
        if any(same(v, probe["equals"]) for v in found):
            return Result(PRESENT, "")
        got = _show(found[0]) if found else "absent"
        return Result(MISSING, f"`{key}` is {got}, not {_show(probe['equals'])}")
    if "not_equals" in probe:
        if not found:
            return Result(MISSING, f"`{key}` is absent from {shown}")
        if any(same(v, probe["not_equals"]) for v in found):
            return Result(MISSING, f"`{key}` is still {_show(probe['not_equals'])}")
        return Result(PRESENT, "")
    if "nonempty" in probe:
        if any(filled(v, marker) for v in found):
            return Result(PRESENT, "")
        return Result(MISSING, f"`{key}` is empty or unset in {shown}")
    want = probe["contains"]
    if any(isinstance(v, list) and any(same(item, want) for item in v) for v in found):
        return Result(PRESENT, "")
    return Result(MISSING, f"`{key}` in {shown} does not contain {_show(want)}")


def _entry_or_result(ctx) -> tuple[dict | None, Result | None]:
    if not ctx.person:
        return None, Result(UNKNOWN, WHY_UNSET["person"])
    if ctx.entry_error:
        return None, Result(UNKNOWN, ctx.entry_error)
    if ctx.entry is None:
        return None, Result(MISSING, f"no entry for {ctx.person}")
    return ctx.entry, None


def probe_person_field(check, ctx, probe) -> Result:
    entry, result = _entry_or_result(ctx)
    if result:
        return result
    name, marker = probe["field"], ctx.config.unset_marker
    if name not in entry:
        return Result(MISSING, f"`{name}` is not set for {ctx.person}")
    value = entry[name]
    if marker and isinstance(value, str) and value == marker:
        return Result(MISSING, f"`{name}` of {ctx.person} is `{marker}`")
    if "nonempty" in probe and not filled(value, marker):
        return Result(MISSING, f"`{name}` of {ctx.person} is empty")
    return Result(PRESENT, "")


def git(ctx, *args) -> tuple[int | None, str]:
    try:
        proc = subprocess.run(["git", "-C", str(ctx.root), *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=ctx.timeout,
                              stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as exc:
        if isinstance(exc, subprocess.TimeoutExpired):
            ctx.timed_out = True
        return None, f"git cannot run ({exc.__class__.__name__})"
    return proc.returncode, (proc.stdout or "").strip()


def probe_git_identity(check, ctx, probe) -> Result:
    entry, result = _entry_or_result(ctx)
    if result:
        return result
    # The address git would sign the next commit with: the environment's author address first, as git reads it.
    email = (os.environ.get("GIT_AUTHOR_EMAIL") or "").strip()
    if not email:
        code, out = git(ctx, "config", "--get", "user.email")
        if code is None:
            return Result(UNKNOWN, out)
        email = out if code == 0 else ""
    if not email:
        return Result(MISSING, "git user.email is not set on this station")
    known = entry.get("git_identities")
    if not isinstance(known, list):
        return Result(MISSING, f"`git_identities` of {ctx.person} is not a list of addresses")
    if any(str(k).strip().lower() == email.lower() for k in known):
        return Result(PRESENT, "")
    return Result(MISSING, f"git user.email {email} is not among {ctx.person}'s `git_identities`")


def probe_git_hooks(check, ctx, probe) -> Result:
    code, configured = git(ctx, "config", "--get", "core.hooksPath")
    if code is None:
        return Result(UNKNOWN, configured)
    custom = configured if code == 0 and configured else ""
    # `core.hooksPath` replaces the hooks folder: a relative value is taken from the top of the working tree,
    # where git runs the hooks; a leading `~` is the home folder. The hooks are looked for there, and the
    # installer that fills `.git/hooks` is not what puts them in place.
    folder = None
    if custom:
        folder = Path(os.path.expanduser(custom))
        if not folder.is_absolute():
            folder = ctx.root / folder
    absent, inert = [], []
    for hook in probe["hooks"]:
        if folder is not None:
            path = folder / hook
        else:
            code, out = git(ctx, "rev-parse", "--git-path", f"hooks/{hook}")
            if code != 0 or not out:
                return Result(UNKNOWN, f"git cannot say where hooks live ({out or code})")
            path = Path(out) if Path(out).is_absolute() else ctx.root / out
        # On Windows git runs any existing hook file whatever its mode, and `os.access` answers the same.
        if not path.exists():
            absent.append(hook)
        elif not os.access(path, os.X_OK):
            inert.append(hook)
    if absent or inert:
        parts = ([f"not installed: {', '.join(absent)}"] if absent else []) + \
                ([f"not executable: {', '.join(inert)}"] if inert else [])
        where = f" (in core.hooksPath {custom})" if custom else ""
        return Result(MISSING, "; ".join(parts) + where)
    return Result(PRESENT, "")


def probe_skill_links(check, ctx, probe) -> Result:
    folder = ctx.config.at(probe["dir"])
    lacking = [name for name in sorted(ctx.skills) if not os.path.exists(folder / name)]
    if not lacking:
        return Result(PRESENT, f"{len(ctx.skills)} skills linked")
    more = f" (+{len(lacking) - 5} more)" if len(lacking) > 5 else ""
    return Result(MISSING, f"{len(lacking)} of {len(ctx.skills)} skills have no entry in {probe['dir']}: "
                           f"{', '.join(lacking[:5])}{more}")


def probe_mcp_station(check, ctx, probe) -> Result:
    res = _command(check, ctx)
    if res.error:
        return Result(UNKNOWN, res.error)
    if res.code == 2:
        return Result(MISSING, first_line(res))
    if res.code != 0:
        return Result(UNKNOWN, f"exit code {res.code}: {first_line(res)}")
    lines = [line for line in res.stdout.splitlines() if line.strip()]
    match = PLAN_LINE.search(lines[-1]) if lines else None
    if not match:
        return Result(UNKNOWN, "the station plan's last line cannot be read")
    try:
        enabled, disabled = (ast.literal_eval(match.group(1)), ast.literal_eval(match.group(2)))
    except (ValueError, SyntaxError):
        return Result(UNKNOWN, "the station plan's lists cannot be read")
    if not (isinstance(enabled, list) and isinstance(disabled, list)):
        return Result(UNKNOWN, "the station plan's lists cannot be read")
    shown = probe.get("settings") or STATION_SETTINGS
    path = ctx.config.at(shown)
    settings = {}
    if path.is_file():
        try:
            settings = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError):
            return Result(UNKNOWN, f"{shown} is not readable JSON")
        if not isinstance(settings, dict):
            return Result(UNKNOWN, f"{shown} is not a JSON object")
    have_on = settings.get(ENABLED_KEY) if isinstance(settings.get(ENABLED_KEY), list) else []
    have_off = settings.get(DISABLED_KEY) if isinstance(settings.get(DISABLED_KEY), list) else []
    plan_on, plan_off = set(map(str, enabled)), set(map(str, disabled))
    now_on, now_off = set(map(str, have_on)), set(map(str, have_off))
    if plan_on == now_on and plan_off == now_off:
        return Result(PRESENT, "")
    diffs = []
    for label, plan, now in (("enabled", plan_on, now_on), ("disabled", plan_off, now_off)):
        change = [f"+{n}" for n in sorted(plan - now)] + [f"-{n}" for n in sorted(now - plan)]
        if change:
            diffs.append(f"{label} {' '.join(change)}")
    return Result(PERSON, f"the station plan differs from {shown}: {'; '.join(diffs)}")


def probe_sqlite_fts5(check, ctx, probe) -> Result:
    try:
        import sqlite3
    except ImportError:
        return Result(MISSING, "this Python has no sqlite3 module")
    try:
        con = sqlite3.connect(":memory:")
        try:
            con.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        finally:
            con.close()
    except sqlite3.Error as exc:
        return Result(MISSING, f"SQLite of this Python has no FTS5 ({exc})")
    return Result(PRESENT, "")


def env_value_set(text: str, name: str) -> bool | None:
    """Whether the last line assigning exactly `name` gives it a non-empty value; None when no line does.
    The value itself never leaves this function."""
    pattern = re.compile(r"^\s*(?:export\s+)?" + re.escape(name) + r"\s*=(.*)$")
    result = None
    for line in text.splitlines():
        match = pattern.match(line)
        if not match:
            continue
        value = match.group(1).strip()
        if value[:1] in ("'", '"'):
            end = value.find(value[0], 1)
            value = value[1:end] if end != -1 else value[1:]
        else:
            value = value.split(" #", 1)[0].strip()
        result = bool(value.strip())
    return result


def probe_env_present(check, ctx, probe) -> Result:
    shown, name = probe["file"], probe["name"]
    path = ctx.config.at(shown)
    if not path.is_file():
        return Result(MISSING, f"no file {shown}")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return Result(UNKNOWN, f"cannot read {shown} ({exc.__class__.__name__})")
    found = env_value_set(text, name)
    if found is None:
        return Result(MISSING, f"no {name} in {shown}")
    if not found:
        return Result(MISSING, f"{name} is empty in {shown}")
    return Result(PRESENT, "")


def probe_company(check, ctx, probe) -> Result:
    """The task contract names a company (through the layout module), and its folder holds the company's
    declaration file. The company is required: without it the people registry and the company's
    blocks have no home, so its absence is one gap of setup, not a row of `unknown`s."""
    company = ctx.layout.company
    if not company:
        return Result(MISSING, "the task contract declares no company (`company:`)")
    path = ctx.root / company / probe["file"]
    if not path.is_file():
        return Result(MISSING, f"no {company}/{probe['file']}")
    return Result(PRESENT, "")


def probe_placement_home(check, ctx, probe) -> Result:
    """The home of a kind of the placement rule set, named by its `id`, holds at least `min` files (default 1);
    with `where`, at least `min` of them whose record meets it, read as the `record` probe reads one. The check
    names the kind, never a path: the rule set is the one home of where a block's content lies, so a
    moved home moves the check with it."""
    try:
        module, rules = R.placement_rules(ctx.config)
    except R.ConfigError as exc:
        return Result(UNKNOWN, exc.errors[0])
    kind = module.kind_by_id(rules, probe["home"])
    if kind is None:
        return Result(UNKNOWN, f"no kind of the placement rule set has `id: {probe['home']}`")
    if kind.regex is None:
        return Result(UNKNOWN, f"the home of `{probe['home']}` lies outside the repository ({kind.home})")
    if ctx.repository_files is None:
        ctx.repository_files = module.repository_files(ctx.root)
    need = probe.get("min", 1)
    files = [f for f in ctx.repository_files if kind.regex.fullmatch(f)]
    home = kind.home.replace("{company}", ctx.layout.company) if ctx.layout.company else kind.home
    if "where" not in probe:
        if len(files) >= need:
            return Result(PRESENT, f"{len(files)} file(s) in {home}")
        return Result(MISSING, f"{len(files)} file(s) in {home}, needs {need}")
    matched = unreadable = 0
    old: list[tuple[Path, list[str]]] = []
    for name in files:
        path = ctx.root / name
        try:
            doc = read_record(path)
        except (OSError, UnicodeError, yaml.YAMLError):
            unreadable += 1
            continue
        if record_matches(doc, probe["where"]):
            matched += 1
        elif old_shape_of(doc, probe["where"]):
            old.append((path, old_shape_of(doc, probe["where"])))
    if matched >= need:
        return Result(PRESENT, f"{matched} of {len(files)} file(s) in {home} match")
    if old:
        return Result(MISSING, old_shape_detail(ctx, old))
    extra = f"; {unreadable} unreadable" if unreadable else ""
    return Result(MISSING, f"{matched} of {len(files)} file(s) in {home} match, needs {need}{extra}")


KINDS = {
    "command": probe_command,
    "file": probe_file,
    "glob": probe_glob,
    "record": probe_record,
    "yaml_value": probe_yaml_value,
    "person_field": probe_person_field,
    "git_identity": probe_git_identity,
    "git_hooks": probe_git_hooks,
    "skill_links": probe_skill_links,
    "mcp_station": probe_mcp_station,
    "sqlite_fts5": probe_sqlite_fts5,
    "env_present": probe_env_present,
    "company": probe_company,
    "placement_home": probe_placement_home,
}
assert set(KINDS) == set(R.PROBE_FIELDS), "every probe kind the registry knows has an implementation"


def evaluate(check: R.Check, ctx: Context) -> Result:
    """The probe's state for this check. `person_action` turns a `missing` into `person`."""
    kind = check.probe.get("kind")
    fn = KINDS.get(kind)
    if fn is None:
        return Result(UNKNOWN, f"unknown probe kind `{kind}`")
    try:
        fields = {k: v for k, v in check.probe.items() if k not in ("kind", "run")}
        probe = {"kind": kind, **expand(fields, ctx.values(check))}
        if "run" in check.probe:
            probe["run"] = check.probe["run"]
        result = fn(check, ctx, probe)
    except Unresolved as exc:
        return Result(UNKNOWN, str(exc))
    except Exception as exc:  # noqa: BLE001 — a probe that breaks is a probe that did not run
        return Result(UNKNOWN, f"the probe failed: {exc.__class__.__name__}: {_clip(str(exc), 120)}")
    if result.state == MISSING and check.person_action:
        return Result(PERSON, result.reason)
    return result
