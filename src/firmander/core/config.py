"""The user registry contains only aliases to independent company data roots."""

from __future__ import annotations

from pathlib import Path
import os
import shutil
from uuid import uuid4
from typing import Any

from .errors import FirmanderError
from .storage import locked, read_yaml, write_yaml, sync_directory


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
    return {"schema_version": 1, "default_company": None, "companies": {}, "archived_companies": {}}


def load_registry() -> dict[str, Any]:
    path = config_path()
    registry = read_yaml(path) if path.is_file() else registry_default()
    if registry.get("schema_version") != 1 or not isinstance(registry.get("companies"), dict) or not isinstance(registry.get("archived_companies", {}), dict):
        raise FirmanderError("CONFIG_INVALID", f"Unsupported/invalid registry: {path}", 3)
    registry.setdefault("archived_companies", {})  # compatible with v0.1.0a8 registries
    return registry


def registry_lock() -> Path:
    return config_path().parent / ".registry.lock"



def find_duplicate_company(
    cfg: dict[str, Any], company_id: str, root: Path, details: dict[str, Any]
) -> tuple[str, str] | None:
    """Detect collisions by alias, directory or legal identity, not just local alias.

    Do not use name alone if BOTH companies have different IČO values.
    Missing inaccessible profiles are not silently treated as non-matches:
    registrations still protect aliases and roots; visible identities are checked.
    """
    candidate = details["company"]
    cand_ids = candidate.get("identifiers") or {}
    cand_country = candidate.get("country", "").upper()
    for alias, entry in cfg["companies"].items():
        registered_root = Path(entry["data_dir"]).expanduser().resolve()
        if alias == company_id:
            return alias, "alias"
        if registered_root == root:
            return alias, "data directory"
        # A corrupted/missing registered profile is not an excuse for reusing a path.
        company_file = registered_root / "company.yaml"
        if not company_file.is_file():
            continue
        from .company import company_doc

        existing = company_doc(registered_root)["company"]
        if existing.get("country", "").upper() != cand_country:
            continue
        exist_ids = existing.get("identifiers") or {}
        for field in ("company_id", "tax_id", "vat_id"):
            left = str(cand_ids.get(field) or "").upper().replace(" ", "")
            right = str(exist_ids.get(field) or "").upper().replace(" ", "")
            if left and right and left == right:
                return alias, field
        left_ico = str(cand_ids.get("company_id") or "").strip()
        right_ico = str(exist_ids.get("company_id") or "").strip()
        name_same = " ".join(candidate["name"].lower().split()) == " ".join(existing["name"].lower().split())
        # Name is only used as a fallback when at least one side lacks IČO.
        if name_same and (not left_ico or not right_ico):
            return alias, "name (verify identity)"
    return None


def deleted_data_dir(root: Path) -> Path:
    """The archive lives alongside the active root: /path/sro -> /path/sro.del."""
    return root.with_name(root.name + ".del")


def _registered_under(root: Path, cfg: dict[str, Any], excluded_alias: str) -> str | None:
    """Never move a directory containing another registered company's root."""
    for alias, entry in cfg["companies"].items():
        if alias == excluded_alias:
            continue
        other = Path(entry["data_dir"]).expanduser().resolve()
        if other == root or other.is_relative_to(root):
            return alias
    return None


def archive_company(company_id: str, *, replace_archive: bool = False) -> Path:
    """Rename the data directory to .del, then remove its registry entry.

    Replacement of a previous .del requires an explicit opt-in. The old archive
    is staged aside until both the rename and registry update succeed, so an
    interrupted/failed registry write can be rolled back.
    """
    with locked(registry_lock()):
        cfg = load_registry()
        entry = cfg["companies"].get(company_id)
        if entry is None:
            raise FirmanderError("UNKNOWN_COMPANY", f"Unknown company: {company_id}", 2)
        root = Path(entry["data_dir"]).expanduser().resolve()
        archive = deleted_data_dir(root)
        if not root.is_dir() or root.is_symlink():
            raise FirmanderError("COMPANY_DATA_MISSING", f"Company directory missing: {root}", 5)
        from .company import company_doc
        if company_doc(root)["company"]["id"] != company_id:
            raise FirmanderError("COMPANY_ID_MISMATCH", f"Directory does not belong to {company_id}: {root}", 4)
        conflict = _registered_under(root, cfg, company_id)
        if conflict or _registered_under(archive, cfg, company_id):
            raise FirmanderError("COMPANY_DIR_IN_USE", "Cannot archive a directory used by another registered company", 4)
        occupied = archive.exists() or archive.is_symlink()
        if occupied and not replace_archive:
            raise FirmanderError("ARCHIVE_EXISTS", f"Previous archive exists: {archive}. Explicit confirmation required to replace it.", 4)
        if occupied and (not archive.is_dir() or archive.is_symlink()):
            raise FirmanderError("ARCHIVE_INVALID", f"Refusing to replace non-directory or symlink: {archive}", 4)

        staged = None
        moved = False
        try:
            if occupied:
                staged = archive.with_name(f".{archive.name}.previous-{uuid4().hex}")
                archive.rename(staged)
            root.rename(archive)
            moved = True
            sync_directory(root.parent)
            del cfg["companies"][company_id]
            cfg["archived_companies"][company_id] = str(archive)
            if cfg.get("default_company") == company_id:
                cfg["default_company"] = None
            write_yaml(config_path(), cfg)
        except BaseException:
            # If the registry update fails, recover the original profile and archive.
            if moved:
                archive.rename(root)
            if staged is not None:
                staged.rename(archive)
            raise
        if staged is not None:
            try:
                shutil.rmtree(staged)
            except OSError as exc:
                raise FirmanderError("ARCHIVE_CLEANUP_FAILED", f"Company archived at {archive}; old archive retained at {staged}: {exc}", 5) from exc
        return archive


def restore_archived_company(company_id: str, root: Path) -> Path:
    """Restore /path/sro.del -> /path/sro without losing files or changing ids."""
    from .validation import validate_id
    from .company import company_doc

    validate_id(company_id)
    root = root.expanduser().resolve()
    archive = deleted_data_dir(root)
    with locked(registry_lock()):
        if root.exists() or root.is_symlink():
            raise FirmanderError("COMPANY_DIR_EXISTS", f"Cannot restore over existing path: {root}", 4)
        if not archive.is_dir() or archive.is_symlink():
            raise FirmanderError("ARCHIVE_NOT_FOUND", f"Archived company not found at {archive}", 4)
        details = company_doc(archive)
        if details["company"]["id"] != company_id:
            raise FirmanderError("COMPANY_ID_MISMATCH", f"Archive at {archive} belongs to {details['company']['id']}", 4)
        cfg = load_registry()
        conflict = find_duplicate_company(cfg, company_id, root, details)
        if conflict:
            raise FirmanderError("COMPANY_EXISTS", f"Already registered as {conflict[0]} ({conflict[1]})", 4)
        if _registered_under(archive, cfg, company_id):
            raise FirmanderError("COMPANY_DIR_IN_USE", "Archive is registered under another company", 4)
        archive.rename(root)
        try:
            sync_directory(root.parent)
            cfg["companies"][company_id] = {"data_dir": str(root)}
            cfg["archived_companies"].pop(company_id, None)
            write_yaml(config_path(), cfg)
        except BaseException:
            root.rename(archive)
            raise
        return root


def unregister_company(company_id: str) -> Path:
    """Remove the registry alias WITHOUT deleting user documents."""
    with locked(registry_lock()):
        cfg = load_registry()
        entry = cfg["companies"].get(company_id)
        if entry is None:
            raise FirmanderError("UNKNOWN_COMPANY", f"Unknown company: {company_id}", 2)
        root = Path(entry["data_dir"]).expanduser().resolve()
        del cfg["companies"][company_id]
        if cfg.get("default_company") == company_id:
            cfg["default_company"] = None
        write_yaml(config_path(), cfg)
        return root

def register_company(company_id: str, root: Path, details: dict[str, Any]) -> None:
    from .validation import validate_id

    validate_id(company_id)
    root = root.expanduser().resolve()
    with locked(registry_lock()):
        cfg = load_registry()
        conflict = find_duplicate_company(cfg, company_id, root, details)
        if conflict:
            alias, reason = conflict
            raise FirmanderError("COMPANY_EXISTS", f"Company already exists as '{alias}' (matched {reason}). Use 'firmander --company {alias} company edit' or 'firmander company remove {alias}' to unregister without deleting documents.", 4)
        from .company import initialize_company

        initialize_company(root, details)
        cfg["companies"][company_id] = {"data_dir": str(root)}
        write_yaml(config_path(), cfg)


def attach_company(company_id: str, root: Path) -> None:
    """Register an existing, portable data directory without touching its documents."""
    from .validation import validate_id
    from .company import company_doc

    validate_id(company_id)
    root = root.expanduser().resolve()
    # Do not create a missing directory during attachment.
    details = company_doc(root)
    existing_id = details["company"]["id"]
    if existing_id != company_id:
        raise FirmanderError(
            "COMPANY_ID_MISMATCH",
            f"Data at {root} belongs to '{existing_id}', not '{company_id}'", 4
        )
    with locked(registry_lock()):
        cfg = load_registry()
        conflict = find_duplicate_company(cfg, company_id, root, details)
        if conflict:
            alias, reason = conflict
            raise FirmanderError("COMPANY_EXISTS", f"Already registered as '{alias}' ({reason})", 4)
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
        # Explicit --company always wins. A saved default wins over the
        # one-company convenience fallback. Do not persist an implicit choice:
        # adding a second company then requires deliberate selection.
        selected = company if company is not None else cfg.get("default_company")
        if selected is None and len(cfg["companies"]) == 1:
            selected = next(iter(cfg["companies"]))
        if not selected:
            aliases = ", ".join(sorted(cfg["companies"])) or "(none)"
            raise FirmanderError(
                "COMPANY_REQUIRED",
                f"No company selected. Use 'firmander company select' or "
                f"--company <id>. Available: {aliases}",
            )
        item = cfg["companies"].get(selected)
        if item is None or not isinstance(item, dict) or "data_dir" not in item:
            raise FirmanderError("UNKNOWN_COMPANY", f"Unknown company: {selected}")
        root = Path(item["data_dir"]).expanduser().resolve()
    if not (root / "company.yaml").is_file():
        raise FirmanderError("COMPANY_DATA_MISSING", f"No company.yaml at {root}", 5)
    return root
