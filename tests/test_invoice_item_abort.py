"""Ctrl+C during one line must not lose an otherwise complete invoice wizard."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

from firmander.cli.main import TyperAbort, _invoice_items
from firmander.core.invoices import current_draft
from test_invoices import setup_company


SAMPLE = {'description': 'Existing work', 'unit': 'h', 'quantity': '2',
          'unit_price': '40', 'vat_rate': '0'}


def _stub_review(monkeypatch):
    monkeypatch.setattr('firmander.cli.main._print_invoice_items', lambda *a: None)


def test_first_line_interrupt_retries_instead_of_exiting(monkeypatch, capsys):
    _stub_review(monkeypatch)
    calls = []

    def line(*args, **kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise KeyboardInterrupt()
        return SAMPLE.copy()

    monkeypatch.setattr('firmander.cli.main._invoice_item', line)
    answers = iter(['r', 'f'])
    monkeypatch.setattr('firmander.cli.main.typer.prompt', lambda *a, **kw: next(answers))
    assert _invoice_items(Path('/unused'), {}) == [SAMPLE]
    assert len(calls) == 2
    actual = capsys.readouterr().err
    assert 'položky' in actual.lower() or 'Current invoice item cancelled' in actual


def test_first_line_interrupt_can_abort_whole_wizard(monkeypatch):
    _stub_review(monkeypatch)
    monkeypatch.setattr('firmander.cli.main._invoice_item', lambda *a, **k: (_ for _ in ()).throw(TyperAbort()))
    monkeypatch.setattr('firmander.cli.main.typer.prompt', lambda *a, **kw: 'c')
    with pytest.raises(TyperAbort):
        _invoice_items(Path('/unused'), {})


def test_abort_second_line_preserves_first(monkeypatch):
    _stub_review(monkeypatch)
    counter = iter([SAMPLE.copy(), TyperAbort()])

    def line(*args, **kwargs):
        result = next(counter)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr('firmander.cli.main._invoice_item', line)
    answers = iter(['a', 'f'])
    monkeypatch.setattr('firmander.cli.main.typer.prompt', lambda *a, **kw: next(answers))
    assert _invoice_items(Path('/unused'), {}) == [SAMPLE]


def test_abort_edit_keeps_original_line(monkeypatch):
    _stub_review(monkeypatch)

    def line(*args, existing=None, **kwargs):
        if existing is not None:
            raise KeyboardInterrupt()
        return SAMPLE.copy()

    monkeypatch.setattr('firmander.cli.main._invoice_item', line)
    answers = iter(['e', '1', 'f'])
    monkeypatch.setattr('firmander.cli.main.typer.prompt', lambda *a, **kw: next(answers))
    result = _invoice_items(Path('/unused'), {})
    assert result == [SAMPLE]


@pytest.mark.skipif(os.name != 'posix', reason='PTY Ctrl+C test requires POSIX')
def test_real_ctrl_c_on_price_restarts_only_current_item(runner, sandbox):
    pexpect = pytest.importorskip('pexpect')
    root = setup_company(runner, sandbox, vat_payer=True)
    env = os.environ.copy()
    env.update({'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'src'),
                'TERM': 'xterm', 'LANG': 'en_US.UTF-8'})
    child = pexpect.spawn(sys.executable, ['-m', 'firmander.cli.main', 'invoice', 'new'],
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
        child.sendline('Incomplete work')
        child.expect('Unit')
        child.sendline('h')
        child.expect('Quantity')
        child.sendline('3')
        child.expect(r'Unit price without VAT \(EUR\): ')
        child.send('999')
        time.sleep(0.15)  # readline must be active before the interrupt
        child.sendcontrol('c')
        child.expect('Current invoice item cancelled')
        child.expect('No items yet:')
        child.sendline('r')
        child.expect('Description / service ID')
        child.sendline('Correct work')
        child.expect('Unit')
        child.sendline('h')
        child.expect('Quantity')
        child.sendline('2')
        child.expect('Unit price without VAT')
        child.sendline('50')
        child.expect('VAT rate')
        child.sendline('23')
        child.expect('Save this item as a reusable service?')
        child.sendline('n')
        child.expect('Next:')
        child.sendline('f')
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0, child.before
        item = current_draft(root)['items'][0]
        assert item['description'] == 'Correct work'
        assert item['quantity'] == '2'
        assert item['unit_price'] == '50'
    finally:
        if child.isalive():
            child.close(force=True)
