"""Payment presentation helpers for Slovak invoices.

The Slovak domestic variable symbol is numeric and at most ten digits. This
module does not silently truncate or change the invoice number itself.
"""
from __future__ import annotations

import re


def invoice_variable_symbol(invoice_number: str, explicit: str | None = None) -> str | None:
    """Return an explicitly set VS or derive it from an invoice identifier.

    When formatting chars (e.g. 'FA-', '/') are removed the numeric digits
    still represent the invoice number as written. If more than ten digits or
    no digits exist, don't generate an invalid/ambiguous truncated symbol.
    """
    if explicit is not None:
        if not re.fullmatch(r'[0-9]{1,10}', explicit):
            raise ValueError('Variable symbol must contain 1–10 digits')
        return explicit
    digits = ''.join(c for c in invoice_number if c.isascii() and c.isdigit())
    if 1 <= len(digits) <= 10:
        return digits
    return None
