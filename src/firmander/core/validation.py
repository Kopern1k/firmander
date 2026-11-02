"""Version-one structural validation. NOT tax/legal certification."""

from __future__ import annotations

from datetime import date, datetime
import re
from typing import Any

from .errors import FirmanderError

_IDENT = re.compile(r"^[a-z][a-z0-9_-]{1,63}$")
_COUNTRY = re.compile(r"^[A-Z]{2}$")
_BIC = re.compile(r"^[A-Z]{6}[A-Z0-9]{2}(?:[A-Z0-9]{3})?$")


def validate_id(value: str) -> None:
    if not _IDENT.fullmatch(value):
        raise FirmanderError(
            "INVALID_ID", "ID must be 2–64 chars: lowercase a-z, digits, '_' or '-'", 3
        )


def date_iso(value: Any, field: str) -> str:
    # PyYAML SafeLoader automatically parses unquoted YYYY-MM-DD into date.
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


def check_company(doc: dict[str, Any]) -> list[str]:
    if doc.get("schema_version") != 1 or not isinstance(doc.get("company"), dict):
        raise FirmanderError("COMPANY_SCHEMA_INVALID", "Expected schema_version: 1 and company", 3)
    company = doc["company"]
    validate_id(str(company.get("id", "")))
    if not isinstance(company.get("name"), str) or not company["name"].strip():
        raise FirmanderError("COMPANY_NAME_REQUIRED", "Company name is required", 3)
    if not _COUNTRY.fullmatch(str(company.get("country", ""))):
        raise FirmanderError("COUNTRY_INVALID", "Country must be ISO alpha-2 (e.g. SK)", 3)
    warnings = []
    tax = company.get("tax", {})
    if not isinstance(tax, dict) or not isinstance(tax.get("vat_payer"), bool):
        raise FirmanderError("VAT_STATUS_INVALID", "company.tax.vat_payer must be true or false", 3)
    accounts = company.get("bank_accounts", [])
    if not isinstance(accounts, list):
        raise FirmanderError("BANK_ACCOUNTS_INVALID", "company.bank_accounts must be a list", 3)
    account_ids = set()
    for account in accounts:
        if not isinstance(account, dict):
            raise FirmanderError("BANK_ACCOUNT_INVALID", "Bank account must be a mapping", 3)
        account_id = account.get("id")
        if not isinstance(account_id, str) or not account_id.strip() or account_id in account_ids:
            raise FirmanderError("BANK_ACCOUNT_INVALID", "Bank account IDs must be unique", 3)
        account_ids.add(account_id)
        iban = account.get("iban")
        bic = account.get("bic")
        if bic is not None:
            if not isinstance(bic, str) or not _BIC.fullmatch(bic):
                raise FirmanderError("BIC_INVALID", "BIC must be 8 or 11 uppercase characters (ISO 9362)", 3)
            if not iban:
                raise FirmanderError("BANK_IBAN_REQUIRED", "BIC requires a bank account IBAN", 3)
    address = company.get("address")
    if not isinstance(address, dict) or not all(
        str(address.get(field) or "").strip() for field in ("street", "city", "postal_code")
    ):
        warnings.append("Company postal address is incomplete")
    ids = company.get("identifiers")
    if not isinstance(ids, dict):
        raise FirmanderError("IDENTIFIERS_INVALID", "company.identifiers must be a mapping", 3)
    for field in ("company_id", "tax_id", "vat_id"):
        if ids.get(field) is not None and not isinstance(ids[field], str):
            raise FirmanderError("IDENTIFIERS_INVALID", f"company.identifiers.{field} must be a string", 3)
    if not ids.get("company_id"):
        warnings.append("Company identification number is missing")
    if tax["vat_payer"] and not ids.get("vat_id"):
        warnings.append("VAT payer is enabled but VAT ID is missing")
    return warnings


def check_customer(doc: dict[str, Any]) -> list[str]:
    if doc.get("schema_version") != 1:
        raise FirmanderError("CUSTOMER_SCHEMA_INVALID", "Expected schema_version: 1", 3)
    validate_id(str(doc.get("id", "")))
    if not isinstance(doc.get("name"), str) or not doc["name"].strip():
        raise FirmanderError("CUSTOMER_NAME_REQUIRED", "Customer name is required", 3)
    address = doc.get("address", {})
    if not isinstance(address, dict) or not _COUNTRY.fullmatch(str(address.get("country", ""))):
        raise FirmanderError("COUNTRY_INVALID", "Customer country must be ISO alpha-2", 3)
    return []
