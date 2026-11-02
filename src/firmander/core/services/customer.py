"""Customer creation via the same validated model for CLI, YAML and JSON."""

from pathlib import Path
from typing import Any

from firmander.core.customers import save_customer
from firmander.core.validation import check_customer


def create_customer(root: Path, data: dict[str, Any]) -> Path:
    check_customer(data)
    return save_customer(root, data)
