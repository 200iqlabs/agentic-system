"""The bundled packages of `_vendor/` for a script the system starts past `tools/py`.

`tools/py` is the one way to start Python here (AGENTS.md → *Starting a script*), and on every start
it decides whether the interpreter it chose lacks any package bundled in `_vendor/` beside it; if one
is missing, `_vendor/` goes in front of PYTHONPATH ([`_vendor/README.md`](_vendor/README.md)). A
script the operating system starts with an interpreter named directly never passes through it:
Task Scheduler starts a script as `pythonw.exe <script>`, because `tools/py` is a
shell script and Git Bash's `bash.exe`, the only program that could start it there, opens a console
window for every run. On a station whose Python has
no PyYAML every such start died at its first `import yaml` (the task example-department-9233: a
client's station, 24.11.2026, seven rhythms that never ran once).

`use()` applies the rule of `tools/py` from inside the script, called before its first import of a
bundled package:

- a bundled package is a directory in `_vendor/` that holds an `__init__.py` — the directory is the
  list, as for `tools/py`;
- the interpreter has a package when `importlib.util.find_spec` finds it with a location
  (`has_location` rules out a bare folder of the same name, which Python would take for a namespace
  package);
- it has them all: nothing changes, neither `sys.path` nor PYTHONPATH;
- any is missing: `_vendor/` goes in front of `sys.path`, for this process, and in front of
  PYTHONPATH in `os.environ`, with the value already there kept behind it, for every process this
  one starts — so a child started with `sys.executable` (the events ledger's writer, the reservation
  of task numbers, an entry on a station with no Git Bash) imports the same copies. The bundled
  copies then shadow the installed ones, as under `tools/py`.

A `_vendor/` that is not there — a copy of a script run outside its checkout — changes nothing: the
import that needs the package then fails with its own message.

The probe inside `tools/py` is the same rule written for the shell, where it runs before any script
is chosen; a test keeps the two answers equal (`tools/test_py.py` → `BundledFromPython`). Standard
library only: loading this file reads nothing, and `use()` reads only the listing of `_vendor/`.
"""

from __future__ import annotations

import os
import sys
from collections.abc import MutableMapping
from importlib.util import find_spec
from pathlib import Path

VENDOR = Path(__file__).resolve().parent / "_vendor"
"""The bundled packages: `_vendor/` beside this file, the folder `tools/py` reads beside itself."""


def packages(vendor: Path = VENDOR) -> list[str]:
    """The names of the packages bundled in `vendor`, sorted; none when the folder is not there."""
    try:
        names = os.listdir(vendor)
    except OSError:
        return []
    return sorted(n for n in names if (Path(vendor) / n / "__init__.py").is_file())


def missing(vendor: Path = VENDOR) -> list[str]:
    """The bundled packages this interpreter cannot import from its own installation."""
    return [name for name in packages(vendor) if not getattr(find_spec(name), "has_location", False)]


def use(vendor: Path = VENDOR, *, environ: MutableMapping[str, str] | None = None) -> bool:
    """Put `vendor` in front of `sys.path` and of PYTHONPATH when this interpreter lacks any package
    bundled there (the module docstring); True when it did. `environ` defaults to `os.environ`. A
    second call changes nothing: the first one made every bundled package findable."""
    environ = os.environ if environ is None else environ
    if not missing(vendor):
        return False
    folder = str(vendor)
    if folder not in sys.path:
        sys.path.insert(0, folder)
    old = environ.get("PYTHONPATH")
    environ["PYTHONPATH"] = os.pathsep.join([folder] + ([old] if old else []))
    return True
