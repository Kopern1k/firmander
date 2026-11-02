"""YAML/JSON inputs share the same validators and create only safe, scoped files."""

from __future__ import annotations

import json

import pytest

from firmander.cli.main import app
from firmander.core.config import load_registry
from firmander.core.errors import FirmanderError
from firmander.core.serialization import load_document, parse_document
from firmander.core.storage import read_yaml


def company_data(*, name="Example s.r.o.", company_id="sro", ico="00123455"):
    return {
        "schema_version": 1,
        "company": {
            "id": company_id,
            "name": name,
            "country": "SK",
            "legal_form": "sro",
            "identifiers": {"company_id": ico, "tax_id": "0123456799", "vat_id": "SK0123456799"},
            "tax": {"vat_payer": True},
            "address": {"street": "Hlavná 1", "city": "Trnava", "postal_code": "91701", "country": "SK"},
            "bank_accounts": [{"id": "primary", "currency": "EUR", "iban": "SK6807200002891987426353",
                               "bic": "TATRSKBX"}],
        },
        "invoicing": {"currency": "EUR", "language": "sk", "due_days": 14,
                      "numbering": {"format": "FV-{YYYY}-{NNNN}", "reset": "yearly"}},
    }


def customer_data(*, customer_id="acme"):
    return {
        "schema_version": 1,
        "id": customer_id,
        "name": "ACME GmbH",
        "address": {"street": "Hauptstraße 1", "city": "Berlin", "postal_code": "10115", "country": "DE"},
        "identifiers": {"company_id": None, "vat_id": "DE123456799"},
        "defaults": {"currency": "EUR", "language": "de", "due_days": 30},
    }


@pytest.mark.parametrize("extension", ["yaml", "yml", "json"])
def test_init_from_yaml_json_same_data(runner, sandbox, extension):
    data = company_data()
    config = sandbox / f"company.{extension}"
    if extension == "json":
        config.write_text(json.dumps(data), encoding="utf-8")
    else:
        import yaml
        config.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    result = runner.invoke(app, ["init", "--company", "sro", "--from", str(config),
                                 "--data-dir", str(sandbox / "elsewhere"), "--non-interactive"])
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    assert read_yaml(sandbox / "elsewhere" / "company.yaml") == data
    assert load_registry()["default_company"] is None


def test_init_json_from_stdin_and_customer_json_from_stdin(runner, sandbox):
    data = company_data()
    result = runner.invoke(app, ["init", "--company", "sro", "--from", "-",
                                 "--input-format", "json", "--non-interactive"],
                           input=json.dumps(data))
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    result = runner.invoke(app, ["--company", "sro", "customer", "add", "--from", "-",
                                 "--input-format", "json"], input=json.dumps(customer_data()))
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    root = sandbox / "xdg-data" / "firmander" / "sro"
    doc = read_yaml(root / "customers" / "acme.yaml")
    assert doc["defaults"]["due_days"] == 30
    assert doc["address"]["country"] == "DE"


def test_customer_yaml_missing_id_gets_slug(runner, sandbox):
    cfg = sandbox / "company.json"
    cfg.write_text(json.dumps(company_data()), encoding="utf-8")
    assert runner.invoke(app, ["init", "--company", "sro", "--from", str(cfg)]).exit_code == 0
    customer = customer_data()
    del customer["id"]
    path = sandbox / "customer.json"
    path.write_text(json.dumps(customer), encoding="utf-8")
    result = runner.invoke(app, ["--company", "sro", "customer", "add", "--from", str(path)])
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    root = sandbox / "xdg-data" / "firmander" / "sro"
    assert read_yaml(root / "customers" / "acme-gmbh.yaml")["id"] == "acme-gmbh"


def test_customer_mismatched_id_rejected(runner, sandbox):
    from conftest import make_company
    root = make_company(runner, sandbox)
    path = sandbox / "customer.json"
    path.write_text(json.dumps(customer_data()), encoding="utf-8")
    result = runner.invoke(app, ["--company", "sro", "customer", "add", "--from", str(path),
                                 "--id", "other"])
    assert getattr(result.exception, "code", None) == "CUSTOMER_ID_MISMATCH"
    assert not list((root / "customers").glob("*.yaml"))


def test_company_id_mismatch_is_rejected_without_creating(runner, sandbox):
    path = sandbox / "company.json"
    path.write_text(json.dumps(company_data(company_id="another")), encoding="utf-8")
    result = runner.invoke(app, ["init", "--company", "sro", "--from", str(path)])
    assert getattr(result.exception, "code", None) == "COMPANY_ID_MISMATCH"
    assert load_registry()["companies"] == {}


def test_duplicate_company_ico_even_with_different_import_formats(runner, sandbox):
    a = sandbox / "company.json"
    a.write_text(json.dumps(company_data()), encoding="utf-8")
    assert runner.invoke(app, ["init", "--company", "sro", "--from", str(a)]).exit_code == 0
    data = company_data(company_id="other", name="Different name")
    import yaml
    b = sandbox / "company.yaml"
    b.write_text(yaml.safe_dump(data), encoding="utf-8")
    result = runner.invoke(app, ["init", "--company", "other", "--from", str(b),
                                 "--non-interactive"])
    assert getattr(result.exception, "code", None) == "COMPANY_EXISTS"
    assert set(load_registry()["companies"]) == {"sro"}


@pytest.mark.parametrize("document", [
    '{"a":1,"a":2}',
    '{"company":{"name":"A","name":"B"}}',
    '{"a":NaN}',
    '{"a":Infinity}',
])
def test_invalid_json_is_not_accepted(document):
    with pytest.raises(FirmanderError) as exc:
        parse_document(document, fmt="json")
    assert exc.value.code == "INPUT_PARSE_FAILED"


def test_invalid_yaml_duplicate_nested_key():
    with pytest.raises(FirmanderError) as exc:
        parse_document("company:\n  name: One\n  name: Two\n")
    assert exc.value.code == "INPUT_PARSE_FAILED"


def test_untrusted_yaml_tags_are_rejected():
    with pytest.raises(FirmanderError):
        parse_document("a: !!python/object/apply:os.system ['echo hello']")


@pytest.mark.parametrize("modify", [
    lambda d: d["company"]["tax"].update(vat_payer="true"),
    lambda d: d["company"]["identifiers"].update(company_id=12345679),
    lambda d: d["company"]["bank_accounts"][0].update(bic="INVALID"),
    lambda d: d["company"].update(typoed_field="ignored?"),
])
def test_invalid_company_data_is_rejected_without_writes(runner, sandbox, modify):
    data = company_data()
    modify(data)
    p = sandbox / "company.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    result = runner.invoke(app, ["init", "--company", "sro", "--from", str(p)])
    assert result.exit_code != 0
    assert not (sandbox / "xdg-data" / "firmander" / "sro" / "company.yaml").exists()
    assert not load_registry()["companies"]


def test_refuses_merging_from_with_detail_flags(runner, sandbox):
    p = sandbox / "company.json"
    p.write_text(json.dumps(company_data()), encoding="utf-8")
    result = runner.invoke(app, ["init", "--company", "sro", "--from", str(p),
                                 "--name", "Override"])
    assert getattr(result.exception, "code", None) == "INPUT_CONFLICT"
    assert not load_registry()["companies"]


def test_unsupported_extension_requires_explicit_format(sandbox):
    p = sandbox / "settings.data"
    p.write_text(json.dumps(company_data()), encoding="utf-8")
    with pytest.raises(FirmanderError) as exc:
        load_document(p)
    assert exc.value.code == "INPUT_FORMAT_INVALID"
    assert load_document(p, fmt="json")["company"]["name"] == "Example s.r.o."


def test_customer_from_file_requires_selected_company(runner, sandbox):
    p = sandbox / "customer.json"
    p.write_text(json.dumps(customer_data()), encoding="utf-8")
    result = runner.invoke(app, ["customer", "add", "--from", str(p)])
    assert getattr(result.exception, "code", None) == "COMPANY_REQUIRED"
