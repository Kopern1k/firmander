"""Narrow invoice v1 model: domestic EUR drafts only; no Peppol claims."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re
from typing import Literal

from pydantic import Field, field_validator, model_validator

from .models import StrictModel
from .customers import normalize_customer_id
from .validation import date_iso

_CENT = Decimal("0.01")
_DEC = re.compile(r"^(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,4})?$")


def decimal_text(raw: object, name: str, *, allow_zero: bool = True, max_scale: int = 4) -> str:
    """Reject binary floats, NaN, exponents and accidental 1000x conversions."""
    if isinstance(raw, bool) or isinstance(raw, float):
        raise ValueError(f"{name}: use a quoted decimal string, not a floating point number")
    if isinstance(raw, (int, Decimal)):
        raw = str(raw)
    if not isinstance(raw, str) or not _DEC.fullmatch(raw):
        raise ValueError(f"{name}: expected a nonnegative decimal string (up to 4 places)")
    try:
        number = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError(f"{name}: invalid decimal") from exc
    if not allow_zero and number == 0:
        raise ValueError(f"{name}: value must be positive")
    if -number.as_tuple().exponent > max_scale:
        raise ValueError(f"{name}: too many decimal places")
    return format(number, "f")


class InvoiceLine(StrictModel):
    description: str = Field(min_length=1, max_length=500)
    quantity: str
    unit: str = Field(default="pcs", min_length=1, max_length=20)
    unit_price: str
    vat_rate: str

    @field_validator("quantity", mode="before")
    @classmethod
    def parse_quantity(cls, value: object) -> str:
        return decimal_text(value, "quantity", allow_zero=False)

    @field_validator("unit_price", mode="before")
    @classmethod
    def parse_price(cls, value: object) -> str:
        return decimal_text(value, "unit_price")

    @field_validator("vat_rate", mode="before")
    @classmethod
    def parse_vat(cls, value: object) -> str:
        text = decimal_text(value, "vat_rate", max_scale=2)
        if Decimal(text) > 100:
            raise ValueError("VAT rate must be between 0 and 100")
        return text


def iso_dates(value: object) -> str:
    return date_iso(value, "invoice date")


class InvoiceInput(StrictModel):
    schema_version: Literal[1]
    customer_id: str
    issue_date: str
    supply_date: str
    due_date: str
    currency: Literal["EUR"] = "EUR"
    items: list[InvoiceLine] = Field(min_length=1, max_length=1000)
    note: str | None = Field(default=None, max_length=2000)
    # Human-readable payment details. Absence of a VS means "derive from the
    # invoice number where possible"; it is not a floating point number.
    payment_method: Literal['bank_transfer', 'cash'] = 'bank_transfer'
    variable_symbol: str | None = None
    # Human who prepared the invoice. Optional, PDF-only; not an EN 16931
    # mandated signatory and not part of the seller's legal identity.
    issued_by: str | None = Field(default=None, max_length=120)

    @field_validator('issued_by')
    @classmethod
    def valid_issued_by(cls, value: str | None) -> str | None:
        if value is None:
            return None
        clean = value.strip()
        if any(ord(char) < 32 for char in clean):
            raise ValueError("Issued-by name must not contain control characters")
        return clean or None

    @field_validator('variable_symbol')
    @classmethod
    def valid_variable_symbol(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not re.fullmatch(r'[0-9]{1,10}', value):
            raise ValueError('Variable symbol must contain 1–10 digits')
        return value

    @field_validator("customer_id")
    @classmethod
    def customer_slug(cls, value: str) -> str:
        return normalize_customer_id(value)

    @field_validator("issue_date", "supply_date", "due_date", mode="before")
    @classmethod
    def valid_iso_date(cls, value: object) -> str:
        return iso_dates(value)

    @model_validator(mode="after")
    def chronology(self) -> "InvoiceInput":
        if self.due_date < self.issue_date:
            raise ValueError("INVOICE_DATE_INVALID: due_date precedes issue_date")
        return self


class InvoiceDraft(InvoiceInput):
    document_type: Literal["invoice"] = "invoice"
    status: Literal["draft"] = "draft"
    invoice_number: str
    year: int = Field(ge=2000, le=2999)
    sequence: int = Field(ge=1)
    number_format: str


def calculate(invoice: InvoiceInput) -> dict:
    """Line net rounding then VAT per rate group, all base-10; no tax classification."""
    net_per_rate: dict[str, Decimal] = {}
    lines = []
    for line in invoice.items:
        net = (Decimal(line.quantity) * Decimal(line.unit_price)).quantize(_CENT, rounding=ROUND_HALF_UP)
        key = str(Decimal(line.vat_rate).normalize())
        net_per_rate[key] = net_per_rate.get(key, Decimal("0")) + net
        lines.append({**line.model_dump(), "net": f"{net:.2f}"})
    tax_breakdown = []
    total_net = Decimal("0")
    total_vat = Decimal("0")
    for rate in sorted(net_per_rate, key=Decimal):
        net = net_per_rate[rate]
        vat = (net * Decimal(rate) / Decimal("100")).quantize(_CENT, rounding=ROUND_HALF_UP)
        total_net += net
        total_vat += vat
        tax_breakdown.append({"vat_rate": rate, "net": f"{net:.2f}", "vat": f"{vat:.2f}"})
    grand = total_net + total_vat
    if grand > Decimal("999999999.99"):
        raise ValueError("INVOICE_TOTAL_INVALID: total exceeds limit")
    return {
        "items": lines,
        "tax_breakdown": tax_breakdown,
        "net_total": f"{total_net:.2f}",
        "vat_total": f"{total_vat:.2f}",
        "total": f"{grand:.2f}",
        "currency": invoice.currency,
    }
