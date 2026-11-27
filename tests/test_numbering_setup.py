"""Numbering UI: guided setup is transactional and friendly for manual entry."""

from __future__ import annotations

import json

from conftest import make_company
from firmander.cli.main import app
from firmander.core.company import company_doc
from firmander.core.numbering import next_number
from firmander.core.storage import read_yaml, write_yaml


def _set_existing_legacy_format(root):
    doc = read_yaml(root / "company.yaml")
    doc["invoicing"]["numbering"]["format"] = "FA-{YYYY}{NN}"
    write_yaml(root / "company.yaml", doc)


def test_guided_setup_selects_firmander_preset(runner, sandbox):
    root = make_company(runner, sandbox)
    _set_existing_legacy_format(root)
    result = runner.invoke(app, ["invoice", "numbering", "setup"],
                           input="2027\n2\n1\ny\ny\n")
    assert result.exit_code == 0, result.output
    assert "FV-2027-0001" in result.output
    assert "Numbering saved." in result.output
    config = company_doc(root)["invoicing"]["numbering"]
    assert config["years"]["2027"] == {"format": "FV-{YYYY}-{NNNN}", "first_number": 1}
    assert next_number(root, company_doc(root), 2027)[0] == "FV-2027-0001"


def test_guided_setup_continues_external_numbering(runner, sandbox):
    root = make_company(runner, sandbox)
    result = runner.invoke(app, ["invoice", "numbering", "setup"],
                           input="2026\n3\n2026/{NNNN}\n43\ny\ny\n")
    assert result.exit_code == 0, result.output
    assert "2026/0043" in result.output
    assert next_number(root, company_doc(root), 2026)[0] == "2026/0043"


def test_guided_setup_cancel_does_not_write(runner, sandbox):
    root = make_company(runner, sandbox)
    _set_existing_legacy_format(root)
    before = (root / "company.yaml").read_bytes()
    result = runner.invoke(app, ["invoice", "numbering", "setup"],
                           input="2027\n2\n1\ny\nn\n")
    assert result.exit_code == 0, result.output
    assert "No changes saved" in result.output
    assert (root / "company.yaml").read_bytes() == before


def test_guided_setup_no_changes_does_not_write(runner, sandbox):
    root = make_company(runner, sandbox)
    before = (root / "company.yaml").read_bytes()
    result = runner.invoke(app, ["invoice", "numbering", "setup"],
                           input="2027\n1\n1\ny\n")
    assert result.exit_code == 0, result.output
    assert "No changes needed" in result.output
    assert (root / "company.yaml").read_bytes() == before


def test_guided_setup_invalid_format_reasks_before_writing(runner, sandbox):
    root = make_company(runner, sandbox)
    before = (root / "company.yaml").read_bytes()
    result = runner.invoke(app, ["invoice", "numbering", "setup"],
                           input="2027\n3\nINVALID\n2027/{NNNN}\n1\ny\nn\n")
    assert result.exit_code == 0, result.output
    assert "NUMBER_FORMAT_INVALID" in result.output
    assert (root / "company.yaml").read_bytes() == before


def test_guided_setup_invalid_year_and_number_reasks(runner, sandbox):
    root = make_company(runner, sandbox)
    result = runner.invoke(app, ["invoice", "numbering", "setup"],
                           input="200\n2027\n1\n0\n2\ny\ny\n")
    assert result.exit_code == 0, result.output
    assert "NUMBER_YEAR_INVALID" in result.output
    assert "NUMBER_FIRST_INVALID" in result.output
    assert company_doc(root)["invoicing"]["numbering"]["years"]["2027"]["first_number"] == 2


def test_guided_setup_active_draft_requires_explicit_approval(runner, sandbox):
    from firmander.core.invoices import new_draft, current_draft
    from test_info_numbering import payload, with_customer

    root = make_company(runner, sandbox)
    with_customer(root)
    new_draft(root, payload())
    old = current_draft(root)
    before = (root / "company.yaml").read_bytes()
    # Decline renumbering; no file/config mutations are allowed.
    rejected = runner.invoke(app, ["invoice", "numbering", "setup"],
                             input="2026\n2\n43\ny\nn\n")
    assert rejected.exit_code == 0, rejected.output
    assert "FV-2026-0001" in rejected.output
    assert "FV-2026-0043" in rejected.output
    assert "No changes saved" in rejected.output
    assert (root / "company.yaml").read_bytes() == before
    assert current_draft(root) == old
    # Approval (renumber draft, then save numbering) changes only provisional number.
    accepted = runner.invoke(app, ["invoice", "numbering", "setup"],
                             input="2026\n2\n43\ny\ny\ny\n")
    assert accepted.exit_code == 0, accepted.output
    assert "FV-2026-0043" in accepted.output
    assert current_draft(root)["invoice_number"] == "FV-2026-0043"
    assert (root / 'drafts' / 'FV-2026-0043.draft.yaml').is_file()
    assert not (root / 'drafts' / 'FV-2026-0001.draft.yaml').exists()
    assert next_number(root, company_doc(root), 2026)[0] == 'FV-2026-0043'


def test_read_only_json_remains_clean_for_scripts(runner, sandbox):
    make_company(runner, sandbox)
    result = runner.invoke(app, ["invoice", "numbering", "--year", "2027", "--format", "json"])
    assert result.exit_code == 0, result.output
    obj = json.loads(result.output)
    assert obj["next_invoice_number"] == "FV-2027-0001"
    assert "Change invoice numbering?" not in result.output


def test_guided_setup_slovak_translations(runner, sandbox):
    root = make_company(runner, sandbox)
    _set_existing_legacy_format(root)
    result = runner.invoke(app, ["--lang", "sk", "invoice", "numbering", "setup"],
                           input="2027\n2\n1\ny\ny\n")
    assert result.exit_code == 0, result.output
    assert "Rok, pre ktorý nastaviť číslovanie" in result.output
    assert "Číslovanie bolo uložené." in result.output
    assert next_number(root, company_doc(root), 2027)[0] == "FV-2027-0001"


def test_guided_setup_does_not_change_numbering_state_file(runner, sandbox):
    root = make_company(runner, sandbox)
    issued = root / 'numbering' / 'issued.yaml'
    before = issued.read_bytes() if issued.exists() else None
    result = runner.invoke(app, ["invoice", "numbering", "setup"],
                           input="2026\n3\n2026/{NNNN}\n43\ny\ny\n")
    assert result.exit_code == 0, result.output
    after = issued.read_bytes() if issued.exists() else None
    assert before == after
