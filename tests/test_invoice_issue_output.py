"""Human-readable issued-invoice summary and stable structured JSON output."""

from __future__ import annotations

import json
from pathlib import Path

from firmander.cli.main import app
from firmander.core.invoices import new_draft
from firmander.core.storage import read_yaml, write_yaml
from test_invoices import setup_company, invoice_payload


def _sample(runner, sandbox):
    root = setup_company(runner, sandbox, vat_payer=True)
    data = invoice_payload(vat_rate='23', quantity='40', unit_price='40')
    data['items'].append({
        'description': 'Design services', 'quantity': '1', 'unit': 'pcs',
        'unit_price': '2311.5', 'vat_rate': '23',
    })
    new_draft(root, data)
    return root


def test_issue_default_is_human_readable_and_files_exist(runner, sandbox):
    _sample(runner, sandbox)
    result = runner.invoke(app, ['--lang', 'en', '--company', 'sro', 'invoice', 'issue', '--yes'])
    assert result.exit_code == 0, result.output
    assert 'Invoice issued locally — FV-2026-0001' in result.output
    assert 'Customer: Customer s.r.o. (partner)' in result.output
    assert 'Status: Issued locally (PDF + YAML)' in result.output
    assert '1. Consulting' in result.output
    assert '2. Design services' in result.output
    assert 'Subtotal without VAT: 3911.50 EUR' in result.output
    assert 'VAT total: 899.65 EUR' in result.output
    assert 'Total with VAT: 4811.15 EUR' in result.output
    assert 'Issued invoice file:' in result.output
    assert 'PDF:' in result.output
    assert 'Archived editable input:' in result.output
    assert 'UBL XML, tax compliance and Peppol transmission are not validated' in result.output
    assert 'amounts: {' not in result.output
    assert 'invoice_number:' not in result.output


def test_issue_sk_is_translated(runner, sandbox):
    _sample(runner, sandbox)
    result = runner.invoke(app, ['--lang', 'sk', '--company', 'sro', 'invoice', 'issue', '--yes'])
    assert result.exit_code == 0, result.output
    assert 'Faktúra lokálne vystavená' in result.output
    assert 'Zákazník: Customer s.r.o.' in result.output
    assert 'Rozpis DPH' in result.output
    assert 'Súbor vystavenej faktúry:' in result.output
    assert 'Archivovaný upraviteľný vstup:' in result.output
    assert 'Upozornenie: Uložené lokálne PDF/YAML' in result.output


def test_issue_json_is_pretty_and_machine_readable(runner, sandbox):
    _sample(runner, sandbox)
    result = runner.invoke(app, ['--lang', 'sk', '--company', 'sro', 'invoice', 'issue', '--yes', '--format', 'json'])
    assert result.exit_code == 0, result.output
    assert result.output.startswith('{\n  "invoice_number":')
    doc = json.loads(result.output)
    assert doc['invoice_number'] == 'FV-2026-0001'
    assert doc['amounts']['vat_total'] == '899.65'
    assert doc['amounts']['total'] == '4811.15'
    assert Path(doc['issued_yaml']).is_file()
    assert Path(doc['input_yaml']).is_file()


def test_issue_unknown_format_does_not_issue_or_remove_draft(runner, sandbox):
    root = _sample(runner, sandbox)
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'issue', '--yes', '--format', 'xml'])
    assert result.exception is not None
    assert result.exception.code == 'CLI_USAGE'
    assert result.exception.exit_code == 2
    assert len(list((root / 'drafts').glob('*.draft.yaml'))) == 1
    assert not list((root / 'documents' / 'issued').glob('*/*.yaml'))


def test_issue_recovered_shows_same_issued_paths(runner, sandbox, monkeypatch):
    """Crash after final YAML: issue returns 'recovered' instead of duplicating."""
    root = _sample(runner, sandbox)
    from firmander.core import invoices

    original_write = invoices.write_yaml
    injected = False

    def fail_on_state(path, doc, **kwargs):
        nonlocal injected
        if Path(path) == root / 'numbering' / 'issued.yaml' and not injected:
            injected = True
            raise OSError('simulated interruption after issued YAML saved')
        return original_write(path, doc, **kwargs)

    monkeypatch.setattr(invoices, 'write_yaml', fail_on_state)
    first = runner.invoke(app, ['--company', 'sro', 'invoice', 'issue', '--yes'])
    assert first.exception is not None
    monkeypatch.setattr(invoices, 'write_yaml', original_write)
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'issue', '--yes'])
    assert result.exit_code == 0, result.output
    assert 'Previously issued record recovered' in result.output
    assert 'Issued invoice file:' in result.output
    assert 'Archived editable input:' in result.output
    assert 'Total with VAT: 4811.15 EUR' in result.output
    assert len(list((root / 'documents' / 'issued').glob('*/sources/*/issued.yaml'))) == 1
