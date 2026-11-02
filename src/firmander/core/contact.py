"""Portable, offline validation of contact details.

Telephone values must contain an international '+' prefix. We normalize to the
E.164 storage representation. This checks syntax and length, NOT whether the
number is assigned or follows every country's national numbering plan.
"""

from __future__ import annotations

import re

from .errors import FirmanderError


def validate_phone(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not re.fullmatch(r"\+[0-9 ()-]+", value):
        raise FirmanderError(
            "PHONE_INVALID", "Phone number must start with '+' and an international calling code", 3,
        )
    compact = re.sub(r"[ ()-]", "", value)
    if not re.fullmatch(r"\+[1-9][0-9]{6,14}", compact):
        raise FirmanderError("PHONE_INVALID", "International phone number must contain 7–15 digits", 3)
    return compact


def validate_email(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or any(char.isspace() for char in value) or value.count("@") != 1:
        raise FirmanderError("EMAIL_INVALID", "Invalid contact email address", 3)
    local, domain = value.rsplit("@", 1)
    if not 1 <= len(local) <= 64 or local.startswith(".") or local.endswith(".") or ".." in local:
        raise FirmanderError("EMAIL_INVALID", "Invalid contact email address", 3)
    # Common unquoted mailbox syntax. This intentionally does not attempt to
    # validate mailbox existence or the full RFC 5322 grammar.
    if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+", local):
        raise FirmanderError("EMAIL_INVALID", "Invalid contact email address", 3)
    try:
        domain_ascii = domain.encode("idna").decode("ascii").lower()
    except (UnicodeError, ValueError) as exc:
        raise FirmanderError("EMAIL_INVALID", "Invalid contact email address", 3) from exc
    labels = domain_ascii.split(".")
    if (
        len(labels) < 2
        or len(value) > 254
        or len(domain_ascii) > 253
        or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
        or len(labels[-1]) < 2
    ):
        raise FirmanderError("EMAIL_INVALID", "Invalid contact email address", 3)
    return f"{local}@{domain_ascii}"


def normalize_document_contact(data: dict) -> None:
    """Canonicalize contact fields of an already-validated company/customer doc.

    Mutates a document only at the persistence boundary. Unknown keys and bad
    field types are rejected by the caller's Pydantic validation beforehand.
    """
    subject = data.get("company") if "company" in data else data
    if not isinstance(subject, dict) or not isinstance(subject.get("contact"), dict):
        return
    contact = subject["contact"]
    if "phone" in contact:
        contact["phone"] = validate_phone(contact["phone"])
    if "email" in contact:
        contact["email"] = validate_email(contact["email"])
