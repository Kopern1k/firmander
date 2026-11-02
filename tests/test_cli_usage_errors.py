"""Real CLI entrypoint must not render Rich tracebacks for user input errors."""

from __future__ import annotations

import sys

import pytest

from firmander.cli.main import main


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (["init"], "Missing required option: --company"),
        (["init", "--wat"], "No such option: --wat"),
        (["init", "--company"], "requires an argument"),
        (["company", "attach", "--company", "sro"], "Missing required option: --data-dir"),
    ],
)
def test_invalid_cli_usage_is_short_error(monkeypatch, capsys, arguments, expected):
    monkeypatch.setattr(sys, "argv", ["firmander", *arguments])
    with pytest.raises(SystemExit) as err:
        main()
    assert err.value.code == 2
    captured = capsys.readouterr()
    assert expected in captured.err
    assert "ERROR [CLI_USAGE]" in captured.err
    assert "Traceback" not in captured.out + captured.err
    assert "╭" not in captured.out + captured.err
    assert "╰" not in captured.out + captured.err


def test_help_still_succeeds(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["firmander", "init", "--help"])
    main()
    captured = capsys.readouterr()
    assert "--company" in captured.out
    assert not captured.err
