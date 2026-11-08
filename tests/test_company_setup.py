"""Regression tests for company creation, VAT, BIC and duplicate protection."""

from __future__ import annotations

from typer.testing import CliRunner

from firmander.cli.main import app
from firmander.core.config import load_registry
from firmander.core.storage import read_yaml
from conftest import make_company


def test_noninteractive_vat_bic_preserved(runner, sandbox):
    result = runner.invoke(app, [
        "init", "--company", "firma1", "--name", "Foo s.r.o.",
        "--ico", "12345679", "--dic", "1234567990",
        "--vat-id", "SK1234567990", "--vat-payer",
        "--iban", "SK6807200002891987426353", "--bic", "tatrskbxXXX",
        "--non-interactive",
    ])
    assert result.exit_code == 0, result.output
    doc = read_yaml(sandbox / "xdg-data" / "firmander" / "firma1" / "company.yaml")
    assert doc["company"]["tax"]["vat_payer"] is True
    assert doc["company"]["identifiers"]["vat_id"] == "SK1234567990"
    assert doc["company"]["bank_accounts"][0]["bic"] == "TATRSKBXXXX"


def test_nonpayer_flag_stored_false(runner, sandbox):
    result = runner.invoke(app, [
        "init", "--company", "firma1", "--name", "Example živnosť",
        "--no-vat-payer", "--non-interactive"
    ])
    assert result.exit_code == 0, result.output
    doc = read_yaml(sandbox / "xdg-data" / "firmander" / "firma1" / "company.yaml")
    assert doc["company"]["tax"]["vat_payer"] is False
    assert doc["company"]["bank_accounts"] == []


def test_interactive_vat_and_bic_prompts(runner, sandbox):
    # country, name, IČO, DIČ, IČ DPH, street, city, post, IBAN, BIC, VAT confirmation
    result = runner.invoke(app, ["init", "--company", "firma1"], input=(
        "SK\nExample s.r.o.\n12345679\n1234567990\nSK1234567990\n"
        "Hlavna 1\nTrnava\n91701\nSK6807200002891987426353\nTATRSKBX\ny\n" + "\n" * 6
    ))
    assert result.exit_code == 0, result.output
    assert "BIC/SWIFT" in result.output
    assert "VAT payer" in result.output
    doc = read_yaml(sandbox / "xdg-data" / "firmander" / "firma1" / "company.yaml")
    assert doc["company"]["tax"]["vat_payer"] is True
    assert doc["company"]["bank_accounts"][0]["bic"] == "TATRSKBX"


def test_invalid_bic_never_creates_profile(runner, sandbox):
    result = runner.invoke(app, [
        "init", "--company", "firma1", "--name", "Foo",
        "--iban", "SK6807200002891987426353", "--bic", "INVALID!",
        "--non-interactive",
    ])
    assert result.exit_code != 0
    assert not (sandbox / "xdg-data" / "firmander" / "firma1" / "company.yaml").exists()
    assert not load_registry()["companies"]


def test_bic_requires_iban(runner, sandbox):
    result = runner.invoke(app, [
        "init", "--company", "firma1", "--name", "Foo",
        "--bic", "TATRSKBX", "--non-interactive",
    ])
    assert result.exit_code != 0
    assert not load_registry()["companies"]


def test_duplicate_alias_noninteractive_preserves_documents(runner, sandbox):
    root = make_company(runner, sandbox, company="sro")
    proof = root / "documents" / "issued" / "FV-2027-0001.xml"
    proof.write_text("some real invoice data", encoding="utf-8")
    before = (root / "company.yaml").read_bytes()
    result = runner.invoke(app, [
        "init", "--company", "sro", "--name", "Different", "--non-interactive"
    ])
    assert getattr(result.exception, "code", None) == "COMPANY_EXISTS"
    assert "already exists" in str(result.exception)
    assert (root / "company.yaml").read_bytes() == before
    assert proof.read_text() == "some real invoice data"


def test_duplicate_ico_different_alias_blocked(runner, sandbox):
    existing = runner.invoke(app, [
        "init", "--company", "sro", "--name", "Foo s.r.o.", "--ico", "00123455",
        "--non-interactive"
    ])
    assert existing.exit_code == 0, existing.output
    result = runner.invoke(app, [
        "init", "--company", "other", "--name", "Other display name", "--ico", "00123455",
        "--non-interactive"
    ])
    assert getattr(result.exception, "code", None) == "COMPANY_EXISTS"
    assert set(load_registry()["companies"]) == {"sro"}
    assert not (sandbox / "xdg-data" / "firmander" / "other" / "company.yaml").exists()


def test_name_only_fallback_detects_duplicate(runner, sandbox):
    make_company(runner, sandbox, "sro")
    result = runner.invoke(app, [
        "init", "--company", "other", "--name", "Example s.r.o.", "--non-interactive"
    ])
    assert getattr(result.exception, "code", None) == "COMPANY_EXISTS"


def test_same_ico_in_different_countries_allowed(runner, sandbox):
    assert runner.invoke(app, [
        "init", "--company", "sk", "--name", "SK Company", "--ico", "00123455",
        "--non-interactive"
    ]).exit_code == 0
    from pathlib import Path
    import json
    source = Path(sandbox) / "cz-company.json"
    source.write_text(json.dumps({
        "schema_version": 1,
        "company": {"id": "cz", "name": "CZ Company", "country": "CZ",
                    "identifiers": {"company_id": "00123455"},
                    "address": {"country": "CZ"},
                    "tax": {"vat_payer": False}},
    }), encoding="utf-8")
    assert runner.invoke(app, [
        "init", "--company", "cz", "--from", str(source), "--non-interactive"
    ]).exit_code == 0


def test_duplicate_interactive_cancel_keeps_everything(runner, sandbox):
    root = make_company(runner, sandbox)
    before = (root / "company.yaml").read_bytes()
    result = runner.invoke(app, ["init", "--company", "sro"], input="c\n")
    assert result.exit_code == 0, result.output
    assert "already exists" in result.output
    assert (root / "company.yaml").read_bytes() == before
    assert set(load_registry()["companies"]) == {"sro"}


def test_duplicate_interactive_remove_keeps_files(runner, sandbox):
    root = make_company(runner, sandbox)
    proof = root / "documents" / "issued" / "FV-0001.xml"
    proof.write_text("retained", encoding="utf-8")
    result = runner.invoke(app, ["init", "--company", "sro"], input="r\ny\n")
    assert result.exit_code == 0, result.output
    assert load_registry()["companies"] == {}
    archive = root.with_name("sro.del")
    assert not root.exists()
    assert (archive / "documents" / "issued" / "FV-0001.xml").read_text() == "retained"
    assert (archive / "company.yaml").is_file()


def test_remove_command_requires_confirmation(runner, sandbox):
    root = make_company(runner, sandbox)
    result = runner.invoke(app, ["company", "remove", "sro"], input="n\n")
    assert result.exit_code == 0
    assert "sro" in load_registry()["companies"]
    result = runner.invoke(app, ["company", "remove", "sro", "--yes"])
    assert result.exit_code == 0
    assert load_registry()["companies"] == {}
    assert not root.exists()
    assert (root.with_name("sro.del") / "company.yaml").is_file()


def test_edit_via_duplicate_prompt(runner, sandbox, monkeypatch):
    root = make_company(runner, sandbox)
    # Simulate editor by replacing temporary file with a modified valid YAML.
    def fake_run(cmd, check):
        path = __import__("pathlib").Path(cmd[-1])
        doc = read_yaml(path)
        doc["company"]["name"] = "New display name"
        from firmander.core.storage import write_yaml
        write_yaml(path, doc)
        return type("Result", (), {"returncode": 0})()
    monkeypatch.setattr("firmander.cli.main.subprocess.run", fake_run)
    result = runner.invoke(app, ["init", "--company", "sro"], input="e\n")
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    assert read_yaml(root / "company.yaml")["company"]["name"] == "New display name"


def test_edit_cannot_duplicate_other_ico(runner, sandbox, monkeypatch):
    for alias, ico in (("sro", "00123455"), ("sro2", "87654326")):
        assert runner.invoke(app, ["init", "--company", alias, "--name", alias,
                                   "--ico", ico, "--non-interactive"]).exit_code == 0
    def fake_run(cmd, check):
        path = __import__("pathlib").Path(cmd[-1])
        doc = read_yaml(path)
        doc["company"]["identifiers"]["company_id"] = "00123455"
        from firmander.core.storage import write_yaml
        write_yaml(path, doc)
        return type("Result", (), {"returncode": 0})()
    monkeypatch.setattr("firmander.cli.main.subprocess.run", fake_run)
    result = runner.invoke(app, ["--company", "sro2", "company", "edit"])
    assert result.exit_code != 0
    assert read_yaml(sandbox / "xdg-data" / "firmander" / "sro2" / "company.yaml")\
        ["company"]["identifiers"]["company_id"] == "87654326"


def test_vat_payer_without_vat_id_warns(runner, sandbox):
    assert runner.invoke(app, ["init", "--company", "sro", "--name", "Example",
                               "--vat-payer", "--non-interactive"]).exit_code == 0
    result = runner.invoke(app, ["--company", "sro", "company", "validate"])
    assert result.exit_code == 0, result.output
    assert "VAT ID is missing" in result.output


def test_bic_wrong_length_fails(runner, sandbox):
    from firmander.core.validation import check_company
    from firmander.core.errors import FirmanderError
    from conftest import make_company
    from firmander.core.storage import read_yaml
    import pytest
    root = make_company(runner, sandbox)
    doc = read_yaml(root / "company.yaml")
    doc["company"]["bank_accounts"] = [{"id": "main", "iban": "SK6807200002891987426353", "bic": "ABCDEF1"}]
    with pytest.raises(FirmanderError) as exc:
        check_company(doc)
    assert exc.value.code == "BIC_INVALID"


def test_unregistered_data_can_be_reattached(runner, sandbox):
    root = make_company(runner, sandbox)
    proof = root / "documents" / "issued" / "FV-0001.xml"
    proof.write_text("never discard", encoding="utf-8")
    assert runner.invoke(app, ["company", "remove", "sro", "--yes"]).exit_code == 0
    result = runner.invoke(app, ["init", "--company", "sro"], input="a\n")
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    assert "sro" in load_registry()["companies"]
    assert proof.read_text() == "never discard"


def test_attach_rejects_wrong_alias(runner, sandbox):
    root = make_company(runner, sandbox)
    assert runner.invoke(app, ["company", "remove", "sro", "--yes"]).exit_code == 0
    bad = runner.invoke(app, ["company", "restore", "--company", "another",
                              "--data-dir", str(root)])
    assert getattr(bad.exception, "code", None) == "COMPANY_ID_MISMATCH"
    assert not load_registry()["companies"]
