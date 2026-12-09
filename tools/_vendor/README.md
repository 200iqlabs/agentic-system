# _vendor — libraries shipped with the tools

The tools import two third-party libraries — `yaml` everywhere, `markdown` in the task view
— and a fresh Python has neither, above all Homebrew's Python on macOS, which refuses
`pip install` into itself (PEP 668). So both come with the tools, as pure-Python copies,
and nobody installing the tools has to run `pip`.

**The package directories here are the list.** [`tools/py`](../py) checks every directory
in this folder that holds an `__init__.py`; nothing else names what is bundled. Adding a
library is adding its package directory (plus a section below); removing one is deleting it.

## PyYAML

| | |
|---|---|
| Library | PyYAML **6.0.3** |
| Files | `yaml/*.py` — the pure-Python modules only; no `_yaml` C extension (`.pyd`, `.so`), no `__pycache__` |
| Source | the PyYAML 6.0.3 wheel from PyPI, as installed by `pip`; every file checked against the SHA-256 in the wheel's `RECORD` before copying. The `.py` modules are the same in every wheel and in the sdist's `lib/yaml/` — only the C extension is platform-specific, and it is left out |
| License | MIT — full text in [`yaml/LICENSE`](yaml/LICENSE), which has to stay next to the code |

The bundled copy has no C accelerator (`yaml.__with_libyaml__` is `False`). The tools do
not need one: `yaml.safe_load` and `yaml.safe_dump` are pure Python even when libyaml is
installed. A script that wants the C loader must not assume it — write
`getattr(yaml, "CSafeLoader", yaml.SafeLoader)`.

**Bumping the version**

1. Download a wheel of the new release — downloading installs nothing, so PEP 668 does not
   get in the way:
   `tools/py -m pip download PyYAML==<version> --no-deps --only-binary :all: -d <scratch dir>`
2. A wheel is a zip. Replace `yaml/*.py` here with the wheel's `yaml/*.py`, deleting any
   module the release dropped, and never copy `_yaml*` files. Replace `yaml/LICENSE` with the
   license from the wheel's `*.dist-info` (`licenses/LICENSE` in 6.0.3).
3. Change the version in the table above.
4. Run `tools/py -m unittest tools/test_py.py`. Its `BundledYaml` tests start the
   interpreter without `site`, so it has no PyYAML of its own and has to import this copy.

## Python-Markdown

| | |
|---|---|
| Library | Markdown (Python-Markdown) **3.10.2** |
| Files | `markdown/` — the whole package as the wheel ships it, `extensions/` included; no `__pycache__` |
| Source | the Markdown 3.10.2 wheel from PyPI (`py3-none-any`, pure Python), as installed by `pip`; every file checked against the SHA-256 in the wheel's `RECORD` before copying |
| License | BSD-3-Clause — full text in [`markdown/LICENSE.md`](markdown/LICENSE.md), which has to stay next to the code |

It needs nothing outside the standard library on Python 3.10 and newer: every
`Requires-Dist` in its metadata belongs to an extra (`testing`, `docs`). The few optional
imports are guarded and unused here — Pygments for the `codehilite` extension, `tidylib`
in `test_tools.py`.

**`markdown/test_tools.py` is not a test.** It is the library's module `markdown.test_tools`,
base classes for the library's own tests, and matches the `test_*.py` pattern by name only:
started as a test file it fails to import (`attempted relative import with no known parent
package`). A sweep over this repository's tests leaves `_vendor/` out; the copy itself is
tested by `tools/test_py.py` (`BundledMarkdown`).

**Name extensions by module path.** A short name such as `"tables"` resolves only through
the entry points an installed distribution registers, and this copy comes without a
`*.dist-info`, so it registers none. `"markdown.extensions.tables"` works with this copy
and with an installed one alike — which is how
[`tasks/serve.py`](../tasks/serve.py) asks for them.

**Bumping the version**

1. Download a wheel of the new release:
   `tools/py -m pip download Markdown==<version> --no-deps --only-binary :all: -d <scratch dir>`
2. Read its `*.dist-info/METADATA`: a `Requires-Dist` without an `extra ==` marker is a
   new runtime dependency, and it has to be bundled too — or the bump stops here.
3. Replace `markdown/` here with the wheel's `markdown/` — the whole directory, so a module
   the release dropped goes with it — and `markdown/LICENSE.md` with the license from the
   wheel's `*.dist-info` (`licenses/LICENSE.md` in 3.10.2).
4. Change the version in the table above.
5. Run `tools/py -m unittest tools/test_py.py`. Its `BundledMarkdown` tests import this
   copy without `site`, and render a task body through the view's own function.

## How it is used

[`tools/py`](../py) decides per start. The same interpreter start that checks the version
also looks up each bundled package in the interpreter's own installation:

- **all found** — the installed ones are used, and `PYTHONPATH` is left exactly as the
  caller set it;
- **any not found** — this directory is put in front of `PYTHONPATH`, and whatever the
  caller had there stays behind it. The bundled copies then shadow the installed ones too:
  the same libraries, at possibly another version.

Only a script started through `tools/py` gets the fallback — and the processes it starts,
which inherit the `PYTHONPATH` — or a script that applies the same rule to itself with
[`tools/bundled.py`](../bundled.py) before its first import of a bundled package: today the
rhythm runner, which Task Scheduler starts with `pythonw.exe` past `tools/py`
(`tools/scheduler/runner_start.py`). Any other script started by the interpreter's name still
needs the libraries installed. The probe inside `tools/py` and `bundled.py` are two spellings of
one rule; `tools/test_py.py` → `BundledFromPython` asks both the same question.
