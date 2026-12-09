"""A small, dependency-free validator for a subset of JSON Schema.

Written for the data contracts that scripts in this repository check deterministically —
the events ledger (`tools/events/`) and the patch-state files (`tools/state/`). The
schemas are plain YAML dictionaries using standard JSON Schema keywords, so they stay
readable by a full validator if one is ever installed; this module only implements the
part those contracts use and rejects nothing it does not understand silently — an
unknown keyword raises, so a schema cannot claim a rule that is never checked.

Supported keywords: type, enum, const, pattern, format (date, date-time), minLength,
maxLength, minimum, maximum, required, properties, additionalProperties (bool or
schema), propertyNames, items, minItems, maxItems, uniqueItems, allOf, anyOf,
if/then/else, $ref to "#/$defs/<name>", $defs, description, title.

Also `load_yaml()`, a loader that keeps dates and times as strings: PyYAML's default
turns `2026-09-23` into a `datetime.date`, which a `type: string` rule would then reject.
"""

from __future__ import annotations

import re
from datetime import date, datetime

import yaml

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:\d{2})$"
)

_KNOWN = {
    "type", "enum", "const", "pattern", "format", "minLength", "maxLength", "minimum",
    "maximum", "required", "properties", "additionalProperties", "propertyNames", "items",
    "minItems", "maxItems", "uniqueItems", "allOf", "anyOf", "if", "then", "else", "$ref",
    "$defs", "description", "title",
}


class SchemaError(Exception):
    """The schema itself uses something this validator does not implement."""


# PyYAML's C loader (libyaml) when the interpreter's PyYAML carries it, else SafeLoader — the copy
# bundled in tools/_vendor/ ships without libyaml, and has no CSafeLoader at all. The same values
# either way (checked 6.12.2026 on the repository's 940 YAML files and 13 302 Markdown headers, the
# session register's entries among them: not one apart, and the 33 that fail fail alike) at 8-9 times
# the speed — 80.5 s of processor for all of them through SafeLoader, 9.1 s through the C loader.
# The resolvers below hold for both: the C loader builds the nodes and leaves their tags to the same
# Python resolver.
_BASE_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class _StringDatesLoader(_BASE_LOADER):
    pass


_StringDatesLoader.yaml_implicit_resolvers = {
    first: [(tag, rx) for tag, rx in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for first, resolvers in _BASE_LOADER.yaml_implicit_resolvers.items()
}


def load_yaml(text: str):
    """Parse YAML, keeping timestamps as the strings they were written as."""
    return yaml.load(text, Loader=_StringDatesLoader)  # noqa: S506 — SafeLoader subclass


def is_date(value: str) -> bool:
    if not isinstance(value, str) or not _DATE_RE.match(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def is_datetime(value: str) -> bool:
    if not isinstance(value, str) or not _DATETIME_RE.match(value):
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _type_ok(value, name: str) -> bool:
    if name == "object":
        return isinstance(value, dict)
    if name == "array":
        return isinstance(value, list)
    if name == "string":
        return isinstance(value, str)
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if name == "boolean":
        return isinstance(value, bool)
    if name == "null":
        return value is None
    raise SchemaError(f"unknown type {name!r}")


def resolve(schema: dict, root: dict) -> dict:
    """Follow a local `$ref` (only `#/$defs/<name>` is supported)."""
    seen = 0
    while isinstance(schema, dict) and "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/$defs/"):
            raise SchemaError(f"unsupported $ref {ref!r}")
        name = ref[len("#/$defs/"):]
        defs = root.get("$defs") or {}
        if name not in defs:
            raise SchemaError(f"$ref to missing definition {name!r}")
        extra = {k: v for k, v in schema.items() if k != "$ref"}
        schema = {**defs[name], **extra}
        seen += 1
        if seen > 20:
            raise SchemaError("$ref cycle")
    return schema


def child_schema(schema: dict, key: str, root: dict):
    """The schema a mapping key's value must satisfy, or None when the key is not allowed."""
    schema = resolve(schema, root)
    props = schema.get("properties") or {}
    if key in props:
        return props[key]
    extra = schema.get("additionalProperties", True)
    if extra is False:
        return None
    if extra is True:
        return {}
    return extra


def validate(value, schema: dict, root: dict | None = None, path: str = "") -> list[str]:
    """Return a list of human-readable problems; empty means valid."""
    root = root if root is not None else schema
    schema = resolve(schema, root)
    if not isinstance(schema, dict):
        raise SchemaError(f"{path or '<root>'}: schema must be a mapping")
    unknown = set(schema) - _KNOWN
    if unknown:
        raise SchemaError(f"{path or '<root>'}: unsupported keywords {sorted(unknown)}")
    where = path or "<root>"
    errors: list[str] = []

    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_type_ok(value, n) for n in names):
            errors.append(f"{where}: expected {'/'.join(names)}, got {type(value).__name__}")
            return errors
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{where}: {value!r} is not one of {schema['enum']}")
    if "const" in schema and value != schema["const"]:
        errors.append(f"{where}: must be {schema['const']!r}")

    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{where}: shorter than {schema['minLength']} characters")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{where}: longer than {schema['maxLength']} characters ({len(value)})")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{where}: {value!r} does not match {schema['pattern']}")
        fmt = schema.get("format")
        if fmt == "date" and not is_date(value):
            errors.append(f"{where}: {value!r} is not a date (YYYY-MM-DD)")
        elif fmt == "date-time" and not is_datetime(value):
            errors.append(f"{where}: {value!r} is not a date-time with a UTC offset")
        elif fmt not in (None, "date", "date-time"):
            raise SchemaError(f"{where}: unsupported format {fmt!r}")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{where}: below {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{where}: above {schema['maximum']}")

    if isinstance(value, dict):
        for key in schema.get("required") or []:
            if key not in value:
                errors.append(f"{where}: missing required field {key!r}")
        names_schema = schema.get("propertyNames")
        for key, sub in value.items():
            sub_path = f"{path}.{key}" if path else str(key)
            if names_schema is not None:
                errors += validate(key, names_schema, root, f"{sub_path} (key)")
            target = child_schema(schema, key, root)
            if target is None:
                errors.append(f"{where}: field {key!r} is not allowed")
                continue
            errors += validate(sub, target, root, sub_path)

    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{where}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{where}: more than {schema['maxItems']} items")
        if schema.get("uniqueItems"):
            seen = []
            for item in value:
                if item in seen:
                    errors.append(f"{where}: duplicate item {item!r}")
                seen.append(item)
        if "items" in schema:
            for i, item in enumerate(value):
                errors += validate(item, schema["items"], root, f"{path}[{i}]")

    for sub in schema.get("allOf") or []:
        errors += validate(value, sub, root, path)
    if "anyOf" in schema:
        if not any(not validate(value, sub, root, path) for sub in schema["anyOf"]):
            errors.append(f"{where}: matches none of the allowed shapes")
    if "if" in schema:
        branch = "then" if not validate(value, schema["if"], root, path) else "else"
        if branch in schema:
            errors += validate(value, schema[branch], root, path)
    return errors
