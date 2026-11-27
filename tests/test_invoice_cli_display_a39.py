"""Readable issued invoice discovery and source help regression (v0.1.0a39)."""
from __future__ import annotations

import json
from pathlib import Path
from shutil import rmtree

from firmander.cli.main import app
from firmander.core.invoices import (
    new_draft, issue_draft, ensure_checksum, issued_invoice_details,
)
from firmander.core.storage import read_yaml, write_yaml
from test_invoices import invoice_payload, setup_company


def args(*extra):
    return ['--company', 'sro', 'invoice', *extra]


def test_invoice_list_shows_net_vat_and_gross_and_json_keys(runner, sandbox):
    root = setup_company(runner, sandbox, vat_payer=True)
    new_draft(root, invoice_payload(vat_rate='23', unit_price='100', quantity='2'))
    table = runner.invoke(app, args('list'))
    assert table.exit_code == 0, table.output
    for column in ('Without VAT', 'VAT', 'Total', 'Invoice number'):
        assert column in table.output
    assert '200.00' in table.output
    assert '46.00' in table.output
    assert '246.00' in table.output
    structured = runner.invoke(app, args('list', '--format', 'json'))
    rows = json.loads(structured.output)
    assert rows[0]['net_total'] == '200.00'
    assert rows[0]['vat_total'] == '46.00'
    assert rows[0]['total'] == '246.00'


def test_show_draft_then_issued_invoice_with_pdf(runner, sandbox, monkeypatch):
    root = setup_company(runner, sandbox, vat_payer=True)
    draft = new_draft(root, invoice_payload(vat_rate='23', unit_price='100', quantity='2'))
    shown_draft = runner.invoke(app, args('show', draft['invoice_number']))
    assert shown_draft.exit_code == 0, shown_draft.output
    assert 'Draft (provisional number)' in shown_draft.output
    assert '200.00' in shown_draft.output
    issued = issue_draft(root)
    number = issued['invoice_number']
    assert number == draft['invoice_number']

    opened = []
    monkeypatch.setattr('firmander.cli.main._open_pdf_in_system_viewer', lambda path: opened.append(path))
    show = runner.invoke(app, args('show', number, '--no-open'))
    assert show.exit_code == 0, show.output
    assert 'Issued invoice' in show.output
    assert str(Path(issued['issued_pdf'])) in show.output
    assert '246.00' in show.output
    assert opened == []

    show_and_open = runner.invoke(app, args('show', number, '--open'))
    assert show_and_open.exit_code == 0, show_and_open.output
    assert opened == [Path(issued['issued_pdf'])]

    shown_json = runner.invoke(app, args('show', number, '--format', 'json'))
    assert shown_json.exit_code == 0, shown_json.output
    data = json.loads(shown_json.output)
    assert data['invoice']['invoice_number'] == number
    assert data['issued_pdf'] == issued['issued_pdf']
    assert opened == [Path(issued['issued_pdf'])]  # JSON must not auto-open


def test_invoice_source_without_number_prints_help_not_traceback(runner, sandbox):
    setup_company(runner, sandbox)
    missing = runner.invoke(app, args('source'))
    assert missing.exit_code == 0, missing.output
    assert 'Usage:' in missing.output
    assert 'invoice list' in missing.output
    assert 'Traceback' not in missing.output
    assert 'MissingParameter' not in missing.output


def test_show_old_issued_record_without_pdf(runner, sandbox):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    issued = issue_draft(root)
    record = read_yaml(Path(issued['issued_yaml']))
    basename = f"{record['invoice_number']}_{record['issue_date']}"
    old_path = root / 'documents' / 'issued' / basename / f'{basename}.yaml'
    write_yaml(old_path, record, create_only=True)
    ensure_checksum(old_path)
    rmtree(root / 'documents' / 'issued' / '2026')
    details = issued_invoice_details(root, record['invoice_number'])
    assert details['issued_pdf'] is None
    res = runner.invoke(app, args('show', record['invoice_number'], '--no-open'))
    assert res.exit_code == 0, res.output
    assert 'PDF is not available' in res.output
    assert 'Issued invoice' in res.output
