from __future__ import annotations

import json

from firmander.cli.main import app
from conftest import make_company


def test_l10n_sk(runner, sandbox):
    result = runner.invoke(app, ["--lang", "sk", "company", "list"])
    assert result.exit_code == 0
    assert "Žiadne záznamy." in result.output


def test_company_lifecycle_show(runner, sandbox):
    make_company(runner, sandbox)
    result = runner.invoke(app, ["--company", "sro", "company", "status", "--format", "json"])
    assert result.exit_code == 0
    assert json.loads(result.output)["status"] == "active"


def test_customer_create_without_init_fails(runner, sandbox):
    result = runner.invoke(app, ["customer", "add", "--name", "X Corp", "--non-interactive"])
    assert result.exit_code != 0
