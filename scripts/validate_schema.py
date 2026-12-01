"""A small JSON-Schema checker for the shipped result schema (no third-party deps).

The pinned evaluation image has no `jsonschema`, and a schema nobody can run is a
decoration. This implements the subset the shipped schema actually uses: type, required,
properties, enum, items, minItems, minLength, minimum, pattern and local $ref.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

TYPES = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float),
         "boolean": bool, "null": type(None)}


def validate(instance, schema, root, path="$") -> list[str]:
    errors: list[str] = []
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            return errors
        node = root
        for part in ref[2:].split("/"):
            node = node[part]
        return validate(instance, node, root, path)

    expected = schema.get("type")
    if expected is not None:
        names = expected if isinstance(expected, list) else [expected]
        ok = False
        for name in names:
            pytype = TYPES.get(name)
            if pytype is None:
                ok = True
                break
            if name == "integer" and isinstance(instance, bool):
                continue
            if isinstance(instance, pytype):
                ok = True
                break
        if not ok:
            return [f"{path}: expected {names}, got {type(instance).__name__}"]

    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: {instance!r} not in {schema['enum']}")

    if isinstance(instance, dict):
        for key in schema.get("required", []):
            if key not in instance:
                errors.append(f"{path}: missing required key '{key}'")
        props = schema.get("properties", {})
        for key, value in instance.items():
            if key in props:
                errors.extend(validate(value, props[key], root, f"{path}.{key}"))
    if isinstance(instance, list):
        if len(instance) < schema.get("minItems", 0):
            errors.append(f"{path}: needs at least {schema['minItems']} item(s)")
        if "items" in schema:
            for i, item in enumerate(instance):
                errors.extend(validate(item, schema["items"], root, f"{path}[{i}]"))
    if isinstance(instance, str):
        if len(instance) < schema.get("minLength", 0):
            errors.append(f"{path}: shorter than minLength {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append(f"{path}: does not match {schema['pattern']}")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: below minimum {schema['minimum']}")
    return errors


def main(result_path: str, schema_path: str | None = None) -> int:
    result = json.loads(Path(result_path).read_text(encoding="utf-8"))
    schema_file = Path(schema_path) if schema_path else \
        Path(__file__).resolve().parent.parent / "templates" / "result.schema.json"
    schema = json.loads(schema_file.read_text(encoding="utf-8"))
    errors = validate(result, schema, schema)
    for err in errors[:40]:
        print("ERROR", err)
    print(f"# {result_path}: {len(errors)} schema error(s) against {schema_file.name}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
