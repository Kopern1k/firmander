"""Configuration introspection and safe invoice numbering UX."""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sys

import pytest

from conftest import make_company
from firmander.cli.main import app, info_data, main
from firmander.core.company import company_doc
from firmander.core.config import set_default
from firmander.core.customers import save_customer
from firmander.core.errors import FirmanderError
from firmander.core.invoices import issue_draft, new_draft
from firmander.core.numbering import configure_numbering, next_number
from firmander.core.storage import read_yaml, write_yaml


def payload():
    return {
        "schema_version": 1, "customer_id": "partner",
        "issue_date": "2026-11-08", "supply_date": "2026-10-31", "due_date": "2026-11-30",
        "items": [{"description": "Engineering", "quantity": "2", "unit": "h", "unit_price": "80", "vat_rate": "0"}],
    }


def with_customer(root):
    save_customer(root, {
        "schema_version": 1, "id": "partner", "name": "Test Partner s.r.o.",
        "address": {"country": "SK", "street": "Prva 1", "city": "Trnava", "postal_code": "91701"},
        "identifiers": {},
    })


def test_info_without_company_and_with_company(runner, sandbox):
    data = json.loads(runner.invoke(app, ["info", "--format", "json"]).output)
    assert data["data_dir"] is None
    assert data["config_file"] == str(sandbox / "xdg-config" / "firmander" / "config.yaml")
    root = make_company(runner, sandbox)
    data = json.loads(runner.invoke(app, ["info", "--format", "json"]).output)
    assert data["selected_company"] == "sro"
    assert data["data_dir"] == str(root.resolve())
    assert data["company_file"] == str(root / "company.yaml")
    assert data["issued_invoices"] == 0
    assert data["issued_by_year"] == {}
    assert data["draft_invoices"] == 0


def test_info_multiple_profiles_no_default_and_override(runner, sandbox):
    a = make_company(runner, sandbox, "aaa")
    b = make_company(runner, sandbox, "bbb", name="Different Company s.r.o.")
    data = json.loads(runner.invoke(app, ["info", "--format", "json"]).output)
    assert data["selected_company"] is None
    assert data["registered_companies"] == ["aaa", "bbb"]
    data = json.loads(runner.invoke(app, ["--company", "bbb", "info", "--format", "json"]).output)
    assert data["data_dir"] == str(b.resolve())
    set_default("aaa")
    data = json.loads(runner.invoke(app, ["info", "--format", "json"]).output)
    assert data["data_dir"] == str(a.resolve())


def test_numbering_set_in_old_year_and_next_year(runner, sandbox):
    root = make_company(runner, sandbox)
    old = runner.invoke(app, ["invoice", "numbering", "set", "--year", "2026",
                              "--number-format", "2026/{NNNN}", "--first-number", "43"])
    assert old.exit_code == 0, old.output
    assert "2026/0043" in old.output
    assert company_doc(root)["invoicing"]["numbering"]["years"]["2026"]["first_number"] == 43
    new = runner.invoke(app, ["invoice", "numbering", "set", "--year", "2027",
                              "--number-format", "FV-{YYYY}-{NNNN}", "--first-number", "1"])
    assert new.exit_code == 0, new.output
    assert "FV-2027-0001" in new.output
    preview = runner.invoke(app, ["invoice", "numbering", "--year", "2026", "--format", "json"])
    assert preview.exit_code == 0, preview.output
    info = json.loads(preview.output)
    assert info["next_sequence"] == 43
    assert info["config_file"] == str(root / "company.yaml")
    assert runner.invoke(app, ["invoice", "numbering"]).exit_code == 0


def test_numbering_set_no_flags_does_not_write(runner, sandbox):
    root = make_company(runner, sandbox)
    before = (root / "company.yaml").read_bytes()
    result = runner.invoke(app, ["invoice", "numbering", "set", "--year", "2026"])
    assert result.exit_code != 0
    assert (root / "company.yaml").read_bytes() == before


def test_numbering_set_invalid_does_not_write(runner, sandbox):
    root = make_company(runner, sandbox)
    before = (root / "company.yaml").read_bytes()
    result = runner.invoke(app, ["invoice", "numbering", "set", "--year", "2026",
                                 "--number-format", "{YYYY}/not-a-sequence"])
    assert result.exit_code != 0
    assert (root / "company.yaml").read_bytes() == before


def test_numbering_set_respects_issued_lock_and_counts(runner, sandbox):
    root = make_company(runner, sandbox)
    with_customer(root)
    details = read_yaml(root / "company.yaml")
    details["company"]["address"] = {"street": "Prva 3", "city": "Trnava", "postal_code": "91701", "country": "SK"}
    from firmander.core.identifiers import validate_ico
    for digit in range(10):
        probe = "1234567" + str(digit)
        try:
            validate_ico(probe, "SK")
        except FirmanderError:
            continue
        details["company"]["identifiers"]["company_id"] = probe
        break
    write_yaml(root / "company.yaml", details)
    configure_numbering(root, 2026, "2026/{NNNN}", 43)
    new_draft(root, payload())
    issue_draft(root)
    data = info_data()
    assert data["issued_by_year"] == {"2026": 1}
    assert data["issued_invoices"] == 1
    before = (root / "company.yaml").read_bytes()
    with pytest.raises(FirmanderError) as exc:
        configure_numbering(root, 2026, "NEW-{YYYY}-{NNNN}")
    assert exc.value.code == "NUMBER_FORMAT_LOCKED"
    assert (root / "company.yaml").read_bytes() == before
    assert next_number(root, company_doc(root), 2026)[0] == "2026/0044"


def test_numbering_set_protects_active_draft(runner, sandbox):
    root = make_company(runner, sandbox)
    with_customer(root)
    new_draft(root, payload())
    before = (root / "company.yaml").read_bytes()
    with pytest.raises(FirmanderError) as exc:
        configure_numbering(root, 2026, "NEW-{YYYY}-{NNNN}")
    assert exc.value.code == "NUMBER_STATE_CHANGED"
    assert (root / "company.yaml").read_bytes() == before


def test_bare_data_dir_outputs_selection_and_usage(runner, sandbox, monkeypatch, capsys):
    root = make_company(runner, sandbox)
    monkeypatch.setattr(sys, "argv", ["firmander", "--data-dir"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    output = capsys.readouterr()
    assert str(root) in output.out
    assert "requires PATH" in output.err
    assert "Traceback" not in output.out + output.err


def test_numbering_positional_year_shorthand_in_main(runner, sandbox, monkeypatch, capsys):
    make_company(runner, sandbox)
    monkeypatch.setattr(sys, "argv", ["firmander", "invoice", "numbering", "2026"])
    main()
    out = capsys.readouterr().out
    assert "year: 2026" in out
    assert "FV-2026-0001" in out


def test_numbering_edit_help_and_reset(runner, sandbox):
    root = make_company(runner, sandbox)
    result = runner.invoke(app, ["invoice", "numbering", "edit", "--help"])
    assert result.exit_code == 0
    set_result = runner.invoke(app, ["invoice", "numbering", "set", "--year", "2027", "--reset", "never"])
    assert set_result.exit_code == 0, set_result.output
    assert read_yaml(root / "company.yaml")["invoicing"]["numbering"]["reset"] == "never"


def test_info_explicit_data_dir_overrides_saved_default(runner, sandbox):
    one = make_company(runner, sandbox, "first", name="First s.r.o.")
    two = make_company(runner, sandbox, "second", name="Second s.r.o.")
    set_default("first")
    data = json.loads(runner.invoke(app, ["--data-dir", str(two), "info", "--format", "json"]).output)
    assert data["data_dir"] == str(two.resolve())
    assert data["selected_company"] == "second"
    assert data["company_data_dirs"] == {"first": str(one), "second": str(two)}


def test_info_env_data_dir_overrides_default(runner, sandbox, monkeypatch):
    one = make_company(runner, sandbox, "first", name="First s.r.o.")
    two = make_company(runner, sandbox, "second", name="Second s.r.o.")
    set_default("first")
    monkeypatch.setenv("FIRMANDER_DATA_DIR", str(two))
    data = info_data()
    assert data["data_dir"] == str(two.resolve())
    assert data["selected_company"] == "second"


def test_numbering_edit_preserves_config_when_no_changes(runner, sandbox, monkeypatch):
    root = make_company(runner, sandbox)
    monkeypatch.setenv("EDITOR", "true")
    before = read_yaml(root / "company.yaml")
    result = runner.invoke(app, ["invoice", "numbering", "edit"])
    assert result.exit_code == 0, result.output
    assert read_yaml(root / "company.yaml") == before
