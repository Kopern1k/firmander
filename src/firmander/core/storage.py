"""Safe file-backed YAML storage; no service/database required."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import fcntl
import os
import tempfile
from typing import Any, Iterator

import yaml

from .errors import FirmanderError


class _UniqueKeyLoader(yaml.SafeLoader):
    """PyYAML normally accepts duplicate keys silently; reject them."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        self.flatten_mapping(node)
        result: dict = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                duplicate = key in result
            except TypeError as exc:
                raise yaml.constructor.ConstructorError(
                    None, None, "Unhashable mapping key", key_node.start_mark
                ) from exc
            if duplicate:
                raise yaml.constructor.ConstructorError(
                    None, None, f"Duplicate YAML key: {key}", key_node.start_mark
                )
            result[key] = self.construct_object(value_node, deep=deep)
        return result


def read_yaml(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as f:
            data = yaml.load(f, Loader=_UniqueKeyLoader)
    except FileNotFoundError as exc:
        raise FirmanderError("FILE_NOT_FOUND", f"Missing file: {path}", 5) from exc
    except (OSError, yaml.YAMLError) as exc:
        raise FirmanderError("YAML_READ_FAILED", f"Cannot parse {path}: {exc}", 5) from exc
    if not isinstance(data, dict):
        raise FirmanderError("YAML_INVALID", f"Expected a YAML mapping in {path}", 3)
    return data


def sync_directory(path: Path) -> None:
    """Make renames more durable on local POSIX filesystems."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_yaml(path: Path, data: dict[str, Any], *, create_only: bool = False) -> None:
    """Atomic replace, with optional collision rejection under a caller-held lock."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if create_only and path.exists():
        raise FirmanderError("ALREADY_EXISTS", f"File already exists: {path}", 4)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp = Path(temp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            yaml.safe_dump(data, out, sort_keys=False, allow_unicode=True, default_flow_style=False)
            out.flush()
            os.fsync(out.fileno())
        # With a surrounding exclusive lock, this prevents concurrent overwrites.
        if create_only and path.exists():
            raise FirmanderError("ALREADY_EXISTS", f"File already exists: {path}", 4)
        os.replace(tmp, path)
        sync_directory(path.parent)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def locked(lock_path: Path) -> Iterator[None]:
    """Advisory per-directory lock, for Linux local filesystems."""
    lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def write_bytes_atomic(path: Path, data: bytes, *, create_only: bool = False) -> None:
    """Durable binary/text sidecar writes; same lock discipline as write_yaml."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if create_only and path.exists():
        raise FirmanderError("ALREADY_EXISTS", f"File already exists: {path}", 4)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp = Path(temp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if create_only and path.exists():
            raise FirmanderError("ALREADY_EXISTS", f"File already exists: {path}", 4)
        os.replace(tmp, path)
        sync_directory(path.parent)
    finally:
        tmp.unlink(missing_ok=True)
