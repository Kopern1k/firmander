"""Shared Pydantic schema validation. NOT tax/legal/IBAN registration verification."""

from __future__ import annotations

from datetime import date, datetime
import re
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from .errors import FirmanderError
from .models import CompanyDocument, CustomerDocument

T = TypeVar("T", bound=BaseModel)
_IDENT = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")


def validate_id(value: str) -> None:
    if not _IDENT.fullmatch(value):
        raise FirmanderError(
            "INVALID_ID", "ID must be 2–64 chars: lowercase a-z, digits, '_' or '-'", 3
        )


def date_iso(value: Any, field: str) -> str:
    if isinstance(value, datetime):
        raise FirmanderError("INVALID_DATE", f"{field} must be YYYY-MM-DD", 3)
    if isinstance(value, date):
        return value.isoformat()
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise FirmanderError("INVALID_DATE", f"{field} must be YYYY-MM-DD", 3)
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise FirmanderError("INVALID_DATE", f"Invalid date in {field}", 3) from exc
    return value


def _model(doc: dict[str, Any], cls: type[T], code: str) -> T:
    try:
        return cls.model_validate(doc)
    except ValidationError as exc:
        error = exc.errors()[0]
        location = ".".join(str(piece) for piece in error["loc"]) or "root"
        message = str(error["msg"])
        for special in ("BIC_INVALID", "IBAN_INVALID", "ICO_INVALID", "DIC_INVALID",
                        "VAT_ID_INVALID", "POSTAL_CODE_INVALID",
                        "BANK_IBAN_REQUIRED", "BANK_ACCOUNT_INVALID",
                        "PHONE_INVALID", "EMAIL_INVALID"):
            if special in message:
                raise FirmanderError(special, f"{location}: {message}", 3) from exc
        raise FirmanderError(code, f"{location}: {message}", 3) from exc


def check_company(doc: dict[str, Any]) -> list[str]:
    value = _model(doc, CompanyDocument, "COMPANY_SCHEMA_INVALID")
    warnings: list[str] = []
    if not all(
        str(getattr(value.company.address, field) or "").strip()
        for field in ("street", "city", "postal_code")
    ):
        warnings.append("Company postal address is incomplete")
    if not value.company.identifiers.company_id:
        warnings.append("Company identification number is missing")
    if value.company.tax.vat_payer and not value.company.identifiers.vat_id:
        warnings.append("VAT payer is enabled but VAT ID is missing")
    return warnings


def check_customer(doc: dict[str, Any]) -> list[str]:
    _model(doc, CustomerDocument, "CUSTOMER_SCHEMA_INVALID")
    return []
