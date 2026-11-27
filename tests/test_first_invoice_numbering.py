"""First-invoice onboarding, opt-in draft renumber, crash recovery."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from conftest import make_company
from firmander.cli.main import app
from firmander.core.company import company_doc
from firmander.core.errors import FirmanderError
from firmander.core.invoices import current_draft, issue_draft, new_draft
from firmander.core.numbering import configure_numbering, recover_pending_numbering
from firmander.core.storage import read_yaml, write_yaml
from test_info_numbering import payload, with_customer
from test_invoices import setup_company


def _editor_changing_number_format(monkeypatch):
    def fake_run(command, check=False):
        file = Path(command[-1])
        doc = read_yaml(file)
        doc['invoicing']['numbering']['years'] = {'2026': {
            'format': 'FA-{YYYY}{NN}', 'first_number': 43,
        }}
        write_yaml(file, doc)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr('firmander.cli.main.subprocess.run', fake_run)


def test_numbering_edit_draft_decline_preserves_all(runner, sandbox, monkeypatch):
    root = make_company(runner, sandbox)
    with_customer(root)
    new_draft(root, payload())
    old_config = (root / 'company.yaml').read_bytes()
    old_draft = current_draft(root)
    _editor_changing_number_format(monkeypatch)
    result = runner.invoke(app, ['invoice', 'numbering', 'edit'], input='n\n')
    assert result.exit_code != 0
    assert 'FV-2026-0001' in result.output
    assert 'FA-202643' in result.output
    assert (root / 'company.yaml').read_bytes() == old_config
    assert current_draft(root) == old_draft
    assert not (root / '.firmander' / 'numbering-change.yaml').exists()


def test_numbering_edit_draft_accept_then_issue(runner, sandbox, monkeypatch):
    root = setup_company(runner, sandbox)
    new_draft(root, payload())
    _editor_changing_number_format(monkeypatch)
    result = runner.invoke(app, ['invoice', 'numbering', 'edit'], input='y\n')
    assert result.exit_code == 0, result.output
    draft = current_draft(root)
    assert draft['invoice_number'] == 'FA-202643'
    assert draft['sequence'] == 43
    assert draft['number_format'] == 'FA-{YYYY}{NN}'
    assert (root / 'drafts' / 'FA-202643.draft.yaml').is_file()
    assert not (root / 'drafts' / 'FV-2026-0001.draft.yaml').exists()
    assert issue_draft(root)['invoice_number'] == 'FA-202643'
    assert (root / 'numbering' / 'issued.yaml').exists()


def test_issued_invoice_number_is_immutable_even_with_approval(runner, sandbox):
    root = setup_company(runner, sandbox)
    new_draft(root, payload())
    original = issue_draft(root)
    before = (root / 'company.yaml').read_bytes()
    with pytest.raises(FirmanderError) as exc:
        configure_numbering(root, 2026, 'FA-{YYYY}{NN}', 43, allow_draft_renumber=True)
    assert exc.value.code == 'NUMBER_FORMAT_LOCKED'
    assert (root / 'company.yaml').read_bytes() == before
    assert original['invoice_number'] == 'FV-2026-0001'


def test_recover_pending_renumber_after_io_failure(runner, sandbox, monkeypatch):
    root = make_company(runner, sandbox)
    with_customer(root)
    new_draft(root, payload())
    import firmander.core.numbering as numbering
    real_write = numbering.write_yaml
    failures = {'pending': True}

    def fail_once(path, data, **kwargs):
        if path == root / 'company.yaml' and failures['pending']:
            failures['pending'] = False
            raise OSError('simulated power failure before company write')
        return real_write(path, data, **kwargs)

    monkeypatch.setattr(numbering, 'write_yaml', fail_once)
    with pytest.raises(OSError):
        configure_numbering(root, 2026, 'FA-{YYYY}{NN}', 43, allow_draft_renumber=True)
    assert (root / '.firmander' / 'numbering-change.yaml').exists()
    assert (root / 'drafts' / 'FA-202643.draft.yaml').exists()
    recover_pending_numbering(root)
    assert not (root / '.firmander' / 'numbering-change.yaml').exists()
    assert current_draft(root)['invoice_number'] == 'FA-202643'
    assert len(list((root / 'drafts').glob('*.draft.yaml'))) == 1


def test_first_invoice_asks_numbering_and_start_before_items(runner, sandbox, monkeypatch):
    root = setup_company(runner, sandbox)
    monkeypatch.setattr('firmander.cli.main._offer_initial_numbering', lambda _, __: True)
    # No year question: issue date already established the year.
    answers = '\n'.join([
        'partner', '2026-11-08',
        'y',  # configure numbering
        '3', '2026/{NNNN}', '43', 'y', 'y',
        '', '',  # supply, due
        'Konzultácie', 'h', '2', '50', '0', 'f',
    ]) + '\n'
    result = runner.invoke(app, ['invoice', 'new'], input=answers)
    assert result.exit_code == 0, result.output
    assert result.output.index('First invoice: current proposed number') < result.output.index('Invoice items:')
    assert '2026/0043' in result.output
    assert current_draft(root)['invoice_number'] == '2026/0043'
    assert company_doc(root)['invoicing']['numbering']['years']['2026']['first_number'] == 43


def test_first_invoice_decline_keeps_default_number(runner, sandbox, monkeypatch):
    root = setup_company(runner, sandbox)
    monkeypatch.setattr('firmander.cli.main._offer_initial_numbering', lambda _, __: True)
    answers = '\n'.join(['partner', '2026-11-08', 'n', '', '',
                         'Service', 'h', '1', '100', '0', 'f']) + '\n'
    result = runner.invoke(app, ['invoice', 'new'], input=answers)
    assert result.exit_code == 0, result.output
    assert current_draft(root)['invoice_number'] == 'FV-2026-0001'


def test_preconfigured_numbering_skips_initial_question(runner, sandbox):
    root = setup_company(runner, sandbox)
    configure_numbering(root, 2026, 'FA-{YYYY}{NN}', 43)
    # There are no issued invoices, but the user explicitly configured 2026.
    from firmander.cli.main import _offer_initial_numbering
    assert not _offer_initial_numbering(root, 2026)
