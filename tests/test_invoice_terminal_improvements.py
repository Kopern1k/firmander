"""User-reported readline editing, repeatable service saving and English help."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from firmander.cli.main import app, _offer_save_invoice_service
from firmander.core.services_catalog import get_service, list_services
from test_invoices import setup_company


def test_help_is_in_english_even_when_cli_language_is_slovak(runner, sandbox):
    """Help is the programmatic CLI reference; input labels are localized."""
    for args in ([], ['invoice'], ['invoice', 'new'], ['service'],
                 ['service', 'add'], ['invoice', 'numbering', 'setup']):
        english = runner.invoke(app, ['--lang', 'en', *args, '--help'])
        slovak = runner.invoke(app, ['--lang', 'sk', *args, '--help'])
        assert english.exit_code == slovak.exit_code == 0
        assert english.output == slovak.output
        assert 'Usage:' in english.output


def test_save_service_from_invoice_line(monkeypatch, runner, sandbox):
    root = setup_company(runner, sandbox, vat_payer=True)
    answers = iter([True])
    monkeypatch.setattr('firmander.cli.main.typer.confirm', lambda *a, **k: next(answers))
    monkeypatch.setattr('firmander.cli.main.editable_prompt', lambda *a, **k: 'software-development')
    line = {'description': 'Softvérové služby', 'unit': 'h',
            'quantity': '40', 'unit_price': '3000', 'vat_rate': '23'}
    _offer_save_invoice_service(root, line)
    template = get_service(root, 'software-development')
    assert template['description'] == 'Softvérové služby'
    assert template['unit'] == 'h'
    assert template['unit_price'] == '3000'
    assert template['vat_rate'] == '23'
    assert 'quantity' not in template  # quantities are invoice-specific


def test_save_service_opt_out_does_not_write(monkeypatch, runner, sandbox):
    root = setup_company(runner, sandbox)
    monkeypatch.setattr('firmander.cli.main.typer.confirm', lambda *a, **k: False)
    _offer_save_invoice_service(root, {'description': 'Design', 'unit': 'h',
                                      'quantity': '2', 'unit_price': '100', 'vat_rate': '0'})
    assert list_services(root) == []


def test_duplicate_service_can_be_cancelled_without_overwriting(monkeypatch, runner, sandbox):
    root = setup_company(runner, sandbox)
    from firmander.core.services_catalog import add_service
    add_service(root, {'schema_version': 1, 'id': 'design',
                       'description': 'Original', 'unit': 'h',
                       'unit_price': '20', 'vat_rate': '0'})
    confirmations = iter([True, False])  # save? yes; choose another ID? no
    monkeypatch.setattr('firmander.cli.main.typer.confirm', lambda *a, **k: next(confirmations))
    monkeypatch.setattr('firmander.cli.main.editable_prompt', lambda *a, **k: 'design')
    _offer_save_invoice_service(root, {'description': 'Design', 'unit': 'h',
                                      'quantity': '2', 'unit_price': '100', 'vat_rate': '0'})
    assert get_service(root, 'design')['unit_price'] == '20'


@pytest.mark.skipif(os.name != 'posix', reason='PTY editing requires POSIX')
def test_price_field_supports_left_arrow_and_saves_service(runner, sandbox):
    """Real terminal: Left must edit price, never print literal '^[[D'."""
    pexpect = pytest.importorskip('pexpect')
    root = setup_company(runner, sandbox, vat_payer=True)
    env = os.environ.copy()
    env.update({'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'src'),
                'TERM': 'xterm', 'LANG': 'en_US.UTF-8'})
    child = pexpect.spawn(sys.executable,
                          ['-m', 'firmander.cli.main', 'invoice', 'new'],
                          cwd=str(Path(__file__).resolve().parents[1]),
                          env=env, encoding='utf-8', timeout=12, echo=False)
    try:
        child.expect('Customer')
        child.sendline('partner')
        child.expect('Issue date')
        child.sendline('2026-11-08')
        child.expect('Configure numbering for your first invoice?')
        child.sendline('n')
        child.expect('Supply date')
        child.sendline('')
        child.expect('Due date')
        child.sendline('')
        child.expect('Description / service ID')
        child.sendline('Software development')
        child.expect('Unit')
        child.sendline('h')
        child.expect('Quantity')
        child.sendline('1')
        child.expect('Unit price without VAT')
        child.send('3000*1.05')
        child.send('\x1b[D')   # left before the final '5'
        child.send('\x1b[3~')  # delete '5'
        child.send('6')         # 3000*1.06 = 3180
        child.sendline('')
        child.expect('Calculated unit price:')
        child.expect('3180')
        child.expect('Use this calculated price?')
        child.sendline('y')
        child.expect('VAT rate')
        child.sendline('23')
        child.expect('Save this item as a reusable service?')
        child.sendline('y')
        child.expect('Service ID')
        child.sendline('')  # accept suggested 'software-development'
        child.expect('Service saved')
        child.expect('Next:')
        child.sendline('f')
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0, child.before
        from firmander.core.invoices import current_draft
        assert current_draft(root)['items'][0]['unit_price'] == '3180'
        assert get_service(root, 'software-development')['unit_price'] == '3180'
    finally:
        if child.isalive():
            child.close(force=True)
