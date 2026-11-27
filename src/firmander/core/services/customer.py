"""Customer creation via the same validated model for CLI, YAML and JSON."""

from pathlib import Path
from typing import Any

from firmander.core.customers import save_customer, normalize_customer_id
from firmander.core.contact import normalize_document_contact
from firmander.core.validation import check_customer


def create_customer(root: Path, data: dict[str, Any]) -> Path:
    # Normalize external JSON/YAML and CLI inputs before schema validation;
    # do not mutate the caller's dictionary.
    if 'id' in data:
        data = {**data, 'id': normalize_customer_id(data['id'])}
    check_customer(data)
    normalize_document_contact(data)
    return save_customer(root, data)
