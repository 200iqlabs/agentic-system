"""The values of a deployment's rule store that an update's merge overwrites or drops, kept in a file before the merged
store is written.

The merge of the foundation rule store (`merge_rule_store` in update.py) takes the release's text of every rule and
carries over only what the counter tool and the setup write here: a raised counter, the sources appended to `source`,
a rule of the deployment's own, the covering role. Any other value written here — the last occurrence of a signal
(`source_signal.last`), a changed `state`, an edited text, a rule the release dropped — is replaced by the release's
value or goes with the rule. git keeps the old file, but nobody reads it there; this module lists every such value,
field by field, so that a person can see what went and put a value back by hand.

A value counts as written here when it differs from the previous release's (`base`) — or, when the source no longer
has that release, from this release's: then nothing tells an edit here from the vendor's, and every difference the
merge does not carry is kept. Nothing is restored automatically.

One file per run, `.foundation/rule-store-backups/<date>-<time>.yaml`, and none when nothing is overwritten. The
folder holds the deployment's own record of the installed foundation; the update never reads or writes it as a file
of the template's.
"""

from __future__ import annotations

import datetime as _dt
import json
from pathlib import Path

import yaml

FOLDER = ".foundation/rule-store-backups"
SCHEMA = "rule-store-backup/1"
# Header keys the merge settles by design: the rules themselves, and the later of the two dates.
SETTLED = ("rules", "last_updated")
COUNTER, SOURCE = "counter", "source_signal.source"
HEADER = """\
# Values of this repository's rule store that an update of the foundation overwrote or dropped, kept before the
# merged store was written (tools/template-update/rule_backup.py). Nothing here is applied: to restore a value, put
# `before` back into the field `field` of the rule `rule` in the store `store`, then commit. `rule: null` is a key of
# the store's header; `after: null` means the field, or the whole rule, is no longer there.
"""
_MISSING = object()


def _load(text):
    if text is None:
        return None, None
    data = yaml.safe_load(text.replace("\r\n", "\n"))
    data = json.loads(json.dumps(data if isinstance(data, dict) else {}, default=str))
    rules = {}
    for rule in data.get("rules") or []:
        if isinstance(rule, dict) and isinstance(rule.get("id"), str):
            rules[rule["id"]] = rule
    return data, rules


def _leaves(value, prefix=""):
    """field path (`source_signal.last`) -> value; a list is one value."""
    if isinstance(value, dict) and value:
        out = {}
        for key, item in value.items():
            out.update(_leaves(item, f"{prefix}.{key}" if prefix else str(key)))
        return out
    return {prefix: value}


def _words(value) -> str:
    return " ".join(str(value).split()) if value not in (None, _MISSING) else ""


def _counter_carried(here, merged, release, ref, with_base: bool) -> bool:
    if not all(isinstance(v, int) for v in (here, merged)):
        return False
    if with_base:
        return isinstance(release, int) and isinstance(ref, int) and merged - release == here - ref
    return merged >= here


def _source_carried(here, merged, ref) -> bool:
    here, before = _words(here), _words(ref)
    if not before or not here.startswith(before):
        return False
    added = here[len(before):].strip()
    return bool(added) and _words(merged).endswith(added)


def overwritten(base, ours: str, theirs: str, merged: str, store: str = "rules.yaml") -> list[dict]:
    """Every value written in the store here (`ours`) that the merged text (`merged`) no longer holds: a dict with
    `store`, `rule` (None for a header key), `field`, `before` and `after` (None when gone). `base` is the previous
    release's text or None, `theirs` this release's."""
    b_data, b_rules = _load(base)
    o_data, o_rules = _load(ours)
    t_data, t_rules = _load(theirs)
    m_data, m_rules = _load(merged)
    found = []

    def keep(rule, name, before, after):
        found.append({"store": store, "rule": rule, "field": name, "before": before,
                      "after": None if after is _MISSING else after})

    ref_data = b_data if b_data is not None else t_data
    for key, here in o_data.items():
        after = m_data.get(key, _MISSING)
        if key not in SETTLED and here != after and here != ref_data.get(key, _MISSING):
            keep(None, key, here, after)

    for rid, rule in o_rules.items():
        if b_rules is not None:
            ref = b_rules.get(rid)
        else:
            ref = t_rules.get(rid)
        mine = _leaves({k: v for k, v in rule.items() if k != "id"})
        now = _leaves({k: v for k, v in (m_rules.get(rid) or {}).items() if k != "id"})
        was = _leaves({k: v for k, v in (ref or {}).items() if k != "id"}) if ref is not None else {}
        release = _leaves({k: v for k, v in (t_rules.get(rid) or {}).items() if k != "id"})
        for name, here in mine.items():
            after = now.get(name, _MISSING)
            if here == after or (ref is not None and here == was.get(name, _MISSING)):
                continue
            if name == COUNTER and _counter_carried(here, after, release.get(name), was.get(name),
                                                    b_rules is not None and ref is not None):
                continue
            if name == SOURCE and _source_carried(here, after, was.get(name)):
                continue
            keep(rid, name, here, after)
    return found


def note(entries) -> str:
    """The plan's words on the values a merge would overwrite, or ''."""
    if not entries:
        return ""
    n = len(entries)
    return f"{n} value{'s' if n != 1 else ''} set here {'are' if n != 1 else 'is'} overwritten — --apply keeps " \
           f"{'them' if n != 1 else 'it'} in {FOLDER}/ first"


def write(root: Path, entries, when=None) -> Path | None:
    """The backup file of this run under `root`, or None when there is nothing to keep."""
    if not entries:
        return None
    when = when or _dt.datetime.now().astimezone()
    folder = root / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    stem = when.strftime("%Y-%m-%d-%H%M%S")
    path, n = folder / f"{stem}.yaml", 2
    while path.exists():
        path, n = folder / f"{stem}-{n}.yaml", n + 1
    doc = {"schema": SCHEMA, "run": when.isoformat(timespec="seconds"), "values": list(entries)}
    text = HEADER + "\n" + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=120)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def summary(root: Path, path, entries) -> str:
    """One sentence for the end of an update: how many values were kept, and where."""
    if not path:
        return ""
    n = len(entries)
    rel = Path(path).relative_to(root).as_posix()
    return (f"{n} value{'s' if n != 1 else ''} of the rule store that the merge overwrote "
            f"{'were' if n != 1 else 'was'} kept in {rel} — commit it with the update; "
            f"tools/template-update/README.md says how to put one back.")
