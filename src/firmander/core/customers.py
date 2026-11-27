"""Human-readable customer IDs and YAML documents in company-local storage."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import re
import unicodedata

from .errors import FirmanderError
from .storage import locked, read_yaml, write_yaml
from .validation import check_customer, validate_id


def normalize_customer_id(value: str) -> str:
    """Normalize typed IDs without silently removing meaningful punctuation.

    `Airvolute SK` -> `airvolute_sk`; invalid input is rejected before any
    other invoice questions. Stored IDs are always canonical. Normalization
    does not collapse customers whose names contain punctuation: those require
    an explicit valid ID or the separate name-to-slug helper.
    """
    if not isinstance(value, str):
        raise FirmanderError("INVALID_ID", "Customer ID must be text", 3)
    normalized = re.sub(r"\s+", "_", value.strip()).lower()
    try:
        validate_id(normalized)
    except FirmanderError as exc:
        raise FirmanderError(
            "INVALID_ID",
            "Customer ID must start with a letter and contain 2–64 characters "
            "(a-z, 0-9, '_' or '-'); uppercase and spaces are normalized automatically",
            3,
        ) from exc
    return normalized


def slugify(name: str) -> str:
    value = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:64]
    if len(value) < 2:
        raise FirmanderError("INVALID_ID", "Please provide --id for this customer name", 3)
    validate_id(value)
    return value


def save_customer(root: Path, doc: dict[str, Any]) -> Path:
    check_customer(doc)
    dest = root / "customers" / f"{doc['id']}.yaml"
    with locked(root / ".firmander" / "lock"):
        write_yaml(dest, doc, create_only=True)
    return dest


def get_customer(root: Path, customer_id: str) -> dict[str, Any]:
    customer_id = normalize_customer_id(customer_id)
    doc = read_yaml(root / "customers" / f"{customer_id}.yaml")
    check_customer(doc)
    if doc["id"] != customer_id:
        raise FirmanderError("CUSTOMER_ID_MISMATCH", "Customer ID differs from filename", 3)
    return doc


def list_customers(root: Path) -> list[dict[str, Any]]:
    result = []
    for path in sorted((root / "customers").glob("*.yaml")):
        item = get_customer(root, path.stem)
        result.append({"id": item["id"], "name": item["name"],
                       "country": item["address"]["country"]})
    return result
