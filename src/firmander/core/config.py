"""The user registry contains only aliases to independent company data roots."""

from __future__ import annotations

from pathlib import Path
import os
from typing import Any

from .errors import FirmanderError
from .storage import locked, read_yaml, write_yaml


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base).expanduser() / "firmander" / "config.yaml"
    return Path.home() / ".config" / "firmander" / "config.yaml"


def default_data_dir(company_id: str) -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".local" / "share"
    return root / "firmander" / company_id


def registry_default() -> dict[str, Any]:
    return {"schema_version": 1, "default_company": None, "companies": {}}


def load_registry() -> dict[str, Any]:
    path = config_path()
    registry = read_yaml(path) if path.is_file() else registry_default()
    if registry.get("schema_version") != 1 or not isinstance(registry.get("companies"), dict):
        raise FirmanderError("CONFIG_INVALID", f"Unsupported/invalid registry: {path}", 3)
    return registry


def registry_lock() -> Path:
    return config_path().parent / ".registry.lock"


def register_company(company_id: str, root: Path, details: dict[str, Any]) -> None:
    from .validation import validate_id

    validate_id(company_id)
    root = root.expanduser().resolve()
    with locked(registry_lock()):
        cfg = load_registry()
        if company_id in cfg["companies"]:
            raise FirmanderError("COMPANY_EXISTS", f"Company alias exists: {company_id}", 4)
        for profile in cfg["companies"].values():
            if Path(profile["data_dir"]).expanduser().resolve() == root:
                raise FirmanderError("DATA_DIR_REGISTERED", f"Already registered: {root}", 4)
        from .company import initialize_company

        initialize_company(root, details)
        cfg["companies"][company_id] = {"data_dir": str(root)}
        write_yaml(config_path(), cfg)


def set_default(company_id: str | None) -> None:
    with locked(registry_lock()):
        cfg = load_registry()
        if company_id is not None and company_id not in cfg["companies"]:
            raise FirmanderError("UNKNOWN_COMPANY", f"Unknown company: {company_id}", 2)
        cfg["default_company"] = company_id
        write_yaml(config_path(), cfg)


def resolve_root(company: str | None, data_dir: Path | None) -> Path:
    if company is not None and data_dir is not None:
        raise FirmanderError("COMPANY_AMBIGUOUS", "Use --company OR --data-dir, not both")
    # The environment variable is an explicit opt-in to a particular data root.
    # A CLI --company takes precedence; a CLI --data-dir takes highest precedence.
    env_root = os.environ.get("FIRMANDER_DATA_DIR") if company is None else None
    if data_dir is not None or env_root:
        root = (data_dir or Path(env_root)).expanduser().resolve()
    else:
        cfg = load_registry()
        selected = company if company is not None else cfg.get("default_company")
        if not selected:
            aliases = ", ".join(sorted(cfg["companies"])) or "(none)"
            raise FirmanderError(
                "COMPANY_REQUIRED", f"No company selected. Use --company <id>. Available: {aliases}"
            )
        item = cfg["companies"].get(selected)
        if item is None or not isinstance(item, dict) or "data_dir" not in item:
            raise FirmanderError("UNKNOWN_COMPANY", f"Unknown company: {selected}")
        root = Path(item["data_dir"]).expanduser().resolve()
    if not (root / "company.yaml").is_file():
        raise FirmanderError("COMPANY_DATA_MISSING", f"No company.yaml at {root}", 5)
    return root
