from __future__ import annotations

import pytest
from typer.testing import CliRunner

from firmander.cli.main import app


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    monkeypatch.delenv("FIRMANDER_DATA_DIR", raising=False)
    return tmp_path


def make_company(runner, sandbox, company="sro", data_dir=None, name="Example s.r.o."):
    args = ["init", "--company", company, "--name", name, "--non-interactive"]
    if data_dir:
        args += ["--data-dir", str(data_dir)]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    return sandbox / "xdg-data" / "firmander" / company if data_dir is None else data_dir
