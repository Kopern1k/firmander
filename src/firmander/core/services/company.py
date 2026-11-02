"""Company creation via the same validated model for CLI, YAML and JSON."""

from pathlib import Path
from typing import Any

from firmander.core.config import register_company
from firmander.core.errors import FirmanderError
from firmander.core.contact import normalize_document_contact
from firmander.core.validation import check_company


def create_company(company_id: str, root: Path, data: dict[str, Any]) -> Path:
    check_company(data)
    normalize_document_contact(data)
    doc_id = data["company"]["id"]
    if doc_id != company_id:
        raise FirmanderError("COMPANY_ID_MISMATCH",
                            f"--company '{company_id}' differs from company.id '{doc_id}'", 3)
    root = root.expanduser().resolve()
    register_company(company_id, root, data)
    return root
