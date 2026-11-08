"""Interrupted prompts must fail cleanly without Rich tracebacks."""

from __future__ import annotations

import sys

import pytest
from firmander.cli.main import TyperAbort

from firmander.cli.main import main
from firmander.core.config import load_registry


def _invoke_main(monkeypatch, capsys, arguments, *, prompt_exception=None):
    monkeypatch.setattr(sys, "argv", ["firmander", *arguments])
    if prompt_exception is not None:
        def interrupted_prompt(*args, **kwargs):
            raise prompt_exception
        monkeypatch.setattr("firmander.cli.main.typer.prompt", interrupted_prompt)
    with pytest.raises(SystemExit) as exc:
        main()
    captured = capsys.readouterr()
    assert "Operation cancelled." in captured.err
    assert "Traceback" not in captured.out + captured.err
    assert "╭" not in captured.out + captured.err
    assert "╰" not in captured.out + captured.err
    return exc.value.code


def test_interrupt_init_at_first_prompt(monkeypatch, capsys, sandbox):
    assert _invoke_main(monkeypatch, capsys, ["init", "--company", "fresh"],
                        prompt_exception=TyperAbort()) == 130
    assert not (sandbox / "xdg-data" / "firmander" / "fresh").exists()
    assert load_registry()["companies"] == {}


def test_interrupt_existing_unregistered_company_prompt(monkeypatch, capsys, sandbox, runner):
    # Set up valid on-disk company data but no entry in the global registry.
    # This is exactly the branch seen in the reported traceback.
    from firmander.core.config import config_path
    from firmander.core.storage import write_yaml
    from conftest import make_company
    root = make_company(runner, sandbox, company="test_sro")
    config = load_registry()
    config["companies"].pop("test_sro")
    write_yaml(config_path(), config)
    code = _invoke_main(monkeypatch, capsys, ["init", "--company", "test_sro"],
                        prompt_exception=TyperAbort())
    assert code == 130
    assert (root / "company.yaml").exists()
    assert load_registry()["companies"] == {}


def test_interactive_eof_has_no_traceback(monkeypatch, capsys, sandbox):
    # In Typer 0.26 prompt reads EOF as an Abort, indistinguishable from Ctrl+C.
    import io
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    code = _invoke_main(monkeypatch, capsys, ["init", "--company", "fresh"])
    assert code == 130
    assert load_registry()["companies"] == {}




def test_abort_at_remove_confirmation_does_not_archive(monkeypatch, capsys, sandbox, runner):
    from conftest import make_company
    root = make_company(runner, sandbox, company="test_sro")
    def abort_confirmation(*args, **kwargs):
        raise TyperAbort()
    monkeypatch.setattr("firmander.cli.main.typer.confirm", abort_confirmation)
    code = _invoke_main(monkeypatch, capsys, ["company", "remove", "test_sro"])
    assert code == 130
    assert root.is_dir()
    assert not root.with_name("test_sro.del").exists()
    assert "test_sro" in load_registry()["companies"]


def test_raw_keyboard_interrupt_exits_cleanly(monkeypatch, capsys, sandbox):
    # Ensure the app entrypoint also handles a raw interrupt, not only the
    # Abort exceptions converted by Typer's prompt helpers.
    def interrupted_app(*args, **kwargs):
        raise KeyboardInterrupt
    monkeypatch.setattr("firmander.cli.main.app", interrupted_app)
    assert _invoke_main(monkeypatch, capsys, ["init", "--company", "fresh"]) == 130
    assert load_registry()["companies"] == {}
