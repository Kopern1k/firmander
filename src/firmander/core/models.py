"""Shared strictly typed on-disk models for company and customer documents (schema v1)."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .identifiers import (
    validate_bic, validate_dic, validate_iban, validate_ico,
    validate_postal_code, validate_vat_id,
)
from .errors import FirmanderError
from .contact import validate_phone, validate_email


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


Slug = str


def _slug(value: str) -> str:
    if not re.fullmatch(r"[a-z][a-z0-9_-]{1,63}", value):
        raise ValueError("ID must be 2–64 lowercase characters, digits, '_' or '-'")
    return value


def _country(value: str) -> str:
    if not re.fullmatch(r"[A-Z]{2}", value):
        raise ValueError("Country must be uppercase ISO alpha-2 (e.g. SK)")
    return value


def _currency(value: str) -> str:
    if not re.fullmatch(r"[A-Z]{3}", value):
        raise ValueError("Currency must be uppercase ISO 4217 code (e.g. EUR)")
    return value


class Address(StrictModel):
    street: str | None = None
    city: str | None = None
    postal_code: str | None = None
    country: str

    @field_validator("country")
    @classmethod
    def valid_country(cls, value: str) -> str:
        return _country(value)

    @model_validator(mode="after")
    def country_postcode(self) -> "Address":
        try:
            self.postal_code = validate_postal_code(self.postal_code, self.country)
        except FirmanderError as exc:
            raise ValueError(f"{exc.code}: {exc}") from exc
        return self


class CompanyIdentifiers(StrictModel):
    company_id: str | None = None
    tax_id: str | None = None
    vat_id: str | None = None


class CustomerIdentifiers(StrictModel):
    company_id: str | None = None
    tax_id: str | None = None
    vat_id: str | None = None


class Contact(StrictModel):
    phone: str | None = None
    email: str | None = None

    @field_validator("phone")
    @classmethod
    def valid_phone(cls, value: str | None) -> str | None:
        try:
            return validate_phone(value)
        except FirmanderError as exc:
            raise ValueError(f"{exc.code}: {exc}") from exc

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str | None) -> str | None:
        try:
            return validate_email(value)
        except FirmanderError as exc:
            raise ValueError(f"{exc.code}: {exc}") from exc


class Registration(StrictModel):
    # Neutral names: SK's 'Sro / 92619/B' is not Germany's 'HRB 12345'.
    register_name: str | None = None
    authority: str | None = None
    section: str | None = None
    entry_number: str | None = None
    representatives: list[str] = Field(default_factory=list)


class TaxSettings(StrictModel):
    vat_payer: bool


class BankAccount(StrictModel):
    id: Slug
    currency: str = "EUR"
    iban: str
    bic: str | None = None

    @field_validator("id")
    @classmethod
    def valid_id(cls, value: str) -> str:
        return _slug(value)

    @field_validator("currency")
    @classmethod
    def valid_currency(cls, value: str) -> str:
        return _currency(value)

    @field_validator("bic")
    @classmethod
    def valid_bic(cls, value: str | None) -> str | None:
        try:
            return validate_bic(value)
        except FirmanderError as exc:
            raise ValueError(f"{exc.code}: {exc}") from exc

    @field_validator("iban")
    @classmethod
    def valid_iban(cls, value: str) -> str:
        try:
            return validate_iban(value) or ""
        except FirmanderError as exc:
            raise ValueError(f"{exc.code}: {exc}") from exc

    @model_validator(mode="after")
    def bic_with_iban(self) -> "BankAccount":
        if self.bic and not self.iban.strip():
            raise ValueError("BANK_IBAN_REQUIRED: BIC requires an IBAN")
        return self


class NumberingYear(StrictModel):
    format: str | None = None
    first_number: int | None = Field(default=None, ge=1, le=999_999_999)


class Numbering(StrictModel):
    format: str = "FV-{YYYY}-{NNNN}"
    reset: Literal["yearly", "never"] = "yearly"
    years: dict[str, NumberingYear] = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid_series(self) -> "Numbering":
        from .numbering import validate_number_format
        validate_number_format(self.format)
        for year, config in self.years.items():
            if not re.fullmatch(r"[12][0-9]{3}", year):
                raise ValueError("NUMBER_YEAR_INVALID: use quoted 4-digit year keys")
            if config.format is not None:
                validate_number_format(config.format)
        return self


class InvoicingSettings(StrictModel):
    currency: str = "EUR"
    language: str = "sk"
    due_days: int = Field(default=14, ge=0)
    numbering: Numbering = Field(default_factory=Numbering)
    display_contact: bool = True
    display_registration: bool = True
    # Default human author shown on the PDF; not the legal supplier identity.
    issued_by: str | None = Field(default=None, max_length=120)

    @field_validator("issued_by")
    @classmethod
    def valid_issued_by(cls, value: str | None) -> str | None:
        if value is None:
            return None
        clean = value.strip()
        if any(ord(char) < 32 for char in clean):
            raise ValueError("Issued-by name must not contain control characters")
        return clean or None

    @field_validator("currency")
    @classmethod
    def valid_currency(cls, value: str) -> str:
        return _currency(value)


class Company(StrictModel):
    id: Slug
    name: str = Field(min_length=1)
    country: str
    legal_form: str = "sro"
    identifiers: CompanyIdentifiers = Field(default_factory=CompanyIdentifiers)
    tax: TaxSettings
    address: Address
    bank_accounts: list[BankAccount] = Field(default_factory=list)
    contact: Contact | None = None
    registration: Registration | None = None

    @field_validator("id")
    @classmethod
    def valid_id(cls, value: str) -> str:
        return _slug(value)

    @field_validator("name")
    @classmethod
    def nonempty_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Company name is required")
        return value

    @field_validator("country")
    @classmethod
    def valid_country(cls, value: str) -> str:
        return _country(value)

    @model_validator(mode="after")
    def country_identifiers(self) -> "Company":
        try:
            self.identifiers.company_id = validate_ico(self.identifiers.company_id, self.country)
            self.identifiers.tax_id = validate_dic(self.identifiers.tax_id, self.country)
            self.identifiers.vat_id = validate_vat_id(self.identifiers.vat_id, self.country)
        except FirmanderError as exc:
            raise ValueError(f"{exc.code}: {exc}") from exc
        return self

    @model_validator(mode="after")
    def unique_bank_accounts(self) -> "Company":
        ids = [account.id for account in self.bank_accounts]
        if len(ids) != len(set(ids)):
            raise ValueError("BANK_ACCOUNT_INVALID: Bank account IDs must be unique")
        return self


class ServiceCatalogSettings(StrictModel):
    sort: Literal["created", "name"] = "created"


class CompanyDocument(StrictModel):
    schema_version: Literal[1]
    company: Company
    invoicing: InvoicingSettings = Field(default_factory=InvoicingSettings)
    services: ServiceCatalogSettings = Field(default_factory=ServiceCatalogSettings)


class CustomerDefaults(StrictModel):
    currency: str = "EUR"
    language: str = "sk"
    due_days: int = Field(default=14, ge=0)

    @field_validator("currency")
    @classmethod
    def valid_currency(cls, value: str) -> str:
        return _currency(value)


class CustomerDocument(StrictModel):
    schema_version: Literal[1]
    id: Slug
    name: str = Field(min_length=1)
    address: Address
    identifiers: CustomerIdentifiers = Field(default_factory=CustomerIdentifiers)
    defaults: CustomerDefaults = Field(default_factory=CustomerDefaults)
    contact: Contact | None = None

    @field_validator("id")
    @classmethod
    def valid_id(cls, value: str) -> str:
        return _slug(value)

    @field_validator("name")
    @classmethod
    def nonempty_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Customer name is required")
        return value

    @model_validator(mode="after")
    def country_identifiers(self) -> "CustomerDocument":
        # Customer jurisdiction is independent of the issuer's jurisdiction.
        # Run exactly the same country-aware checks for CLI, YAML and JSON.
        country = self.address.country
        try:
            self.identifiers.company_id = validate_ico(self.identifiers.company_id, country)
            self.identifiers.tax_id = validate_dic(self.identifiers.tax_id, country)
            self.identifiers.vat_id = validate_vat_id(self.identifiers.vat_id, country)
        except FirmanderError as exc:
            raise ValueError(f"{exc.code}: {exc}") from exc
        return self
