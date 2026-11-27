"""Issue #A40: interactive invoice selection, year filtering and explicit PDF opening."""

from __future__ import annotations

import json
from pathlib import Path

from firmander.cli.main import app
from firmander.core.invoices import issue_draft, new_draft
from test_invoices import invoice_payload, setup_company


def args(*words):
    return ['--company', 'sro', 'invoice', *words]


def interactive(monkeypatch):
    monkeypatch.setattr('firmander.cli.main._invoice_show_interactive', lambda: True)


def test_empty_show_is_helpful_not_draft_missing(runner, sandbox, monkeypatch):
    setup_company(runner, sandbox)
    interactive(monkeypatch)
    result = runner.invoke(app, args('show'))
    assert result.exit_code == 0, result.output
    assert 'No invoices found.' in result.output
    assert 'DRAFT_NOT_FOUND' not in result.output
    assert 'Traceback' not in result.output


def test_bare_show_interactive_selects_a_draft(runner, sandbox, monkeypatch):
    root = setup_company(runner, sandbox)
    draft = new_draft(root, invoice_payload())
    interactive(monkeypatch)
    result = runner.invoke(app, args('show'), input='1\n')
    assert result.exit_code == 0, result.output
    assert 'Invoices for year 2026:' in result.output
    assert '[Draft]' in result.output
    assert f"Draft (provisional number): {draft['invoice_number']}" in result.output


def test_select_issued_invoice_and_prompt_pdf_no_by_default(runner, sandbox, monkeypatch):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    issued = issue_draft(root)
    interactive(monkeypatch)
    opened = []
    monkeypatch.setattr('firmander.cli.main._open_pdf_in_system_viewer', lambda path: opened.append(path))
    res = runner.invoke(app, args('show'), input='1\n\n')
    assert res.exit_code == 0, res.output
    assert 'Issued invoice' in res.output
    assert 'Open PDF in default viewer?' in res.output
    assert opened == []
    yes = runner.invoke(app, args('show', issued['invoice_number']), input='y\n')
    assert yes.exit_code == 0, yes.output
    assert opened == [Path(issued['issued_pdf'])]


def test_explicit_open_without_prompt_and_no_open(runner, sandbox, monkeypatch):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    issued = issue_draft(root)
    interactive(monkeypatch)
    opened = []
    monkeypatch.setattr('firmander.cli.main._open_pdf_in_system_viewer', lambda path: opened.append(path))
    no = runner.invoke(app, args('show', issued['invoice_number'], '--no-open'))
    assert no.exit_code == 0, no.output
    assert 'Open PDF in default viewer?' not in no.output
    assert opened == []
    yes = runner.invoke(app, args('show', issued['invoice_number'], '--open'))
    assert yes.exit_code == 0, yes.output
    assert 'Open PDF in default viewer?' not in yes.output
    assert opened == [Path(issued['issued_pdf'])]


def test_multiple_years_choose_specific_year(runner, sandbox, monkeypatch):
    root = setup_company(runner, sandbox)
    payload_2025 = invoice_payload(day='2025-11-08')
    payload_2025['due_date'] = '2025-11-22'
    payload_2025['supply_date'] = '2025-10-31'
    new_draft(root, payload_2025)
    old = issue_draft(root)
    payload_2026 = invoice_payload(day='2026-11-08')
    payload_2026['due_date'] = '2026-11-22'
    payload_2026['supply_date'] = '2026-10-31'
    new_draft(root, payload_2026)
    recent = issue_draft(root)
    interactive(monkeypatch)
    # Year, item index, PDF prompt = no.
    res = runner.invoke(app, args('show'), input='2025\n1\nn\n')
    assert res.exit_code == 0, res.output
    assert 'Available years: 2025, 2026' in res.output
    assert 'Invoices for year 2025' in res.output
    assert f"Issued invoice: {old['invoice_number']}" in res.output
    assert f"Issued invoice: {recent['invoice_number']}" not in res.output


def test_year_filter_bypasses_year_question(runner, sandbox, monkeypatch):
    root = setup_company(runner, sandbox)
    payload_2025 = invoice_payload(day='2025-11-08')
    payload_2025['due_date'] = '2025-11-22'
    payload_2025['supply_date'] = '2025-10-31'
    new_draft(root, payload_2025)
    old = issue_draft(root)
    payload_2026 = invoice_payload(day='2026-11-08')
    payload_2026['due_date'] = '2026-11-22'
    payload_2026['supply_date'] = '2026-10-31'
    new_draft(root, payload_2026)
    newer = issue_draft(root)
    interactive(monkeypatch)
    res = runner.invoke(app, args('show', '--year', '2025', '--no-open'), input='1\n')
    assert res.exit_code == 0, res.output
    assert 'Invoice year' not in res.output
    assert f"Issued invoice: {old['invoice_number']}" in res.output
    assert newer['invoice_number'] not in res.output
    missing = runner.invoke(app, args('show', '--year', '2024'))
    assert missing.exit_code == 0, missing.output
    assert 'No invoices for year 2024' in missing.output


def test_noninteractive_show_lists_and_json_never_opens(runner, sandbox, monkeypatch):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    issued = issue_draft(root)
    opened = []
    monkeypatch.setattr('firmander.cli.main._open_pdf_in_system_viewer', lambda path: opened.append(path))
    out = runner.invoke(app, args('show'))
    assert out.exit_code == 0, out.output
    assert issued['invoice_number'] in out.output
    assert 'Use invoice show NUMBER' in out.output
    assert 'Select invoice' not in out.output
    structured = runner.invoke(app, args('show', '--year', '2026', '--format', 'json'))
    assert structured.exit_code == 0, structured.output
    data = json.loads(structured.output)
    assert len(data) == 1
    assert data[0]['invoice_number'] == issued['invoice_number']
    assert opened == []


def test_invalid_input_reprompts_and_cancel_is_safe(runner, sandbox, monkeypatch):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    interactive(monkeypatch)
    res = runner.invoke(app, args('show'), input='99\n\n')
    assert res.exit_code == 0, res.output
    assert 'Unknown invoice selection' in res.output
    assert 'Draft (provisional number)' not in res.output


def test_slovak_show_prompts(runner, sandbox, monkeypatch):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    interactive(monkeypatch)
    res = runner.invoke(app, ['--lang', 'sk', *args('show')], input='1\n')
    assert res.exit_code == 0, res.output
    assert 'Faktúry za rok 2026' in res.output
    assert 'Vyberte faktúru' in res.output
