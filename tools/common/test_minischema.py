"""Tests for minischema's YAML loader — run: tools/py -m unittest tools/common/test_minischema.py

The loader is PyYAML's C loader (libyaml) where the interpreter's PyYAML carries it, the pure-Python one where
it does not (the copy bundled in tools/_vendor/), and both give the same values: dates stay text."""

import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))

import yaml  # noqa: E402

import minischema  # noqa: E402

SAMPLE = """\
id: LABS-1
created: 2026-12-06
at: 2026-12-06T12:00:00+01:00
sha: "0123456"
n: 0123
flags: [yes, no, on, ~]
nested: {a: [1, 2.5, .inf], b: !!str 3}
text: |
  two
  lines
"""


def pure_module():
    """minischema as a station without libyaml loads it."""
    with mock.patch.dict(yaml.__dict__):
        yaml.__dict__.pop("CSafeLoader", None)
        spec = importlib.util.spec_from_file_location("minischema_without_libyaml", HERE / "minischema.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class LoaderTest(unittest.TestCase):
    def test_the_c_loader_where_pyyaml_carries_it(self):
        self.assertIs(minischema._BASE_LOADER, getattr(yaml, "CSafeLoader", yaml.SafeLoader))
        self.assertTrue(issubclass(minischema._StringDatesLoader, minischema._BASE_LOADER))

    def test_without_libyaml_the_pure_loader_and_the_same_values(self):
        pure = pure_module()
        self.assertIs(pure._BASE_LOADER, yaml.SafeLoader)
        self.assertEqual(pure.load_yaml(SAMPLE), minischema.load_yaml(SAMPLE))

    def test_dates_stay_text(self):
        data = minischema.load_yaml(SAMPLE)
        self.assertEqual((data["created"], data["at"]), ("2026-12-06", "2026-12-06T12:00:00+01:00"))
        self.assertEqual((data["sha"], data["n"], data["flags"]), ("0123456", 83, [True, False, True, None]))

    def test_the_same_values_for_the_repositorys_own_files(self):
        # 6.12.2026, the switch to the C loader: 940 YAML files and 13 302 Markdown headers, not one apart. Here
        # a sample that runs in seconds: the smaller YAML files of tools/ and the newest session register entries.
        pure = pure_module()
        listed = subprocess.run(["git", "-C", str(REPO), "ls-files", "tools/*.yaml", "sessions/*.md"],
                                capture_output=True, text=True, encoding="utf-8").stdout.split()
        yamls = [p for p in listed if p.endswith(".yaml") and (REPO / p).stat().st_size < 20_000]
        entries = sorted(p for p in listed if p.endswith(".md"))[-100:]
        texts = [(REPO / p).read_text(encoding="utf-8") for p in yamls]
        for p in entries:
            text = (REPO / p).read_text(encoding="utf-8")
            texts.append(text[4:text.find("\n---\n", 4) + 1])
        self.assertGreater(len(texts), 20)
        for text in texts:
            try:
                expected = ("ok", pure.load_yaml(text))
            except yaml.YAMLError as exc:
                expected = ("error", type(exc).__name__)
            try:
                got = ("ok", minischema.load_yaml(text))
            except yaml.YAMLError as exc:
                got = ("error", type(exc).__name__)
            self.assertEqual(got, expected)


if __name__ == "__main__":
    unittest.main()
