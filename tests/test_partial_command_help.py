"""Incomplete *command groups* show available actions, without an error."""

from __future__ import annotations

import sys

import pytest

from firmander.cli.main import app, main


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ([], "Firmander: local-first business toolkit"),
        (["company"], "Manage isolated company profiles"),
        (["customer"], "Manage customers"),
        (["config"], "Show global configuration"),
        (["invoice"], "Invoice drafts and local records"),
        (["service"], "Reusable invoice line templates"),
        (["unit"], "Company-local invoice units"),
        (["--lang", "sk", "invoice"], "Invoice drafts and local records"),
    ],
)
def test_main_partial_command_prints_help_successfully(monkeypatch, capsys, command, expected):
    monkeypatch.setattr(sys, "argv", ["firmander", *command])
    main()  # no SystemExit or traceback expected
    captured = capsys.readouterr()
    assert expected in captured.out
    assert "--help" in captured.out
    assert "Commands" in captured.out
    assert captured.err == ""
    assert "Traceback" not in captured.out


@pytest.mark.parametrize("command", ["company", "customer", "config", "invoice", "service", "unit"])
def test_runner_partial_command_exits_zero(runner, sandbox, command):
    result = runner.invoke(app, [command])
    assert result.exit_code == 0, result.output
    assert "--help" in result.output
    assert "Traceback" not in result.output
    assert "ERROR" not in result.output


def test_unknown_command_is_still_an_error(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["firmander", "invoice", "does-not-exist"])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    captured = capsys.readouterr()
    assert "No such command" in captured.err
    assert "invoice --help" in captured.err
    assert "Traceback" not in captured.out + captured.err
