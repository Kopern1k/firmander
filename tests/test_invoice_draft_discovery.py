"""Regression: an existing draft must never be discovered after line item entry."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from firmander.cli.main import app
from firmander.core.errors import FirmanderError
from firmander.core.invoices import current_draft, list_invoices, new_draft, issue_draft
from test_invoices import setup_company, invoice_payload


def args(*words: str) -> list[str]:
    return ["--company", "sro", "invoice", *words]


def test_list_shows_draft_without_issuing(runner, sandbox):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    result = runner.invoke(app, args("list"))
    assert result.exit_code == 0, result.output
    assert "status=draft" in result.output
    assert "FV-2026-0001" in result.output
    assert "total=24.69" in result.output
    assert "provisional=True" in result.output
    assert not list((root / "documents" / "issued").glob("*"))


def test_list_json_statuses_and_filters(runner, sandbox):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    issued = runner.invoke(app, args("list", "--status", "issued", "--format", "json"))
    assert json.loads(issued.output) == []
    only_draft = runner.invoke(app, args("list", "--status", "draft", "--format", "json"))
    data = json.loads(only_draft.output)
    assert len(data) == 1 and data[0]["status"] == "draft"
    assert data[0]["invoice_number"] == "FV-2026-0001"
    assert data[0]["provisional"] is True
    assert data[0]["total"] == "24.69"
    issue_draft(root)
    after = runner.invoke(app, args("list", "--format", "json"))
    after_data = json.loads(after.output)
    assert len(after_data) == 1 and after_data[0]["status"] == "issued"
    assert after_data[0]["provisional"] is False
    assert json.loads(runner.invoke(app, args("list", "--status", "draft", "--format", "json")).output) == []


def test_list_draft_first_then_issued(runner, sandbox):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    issue_draft(root)
    new_draft(root, invoice_payload())
    data = json.loads(runner.invoke(app, args("list", "--format", "json")).output)
    assert [line["status"] for line in data] == ["draft", "issued"]
    assert data[0]["invoice_number"] == "FV-2026-0002"
    assert data[1]["invoice_number"] == "FV-2026-0001"


def test_invalid_status_is_rejected(runner, sandbox):
    setup_company(runner, sandbox)
    result = runner.invoke(app, args("list", "--status", "missing"))
    assert isinstance(result.exception, FirmanderError)
    assert result.exception.code == "INVOICE_STATUS_INVALID"


def test_interactive_new_detects_draft_before_any_customer_prompt(runner, sandbox):
    root = setup_company(runner, sandbox)
    first = new_draft(root, invoice_payload())
    second = runner.invoke(app, args("new"), input="\n")  # default = cancel
    assert second.exit_code == 0, second.output
    assert "An active draft already exists: FV-2026-0001" in second.output
    assert "Existing draft:" in second.output
    assert "Customer (? = list; number, name or ID)" not in second.output
    assert "Invoice items:" not in second.output
    assert current_draft(root) == first


def test_show_then_cancel_keeps_draft(runner, sandbox):
    root = setup_company(runner, sandbox)
    old = new_draft(root, invoice_payload())
    result = runner.invoke(app, args("new"), input="s\nc\n")
    assert result.exit_code == 0, result.output
    assert "invoice_number: FV-2026-0001" in result.output
    assert "Existing draft preserved" in result.output
    assert current_draft(root) == old


def test_reject_discard_keeps_draft(runner, sandbox):
    root = setup_company(runner, sandbox)
    old = new_draft(root, invoice_payload())
    result = runner.invoke(app, args("new"), input="r\nn\nc\n")
    assert result.exit_code == 0, result.output
    assert "Discard draft and start a new invoice" in result.output
    assert current_draft(root) == old


def test_confirm_discard_then_create_draft(runner, sandbox):
    root = setup_company(runner, sandbox)
    old = new_draft(root, invoice_payload())
    # After confirming removal, the usual invoice wizard starts.
    values = "\n".join(["r", "y", "partner", "2026-11-08", "", "", "Replacement", "h", "1", "10", "0", "f"]) + "\n"
    result = runner.invoke(app, args("new"), input=values)
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    assert "Draft cancelled. Starting a new invoice." in result.output
    assert current_draft(root)["items"][0]["description"] == "Replacement"
    assert current_draft(root)["invoice_number"] == old["invoice_number"]
    assert len(list((root / "drafts").glob("*.draft.yaml"))) == 1


def test_issue_option_retains_confirmation_and_finalizes_locally(runner, sandbox):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    result = runner.invoke(app, args("new"), input="i\ny\n")
    assert result.exit_code == 0, result.output
    assert "YAML only: no PDF, XML or Peppol" in result.output
    assert len(list_invoices(root, "draft")) == 0
    assert len(list_invoices(root, "issued")) == 1


def test_from_fails_before_loading_file_or_draft_wizard(runner, sandbox, tmp_path):
    root = setup_company(runner, sandbox)
    old = new_draft(root, invoice_payload())
    missing = tmp_path / "nonexistent.yaml"
    result = runner.invoke(app, args("new", "--from", str(missing)))
    assert isinstance(result.exception, FirmanderError)
    assert result.exception.code == "DRAFT_EXISTS"
    assert "FV-2026-0001" in str(result.exception)
    assert "invoice cancel" in str(result.exception)
    assert current_draft(root) == old


def test_no_active_draft_still_opens_normal_wizard(runner, sandbox):
    setup_company(runner, sandbox)
    result = runner.invoke(app, args("new"), input="partner\n2026-11-08\n\n\nService\nh\n1\n10\n0\nf\n")
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    assert "Customer (? = list; number, name or ID)" in result.output
    assert "An active draft already exists" not in result.output


def test_slovak_preflight_labels(runner, sandbox):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    result = runner.invoke(app, ["--lang", "sk", *args("new")], input="c\n")
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    assert "Existuje rozpracovaná faktúra" in result.output
    assert "Zákazník" in result.output
