"""Offline identifier checks. A passing check NEVER proves registration or ownership.

Use these functions in interactive prompts and Pydantic to keep the same rules.
Codes are stable machine-readable diagnostics; messages are English and translatable.
"""

from __future__ import annotations

import re

from .errors import FirmanderError


IBAN_LENGTHS = {
    "AT": 20, "BE": 16, "BG": 22, "CH": 21, "CY": 28,
    "CZ": 24, "DE": 22, "DK": 18, "EE": 20, "ES": 24,
    "FI": 18, "FR": 27, "GB": 22, "GR": 27, "HR": 21,
    "HU": 28, "IE": 22, "IS": 26, "IT": 27, "LI": 21,
    "LT": 20, "LU": 20, "LV": 21, "MT": 31, "NL": 18,
    "NO": 15, "PL": 28, "PT": 25, "RO": 24, "SE": 24,
    "SI": 19, "SK": 24,
}


def _error(code: str, message: str) -> None:
    raise FirmanderError(code, message, 3)


def validate_ico(value: str | None, country: str) -> str | None:
    if value is None or value == "":
        return None
    if country != "SK":
        return value
    if not re.fullmatch(r"[0-9]{8}", value):
        _error("ICO_INVALID", "Slovak IČO must contain exactly 8 digits")
    # Weighted modulo 11 check (typo detection). Rare legacy exceptions may
    # require a documented override in a future release.
    total = sum(int(char) * weight for char, weight in zip(value[:7], (8, 7, 6, 5, 4, 3, 2)))
    remainder = total % 11
    expected = (11 - remainder) % 10
    if int(value[-1]) != expected:
        _error("ICO_INVALID", "Slovak IČO has an invalid check digit")
    return value


def validate_dic(value: str | None, country: str) -> str | None:
    if value is None or value == "":
        return None
    if country == "SK" and not re.fullmatch(r"[0-9]{10}", value):
        _error("DIC_INVALID", "Slovak DIČ must contain exactly 10 digits")
    return value


def validate_vat_id(value: str | None, country: str) -> str | None:
    if value is None or value == "":
        return None
    value = value.strip().upper()
    if country == "SK" and not re.fullmatch(r"SK[0-9]{10}", value):
        _error("VAT_ID_INVALID", "Slovak IČ DPH must have form SK + 10 digits")
    return value


def validate_postal_code(value: str | None, country: str) -> str | None:
    if value is None or value == "":
        return None
    if country == "SK" and not re.fullmatch(r"\d{3} ?\d{2}", value):
        _error("POSTAL_CODE_INVALID", "Slovak postal code must contain 5 digits (e.g. 81108)")
    return value


def validate_iban(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    normalized = re.sub(r"\s+", "", value).upper()
    if not re.fullmatch(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}", normalized):
        _error("IBAN_INVALID", "IBAN must contain a country code, check digits and account number")
    expected = IBAN_LENGTHS.get(normalized[:2])
    if expected is not None and len(normalized) != expected:
        _error("IBAN_INVALID", f"{normalized[:2]} IBAN must have {expected} characters")
    # ISO 13616 (ISO 7064 MOD 97-10), using incremental computation.
    rearranged = normalized[4:] + normalized[:4]
    remainder = 0
    for char in rearranged:
        digits = char if char.isdigit() else str(ord(char) - ord("A") + 10)
        for digit in digits:
            remainder = (remainder * 10 + int(digit)) % 97
    if remainder != 1:
        _error("IBAN_INVALID", "IBAN check digits are invalid (MOD 97)")
    if normalized[:2] == "SK" and not normalized[4:].isdigit():
        _error("IBAN_INVALID", "Slovak IBAN bank/account section must contain digits")
    return normalized


def validate_bic(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    normalized = value.strip().upper()
    if not re.fullmatch(r"[A-Z]{6}[A-Z0-9]{2}(?:[A-Z0-9]{3})?", normalized):
        _error("BIC_INVALID", "BIC/SWIFT must contain 8 or 11 valid characters")
    return normalized
