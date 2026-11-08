"""User-friendly company selection is deterministic and safe for scripts."""

from __future__ import annotations

import json
import sys
import types

import pytest

from conftest import make_company
from firmander.cli.main import app
from firmander.cli.company_selector import _curses_select
from firmander.core.config import load_registry, resolve_root
from firmander.core.errors import FirmanderError
from firmander.core.storage import write_yaml


def test_only_company_is_used_automatically_without_persisting(runner, sandbox):
    make_company(runner, sandbox)
    result = runner.invoke(app, ["invoice", "list", "--format", "json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == []
    assert resolve_root(None, None).name == "sro"
    assert load_registry()["default_company"] is None
    listed = runner.invoke(app, ["company", "list"])
    assert listed.exit_code == 0
    assert "* sro" in listed.output
    serialized = runner.invoke(app, ["company", "list", "--format", "json"])
    assert json.loads(serialized.output)[0]["default"] is False


def test_multi_company_requires_default_but_explicit_company_works(runner, sandbox):
    make_company(runner, sandbox, "sro")
    make_company(runner, sandbox, "zivnost", name="Zivnost")
    result = runner.invoke(app, ["invoice", "list"])
    assert getattr(result.exception, "code", None) == "COMPANY_REQUIRED"
    assert "company select" in str(result.exception)
    assert runner.invoke(app, ["--company", "zivnost", "invoice", "list"]).exit_code == 0
    assert load_registry()["default_company"] is None


def test_select_default_from_numbered_menu(runner, sandbox):
    make_company(runner, sandbox, "sro")
    make_company(runner, sandbox, "zivnost", name="Zivnost")
    result = runner.invoke(app, ["company", "select", "--simple"], input="2\n")
    assert result.exit_code == 0, result.output
    assert "zivnost" in result.output
    assert load_registry()["default_company"] == "zivnost"
    assert resolve_root(None, None).name == "zivnost"
    assert runner.invoke(app, ["invoice", "list"]).exit_code == 0
    assert runner.invoke(app, ["--company", "sro", "invoice", "list"]).exit_code == 0
    assert resolve_root(None, None).name == "zivnost"  # temporary override didn't persist
    assert "* zivnost" in runner.invoke(app, ["company", "list"]).output


def test_menu_enter_preserves_previously_selected_default(runner, sandbox):
    make_company(runner, sandbox, "sro")
    make_company(runner, sandbox, "zivnost", name="Zivnost")
    assert runner.invoke(app, ["company", "use", "zivnost"]).exit_code == 0
    result = runner.invoke(app, ["company", "select", "--simple"], input="\n")
    assert result.exit_code == 0, result.output
    assert "* 2. zivnost" in result.output
    assert load_registry()["default_company"] == "zivnost"


def test_cancel_does_not_modify_default(runner, sandbox):
    make_company(runner, sandbox, "sro")
    make_company(runner, sandbox, "zivnost", name="Zivnost")
    assert runner.invoke(app, ["company", "use", "zivnost"]).exit_code == 0
    result = runner.invoke(app, ["company", "select", "--simple"], input="0\n")
    assert result.exit_code == 0
    assert load_registry()["default_company"] == "zivnost"
    result = runner.invoke(app, ["company", "select", "--simple"], input="q\n")
    assert result.exit_code == 0
    assert load_registry()["default_company"] == "zivnost"


def test_simple_menu_retries_bad_number(runner, sandbox):
    make_company(runner, sandbox, "sro")
    make_company(runner, sandbox, "zivnost", name="Zivnost")
    result = runner.invoke(app, ["company", "select", "--simple"], input="3\nxxx\n1\n")
    assert result.exit_code == 0, result.output
    assert "Invalid selection" in result.output
    assert load_registry()["default_company"] == "sro"


def test_direct_selection_and_reset_to_no_default(runner, sandbox):
    make_company(runner, sandbox, "sro")
    make_company(runner, sandbox, "zivnost", name="Zivnost")
    assert runner.invoke(app, ["company", "select", "sro"]).exit_code == 0
    assert load_registry()["default_company"] == "sro"
    assert runner.invoke(app, ["company", "clear-default"]).exit_code == 0
    with pytest.raises(FirmanderError) as exc:
        resolve_root(None, None)
    assert exc.value.code == "COMPANY_REQUIRED"
    assert load_registry()["default_company"] is None


def test_select_only_company_has_no_interactive_prompt(runner, sandbox):
    make_company(runner, sandbox, "sro")
    result = runner.invoke(app, ["company", "select"])
    assert result.exit_code == 0, result.output
    assert load_registry()["default_company"] == "sro"


def test_no_companies_and_unknown_alias_fail_safely(runner, sandbox):
    result = runner.invoke(app, ["company", "select"])
    assert getattr(result.exception, "code", None) == "NO_COMPANIES"
    make_company(runner, sandbox, "sro")
    result = runner.invoke(app, ["company", "select", "unknown"])
    assert getattr(result.exception, "code", None) == "UNKNOWN_COMPANY"
    assert load_registry()["default_company"] is None


def test_saved_default_is_never_silently_overridden(runner, sandbox):
    make_company(runner, sandbox, "sro")
    config = load_registry()
    config["default_company"] = "missing"
    from firmander.core.config import config_path
    write_yaml(config_path(), config)
    with pytest.raises(FirmanderError) as exc:
        resolve_root(None, None)
    assert exc.value.code == "UNKNOWN_COMPANY"


def test_arrow_key_selection_and_escape_cancel(monkeypatch):
    """Curses render/keys are testable without a real terminal."""
    class Screen:
        def __init__(self, keys):
            self.keys = iter(keys)
            self.lines = []
        def keypad(self, _): pass
        def timeout(self, _): pass
        def erase(self): pass
        def getmaxyx(self): return 15, 80
        def addnstr(self, y, x, text, length, *args):
            self.lines.append((y, text))
        def refresh(self): pass
        def getch(self): return next(self.keys, -1)

    screen = Screen([1002, 10])  # down, enter
    fake = types.SimpleNamespace(
        KEY_UP=1001, KEY_DOWN=1002, KEY_ENTER=1003,
        A_REVERSE=1, A_NORMAL=0, error=RuntimeError,
        curs_set=lambda n: None, wrapper=lambda fn: fn(screen),
    )
    monkeypatch.setitem(sys.modules, "curses", fake)
    choices = [("sro", "SRO s.r.o."), ("zivnost", "Zivnost")]
    assert _curses_select(choices, "sro") == "zivnost"
    assert any("* sro" in label for _, label in screen.lines)

    screen2 = Screen([27])  # Escape
    fake.wrapper = lambda fn: fn(screen2)
    assert _curses_select(choices, "sro") is None

    screen3 = Screen([27, ord("["), ord("B"), 10])  # CSI variant of Down
    fake.wrapper = lambda fn: fn(screen3)
    assert _curses_select(choices, "sro") == "zivnost"


def test_archiving_selected_company_reverts_to_single_company_fallback(runner, sandbox):
    make_company(runner, sandbox, "sro")
    make_company(runner, sandbox, "zivnost", name="Zivnost")
    assert runner.invoke(app, ["company", "select", "sro"]).exit_code == 0
    assert runner.invoke(app, ["company", "remove", "sro", "--yes"]).exit_code == 0
    assert load_registry()["default_company"] is None
    assert resolve_root(None, None).name == "zivnost"
    assert runner.invoke(app, ["invoice", "list"]).exit_code == 0


def test_slovak_numbered_menu_translates_labels(runner, sandbox):
    make_company(runner, sandbox, "sro")
    make_company(runner, sandbox, "zivnost", name="Zivnost")
    result = runner.invoke(app, ["--lang", "sk", "company", "select", "--simple"], input="1\n")
    assert result.exit_code == 0, result.output
    assert "Vyberte predvolenú firmu" in result.output
    assert "Číslo firmy" in result.output
