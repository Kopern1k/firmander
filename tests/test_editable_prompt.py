"""Interactive defaults are real editable readline buffers, not Typer hints."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from conftest import make_company
from firmander.cli.editable_prompt import editable_prompt
from firmander.core.company import company_doc


def test_redirected_input_keeps_typer_defaults(runner, sandbox, monkeypatch):
    # Click's CliRunner must remain non-interactive (JSON/stdin automation).
    from firmander.cli.main import app
    make_company(runner, sandbox)
    result = runner.invoke(app, ['invoice', 'numbering', 'setup'],
                           input='2027\n3\n\n1\ny\ny\n')
    assert result.exit_code == 0, result.output
    assert 'FV-2027-0001' in result.output


def test_no_default_uses_existing_typer_prompt(monkeypatch):
    import firmander.cli.editable_prompt as module
    calls = []
    monkeypatch.setattr(module.typer, 'prompt', lambda *a, **kw: calls.append((a, kw)) or 'text')
    assert editable_prompt('Text') == 'text'
    assert calls == [(('Text',), {})]


@pytest.mark.skipif(os.name != 'posix', reason='readline PTY editing is POSIX-only')
def test_arrow_keys_can_edit_the_existing_invoice_format(runner, sandbox):
    """Real PTY test: Right-arrow and Delete modify the prefilled mask in-place."""
    pexpect = pytest.importorskip('pexpect')
    root = make_company(runner, sandbox)
    # Existing mask begins FV. We change only second letter to A.
    env = os.environ.copy()
    env['PYTHONPATH'] = str(Path(__file__).resolve().parents[1] / 'src')
    env['TERM'] = 'xterm'
    child = pexpect.spawn(
        sys.executable,
        ['-m', 'firmander.cli.main', 'invoice', 'numbering', 'setup'],
        cwd=str(Path(__file__).resolve().parents[1]), env=env,
        encoding='utf-8', timeout=10,
    )
    try:
        child.expect('Year to configure')
        child.sendline('2027')
        child.expect('Selection')
        child.sendline('3')
        child.expect('Number format:')
        # At this point the line is already: FV-{YYYY}-{NNNN}
        child.send('\x01')      # Ctrl+A / Home
        child.send('\x1b[C')    # arrow right, cursor before V
        child.send('\x1b[3~')  # Delete V
        child.send('A')         # FA-{YYYY}-{NNNN}
        child.sendline('')
        child.expect('Starting sequence number')
        child.sendline('')
        child.expect('Start a new sequence each calendar year')
        child.sendline('y')
        child.expect('Save numbering changes')
        child.sendline('y')
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0, child.before
        assert company_doc(root)['invoicing']['numbering']['years']['2027']['format'] == 'FA-{YYYY}-{NNNN}'
    finally:
        if child.isalive():
            child.close(force=True)


@pytest.mark.skipif(os.name != 'posix', reason='readline PTY editing is POSIX-only')
def test_home_delete_removes_prefix_without_retyping_format(runner, sandbox):
    """Actual user case: edit FA-{YYYY}{NN} into {YYYY}{NN}."""
    pexpect = pytest.importorskip('pexpect')
    from firmander.core.storage import read_yaml, write_yaml

    root = make_company(runner, sandbox)
    config = read_yaml(root / 'company.yaml')
    config['invoicing']['numbering']['format'] = 'FA-{YYYY}{NN}'
    write_yaml(root / 'company.yaml', config)
    env = os.environ.copy()
    env['PYTHONPATH'] = str(Path(__file__).resolve().parents[1] / 'src')
    env['TERM'] = 'xterm'
    child = pexpect.spawn(
        sys.executable, ['-m', 'firmander.cli.main', 'invoice', 'numbering', 'setup'],
        cwd=str(Path(__file__).resolve().parents[1]), env=env,
        encoding='utf-8', timeout=10,
    )
    try:
        child.expect('Year to configure')
        child.sendline('2027')
        child.expect('Selection')
        child.sendline('3')
        child.expect('Number format:')
        child.send('\x01')          # Home (Ctrl+A)
        child.send('\x1b[3~' * 3)  # Delete 'F', 'A', '-'
        child.sendline('')
        child.expect('Starting sequence number')
        child.sendline('')
        child.expect('Start a new sequence each calendar year')
        child.sendline('y')
        child.expect('Save numbering changes')
        child.sendline('y')
        child.expect(pexpect.EOF)
        child.close()
        assert child.exitstatus == 0, child.before
        assert company_doc(root)['invoicing']['numbering']['years']['2027']['format'] == '{YYYY}{NN}'
    finally:
        if child.isalive():
            child.close(force=True)

@pytest.mark.skipif(os.name != 'posix', reason='PTY editing requires POSIX')
def test_prefilled_prompt_is_rendered_once_and_still_editable():
    """The readline startup hook must not print a second full prompt."""
    pexpect = pytest.importorskip('pexpect')
    env = os.environ.copy()
    env.update({'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'src'),
                'TERM': 'xterm'})
    from io import StringIO
    captured = StringIO()
    child = pexpect.spawn(
        sys.executable,
        ['-c', 'from firmander.cli.editable_prompt import editable_prompt; '
               'print("RESULT=" + editable_prompt("Unit price", "3618"))'],
        cwd=str(Path(__file__).resolve().parents[1]), env=env,
        encoding='utf-8', timeout=10,
    )
    child.logfile_read = captured
    try:
        child.expect('Unit price: ')
        child.send('\x01')           # home
        child.send('\x1b[3~')       # delete initial 3
        child.send('4')              # now 4618
        child.sendline('')
        child.expect('RESULT=4618')
        child.expect(pexpect.EOF)
        child.close()
        transcript = captured.getvalue()
        assert child.exitstatus == 0, transcript
        # Redrawing the buffer must not print a second copy of the label.
        assert transcript.count('Unit price:') == 1, repr(transcript)
    finally:
        if child.isalive():
            child.close(force=True)
