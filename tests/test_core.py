from __future__ import annotations

import json

import pytest

from firmander.core.company import status_info
from firmander.core.config import load_registry, resolve_root
from firmander.core.errors import FirmanderError
from firmander.core.storage import read_yaml, write_yaml
from firmander.core.validation import date_iso
from conftest import make_company


def test_two_independent_company_profiles(runner, sandbox):
    a = make_company(runner, sandbox, "sro")
    b = make_company(runner, sandbox, "zivnost", sandbox / "other-disk" / "business", "Example SZČO")
    cfg = load_registry()
    assert cfg["default_company"] is None
    assert set(cfg["companies"]) == {"sro", "zivnost"}
    assert (a / "company.yaml").exists()
    assert (b / "company.yaml").exists()
    assert not (b / "customers" / "yttro.yaml").exists()


def test_single_company_is_selected_implicitly_without_default(runner, sandbox):
    make_company(runner, sandbox)
    assert resolve_root(None, None).name == "sro"
    assert load_registry()["default_company"] is None  # no persistent side effect
    assert resolve_root("sro", None).name == "sro"
    with pytest.raises(FirmanderError) as exc:
        resolve_root("sro", sandbox / "anything")
    assert exc.value.code == "COMPANY_AMBIGUOUS"


def test_default_company_is_opt_in(runner, sandbox):
    make_company(runner, sandbox)
    result = runner.invoke(__import__("firmander.cli.main", fromlist=["app"]).app,
                           ["company", "use", "sro"])
    assert result.exit_code == 0
    assert resolve_root(None, None).name == "sro"
    result = runner.invoke(__import__("firmander.cli.main", fromlist=["app"]).app,
                           ["company", "clear-default"])
    assert result.exit_code == 0
    assert load_registry()["default_company"] is None


def test_customer_lifecycle_and_json_listing(runner, sandbox):
    a = make_company(runner, sandbox)
    from firmander.cli.main import app
    result = runner.invoke(app, ["--company", "sro", "customer", "add",
                                  "--id", "yttro", "--name", "YTTRO GmbH",
                                  "--country", "DE", "--non-interactive"])
    assert result.exit_code == 0, result.output
    result = runner.invoke(app, ["--company", "sro", "customer", "list", "--format", "json"])
    assert result.exit_code == 0
    customers = json.loads(result.output)
    assert customers == [{"id": "yttro", "name": "YTTRO GmbH", "country": "DE"}]
    assert read_yaml(a / "customers" / "yttro.yaml")["id"] == "yttro"
    assert runner.invoke(app, ["--company", "sro", "customer", "add", "--id", "yttro",
                               "--name", "duplicate", "--non-interactive"]).exit_code != 0


def test_pause_and_resume_history(runner, sandbox):
    a = make_company(runner, sandbox)
    from firmander.cli.main import app
    assert runner.invoke(app, ["--company", "sro", "company", "pause",
                               "--from", "2026-01-01", "--until", "2027-01-01"]).exit_code == 0
    info = status_info(a, today=__import__("datetime").date(2026, 12, 27))
    assert info["status"] == "paused"
    assert info["days_until_planned_resume"] == 5
    assert info["reminder_due"] is True
    assert runner.invoke(app, ["--company", "sro", "company", "resume",
                               "--on", "2027-01-01"]).exit_code == 0
    assert status_info(a)["status"] == "active"
    assert len(read_yaml(a / "lifecycle.yaml")["suspensions"]) == 1


def test_no_implicit_zero_or_unsafe_yaml(sandbox):
    f = sandbox / "data.yaml"
    f.write_text("a: 1\na: 2\n")
    with pytest.raises(FirmanderError):
        read_yaml(f)
    f.write_text("a: !!python/object/apply:os.system ['echo unsafe']\n")
    with pytest.raises(FirmanderError):
        read_yaml(f)
    assert date_iso("2027-02-15", "issue_date") == "2027-02-15"
    with pytest.raises(FirmanderError):
        date_iso("2027-02-30", "issue_date")


def test_roundtrip_preserves_strings_and_disallow_reinit(runner, sandbox):
    a = make_company(runner, sandbox)
    doc = read_yaml(a / "company.yaml")
    doc["company"]["identifiers"]["company_id"] = "00123455"
    write_yaml(a / "company.yaml", doc)
    assert read_yaml(a / "company.yaml")["company"]["identifiers"]["company_id"] == "00123455"
    from firmander.cli.main import app
    assert runner.invoke(app, ["init", "--company", "sro", "--name", "Again",
                               "--non-interactive"]).exit_code != 0
