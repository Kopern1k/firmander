"""Contacts and portable business registry entries are optional, but validated."""

from __future__ import annotations

import json

import pytest

from conftest import make_company
from firmander.cli.main import app
from firmander.core.contact import validate_email, validate_phone
from firmander.core.errors import FirmanderError
from firmander.core.storage import read_yaml
from firmander.core.validation import check_company, check_customer


def test_phone_normalizes_international_and_rejects_local_numbers():
    assert validate_phone("+421 903 123 456") == "+421903123456"
    assert validate_phone("+49 (30) 1234-567") == "+49301234567"
    assert validate_phone(None) is None
    for value in ("0903 123 456", "00421903123456", "+012345678", "+123", "+1234567890123456", "+421abc123"):
        with pytest.raises(FirmanderError) as error:
            validate_phone(value)
        assert error.value.code == "PHONE_INVALID"


def test_email_validated_and_optional():
    assert validate_email("Finance+test@EXAMPLE.SK") == "Finance+test@example.sk"
    assert validate_email(None) is None
    for value in ("no-at-sign", "foo@", "foo @example.com", "x@-example.com", "x@example", "a..b@example.com"):
        with pytest.raises(FirmanderError) as error:
            validate_email(value)
        assert error.value.code == "EMAIL_INVALID"


def company_record(country="SK"):
    return {
        "schema_version": 1,
        "company": {
            "id": "test_sro", "name": "Example s.r.o.", "country": country,
            "tax": {"vat_payer": False},
            "address": {"country": country},
            "contact": {"phone": "+421 903 123 456", "email": "office@EXAMPLE.SK"},
            "registration": {
                "register_name": "Obchodný register" if country == "SK" else "Handelsregister",
                "authority": "Mestský súd Bratislava III" if country == "SK" else "Amtsgericht Berlin",
                "section": "Sro" if country == "SK" else "HRB",
                "entry_number": "92619/B" if country == "SK" else "123456 B",
            },
        },
        "invoicing": {"display_contact": True, "display_registration": True},
    }


def test_company_registration_accepts_sk_and_de_structure():
    for country in ("SK", "DE"):
        assert check_company(company_record(country))  # unrelated incomplete-address warnings


def test_company_rejects_invalid_contact_values():
    doc = company_record()
    doc["company"]["contact"]["phone"] = "0903123456"
    with pytest.raises(FirmanderError) as error:
        check_company(doc)
    assert error.value.code == "PHONE_INVALID"
    doc["company"]["contact"]["phone"] = "+421903123456"
    doc["company"]["contact"]["email"] = "not an email"
    with pytest.raises(FirmanderError) as error:
        check_company(doc)
    assert error.value.code == "EMAIL_INVALID"


def test_company_import_normalizes_contact_and_keeps_registration(runner, sandbox):
    doc = company_record()
    source = sandbox / "company.json"
    source.write_text(json.dumps(doc), encoding="utf-8")
    result = runner.invoke(app, ["init", "--company", "test_sro", "--from", str(source)])
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    saved = read_yaml(sandbox / "xdg-data" / "firmander" / "test_sro" / "company.yaml")
    assert saved["company"]["contact"] == {"phone": "+421903123456", "email": "office@example.sk"}
    assert saved["company"]["registration"]["entry_number"] == "92619/B"
    assert saved["invoicing"]["display_contact"] is True
    assert saved["invoicing"]["display_registration"] is True


def test_customer_import_has_same_phone_email_validation(runner, sandbox):
    root = make_company(runner, sandbox)
    data = {"schema_version": 1, "id": "client", "name": "Client GmbH",
            "address": {"country": "DE"},
            "contact": {"phone": "+49 30 123456", "email": "help@CLIENT.DE"}}
    path = sandbox / "customer.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    result = runner.invoke(app, ["--company", "sro", "customer", "add", "--from", str(path)])
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    saved = read_yaml(root / "customers" / "client.yaml")
    assert saved["contact"] == {"phone": "+4930123456", "email": "help@client.de"}
    data["contact"]["phone"] = "030123456"
    path.write_text(json.dumps({**data, "id": "invalid"}), encoding="utf-8")
    result = runner.invoke(app, ["--company", "sro", "customer", "add", "--from", str(path)])
    assert result.exit_code != 0
    assert getattr(result.exception, "code", None) == "PHONE_INVALID"
    assert not (root / "customers" / "invalid.yaml").exists()


def test_backward_compatible_without_contact_and_registration(runner, sandbox):
    root = make_company(runner, sandbox)
    assert check_company(read_yaml(root / "company.yaml"))  # old profiles valid
    assert read_yaml(root / "company.yaml")["company"]["contact"] is None
    check_customer({"schema_version": 1, "id": "legacy", "name": "Old", "address": {"country": "SK"}})


def test_interactive_company_reasks_phone_and_preserves_register(runner, sandbox):
    answers = "\n".join([
        "SK", "Test s.r.o.", "", "", "", "", "", "", "", "n",
        "0903 123 456", "+421 903 123 456",
        "bad-address", "info@example.sk",
        "", "Mestský súd Bratislava III", "Sro", "92619/B",
    ]) + "\n"
    result = runner.invoke(app, ["--lang", "sk", "init", "--company", "test_sro"], input=answers)
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    assert "PHONE_INVALID" in result.output and "EMAIL_INVALID" in result.output
    assert "Registrový súd" in result.output and "Telefón" in result.output
    saved = read_yaml(sandbox / "xdg-data" / "firmander" / "test_sro" / "company.yaml")
    assert saved["company"]["contact"]["phone"] == "+421903123456"
    assert saved["company"]["registration"] == {
        "register_name": "Obchodný register",
        "authority": "Mestský súd Bratislava III",
        "section": "Sro", "entry_number": "92619/B",
    }


def test_interactive_customer_can_add_contact(runner, sandbox):
    root = make_company(runner, sandbox)
    answers = "\n".join([
        "DE", "Client GmbH", "", "", "", "", "", "",
        "+49 30 123456", "office@example.de",
    ]) + "\n"
    result = runner.invoke(app, ["--company", "sro", "customer", "add"], input=answers)
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    saved = read_yaml(root / "customers" / "client-gmbh.yaml")
    assert saved["contact"] == {"phone": "+4930123456", "email": "office@example.de"}


def test_interactive_de_register_uses_hrb_labels(runner, sandbox):
    answers = "\n".join([
        "DE", "Example GmbH", "", "", "", "", "", "", "", "n",
        "", "",  # phone and email
        "", "Amtsgericht Berlin", "HRB", "123456 B",
    ]) + "\n"
    result = runner.invoke(app, ["--lang", "en", "init", "--company", "gmbh"], input=answers)
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    assert "Register type (HRB/HRA)" in result.output
    doc = read_yaml(sandbox / "xdg-data" / "firmander" / "gmbh" / "company.yaml")
    assert doc["company"]["registration"] == {
        "register_name": "Handelsregister", "authority": "Amtsgericht Berlin",
        "section": "HRB", "entry_number": "123456 B",
    }
