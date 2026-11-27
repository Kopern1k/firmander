"""Regression: Typer 0.26+ runs without the separate `click` distribution."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest


def test_cli_does_not_need_external_click_with_internal_typer_backend():
    """Block imports of external click and launch the real CLI path in a child.

    Older Typer versions legitimately depend on click and are not the target.
    """
    import typer

    if not hasattr(typer, "_click"):
        # Existence of this attribute is not guaranteed by Typer's public API.
        try:
            import typer._click  # noqa: F401
        except ImportError:
            pytest.skip("Installed Typer uses external Click")

    source_root = Path(__file__).resolve().parents[1] / "src"
    script = '''
import builtins
import sys
old_import = builtins.__import__
def no_click(name, *args, **kwargs):
    if name == 'click' or name.startswith('click.'):
        raise ModuleNotFoundError("No module named 'click'")
    return old_import(name, *args, **kwargs)
builtins.__import__ = no_click
sys.path.insert(0, sys.argv[1])
from firmander.cli.main import main
sys.argv = ['firmander', 'init']
main()
'''
    result = subprocess.run(
        [sys.executable, "-c", script, str(source_root)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 2, result.stderr
    assert 'Missing required option: --company' in result.stderr
    assert 'Traceback' not in result.stderr
    assert 'No module named' not in result.stderr


def test_version_reports_current_alpha(monkeypatch, capsys):
    from firmander.cli.main import main
    monkeypatch.setattr(sys, "argv", ["firmander", "--version"])
    main()
    assert capsys.readouterr().out.strip() == "Firmander 0.1.0a22"
