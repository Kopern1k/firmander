"""CLI presentation for invoice check; JSON remains machine-readable."""

from __future__ import annotations

import json

from firmander.cli.main import app
from firmander.core.invoices import new_draft
from test_invoices import setup_company, invoice_payload


def _sample(runner, sandbox):
    root = setup_company(runner, sandbox, vat_payer=True)
    data = invoice_payload(vat_rate="23", quantity="40", unit_price="40")
    data["items"].append({
        "description": "Design services", "quantity": "1", "unit": "pcs",
        "unit_price": "2311.5", "vat_rate": "23",
    })
    new_draft(root, data)
    return root


def test_check_default_is_readable_not_python_dict(runner, sandbox):
    _sample(runner, sandbox)
    result = runner.invoke(app, ["--lang", "en", "--company", "sro", "invoice", "check"])
    assert result.exit_code == 0, result.output
    assert "Invoice check — FV-2026-0001" in result.output
    assert "Customer: Customer s.r.o. (partner)" in result.output
    assert "1. Consulting" in result.output
    assert "2. Design services" in result.output
    assert "Subtotal without VAT: 3911.50 EUR" in result.output
    assert "VAT total: 899.65 EUR" in result.output
    assert "Total with VAT: 4811.15 EUR" in result.output
    assert "CHECK OK:" in result.output
    assert "Not verified:" in result.output
    assert "invoice: {" not in result.output
    assert "amounts: {" not in result.output


def test_check_sk_is_localized(runner, sandbox):
    _sample(runner, sandbox)
    result = runner.invoke(app, ["--lang", "sk", "--company", "sro", "invoice", "check"])
    assert result.exit_code == 0, result.output
    assert "Kontrola faktúry" in result.output
    assert "Zákazník: Customer s.r.o." in result.output
    assert "Dátum splatnosti:" in result.output
    assert "Rozpis DPH" in result.output
    assert "KONTROLA OK" in result.output
    assert "Neoverené:" in result.output


def test_check_json_is_pretty_and_backward_compatible(runner, sandbox):
    _sample(runner, sandbox)
    result = runner.invoke(app, ["--lang", "sk", "--company", "sro", "invoice", "check", "--format", "json"])
    assert result.exit_code == 0, result.output
    assert result.output.startswith('{\n  "invoice": {')
    doc = json.loads(result.output)
    assert doc['invoice']['status'] == 'draft'
    assert doc['amounts']['total'] == '4811.15'
    assert doc['amounts']['vat_total'] == '899.65'
    assert 'Kontrola faktúry' not in result.output


def test_check_unknown_format_has_clear_error(runner, sandbox):
    _sample(runner, sandbox)
    result = runner.invoke(app, ["--company", "sro", "invoice", "check", "--format", "xml"])
    # CliRunner invokes the app directly; the outer main() catches the error
    # and renders it as a concise diagnostic with process exit code 2.
    assert result.exception is not None
    assert result.exception.code == "CLI_USAGE"
    assert result.exception.exit_code == 2
