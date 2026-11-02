"""Human-facing YAML and automation-friendly JSON inputs share a single mapping contract."""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any, TextIO

from .errors import FirmanderError
from .storage import _UniqueKeyLoader
import yaml


def _unique_json_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"Duplicate JSON key: {key}")
        value[key] = item
    return value


def parse_document(content: str, *, fmt: str = "yaml") -> dict[str, Any]:
    """Parse input data, rejecting duplicate keys, unsafe YAML tags and non-object roots."""
    if fmt not in {"yaml", "json"}:
        raise FirmanderError("INPUT_FORMAT_INVALID", f"Unsupported input format: {fmt}", 3)
    try:
        if fmt == "json":
            # parse_constant rejects NaN and Infinity, which are not valid JSON values.
            def invalid_constant(s: str) -> None:
                raise ValueError(f"Non-finite JSON value: {s}")
            result = json.loads(content, object_pairs_hook=_unique_json_pairs,
                                parse_constant=invalid_constant)
        else:
            result = yaml.load(content, Loader=_UniqueKeyLoader)
    except (ValueError, json.JSONDecodeError, yaml.YAMLError) as exc:
        raise FirmanderError("INPUT_PARSE_FAILED", f"Invalid {fmt.upper()} input: {exc}", 3) from exc
    if not isinstance(result, dict):
        raise FirmanderError("INPUT_SCHEMA_INVALID", "Expected a mapping/object at document root", 3)
    return result


def load_document(source: str | Path, *, fmt: str = "auto", stream: TextIO | None = None) -> dict[str, Any]:
    """Read YAML/JSON from a file or stdin (source='-'). No data is written."""
    if fmt not in {"auto", "yaml", "json"}:
        raise FirmanderError("INPUT_FORMAT_INVALID", f"Unsupported input format: {fmt}", 3)
    if str(source) == "-":
        content = (stream or sys.stdin).read()
        detected = "json" if content.lstrip().startswith(("{", "[")) else "yaml"
    else:
        path = Path(source).expanduser()
        try:
            content = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise FirmanderError("INPUT_READ_FAILED", f"Cannot read {path}: {exc}", 5) from exc
        ext = path.suffix.lower()
        detected = {".json": "json", ".yaml": "yaml", ".yml": "yaml"}.get(ext)
        if fmt == "auto" and detected is None:
            raise FirmanderError("INPUT_FORMAT_INVALID", "Use .yaml/.yml/.json or --input-format", 3)
    return parse_document(content, fmt=(detected if fmt == "auto" else fmt))
