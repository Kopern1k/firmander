"""Archiving profile roots to .del and restoring without silent data loss."""

import pytest

from conftest import make_company
from firmander.cli.main import app
from firmander.core.config import archive_company, load_registry, restore_archived_company
from firmander.core.errors import FirmanderError
from firmander.core.storage import read_yaml


def test_remove_moves_full_directory_and_unregisters(runner, sandbox):
    root = make_company(runner, sandbox)
    invoice = root / "documents" / "issued" / "invoice.xml"
    invoice.write_bytes(b"<Invoice>original</Invoice>")
    assert runner.invoke(app, ["company", "use", "sro"]).exit_code == 0
    result = runner.invoke(app, ["company", "remove", "sro", "--yes"])
    assert result.exit_code == 0, result.output
    archive = root.with_name("sro.del")
    assert not root.exists()
    assert (archive / "documents" / "issued" / "invoice.xml").read_bytes() == b"<Invoice>original</Invoice>"
    assert read_yaml(archive / "company.yaml")["company"]["id"] == "sro"
    assert load_registry()["companies"] == {}
    assert load_registry()["default_company"] is None


def test_init_offers_attach_archived_and_restores_original(runner, sandbox):
    root = make_company(runner, sandbox)
    (root / "my-proof.txt").write_text("first version")
    assert runner.invoke(app, ["company", "remove", "sro", "--yes"]).exit_code == 0
    result = runner.invoke(app, ["init", "--company", "sro"], input="a\n")
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    assert (root / "my-proof.txt").read_text() == "first version"
    assert not root.with_name("sro.del").exists()
    assert "sro" in load_registry()["companies"]


def test_init_offers_new_company_keeps_old_archive(runner, sandbox):
    root = make_company(runner, sandbox)
    (root / "my-proof.txt").write_text("old")
    assert runner.invoke(app, ["company", "remove", "sro", "--yes"]).exit_code == 0
    # Choose new; all following fields supplied via flags to avoid irrelevant prompts.
    result = runner.invoke(app, ["init", "--company", "sro", "--name", "New s.r.o."],
                           input="n\nSK\n" + "\n" * 18)
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    assert read_yaml(root / "company.yaml")["company"]["name"] == "New s.r.o."
    assert (root.with_name("sro.del") / "my-proof.txt").read_text() == "old"


def test_noninteractive_archived_requires_new_or_restore(runner, sandbox):
    root = make_company(runner, sandbox)
    assert runner.invoke(app, ["company", "remove", "sro", "--yes"]).exit_code == 0
    result = runner.invoke(app, ["init", "--company", "sro", "--name", "New", "--non-interactive"])
    assert getattr(result.exception, "code", None) == "COMPANY_ARCHIVED"
    assert not root.exists()
    result = runner.invoke(app, ["init", "--company", "sro", "--name", "New", "--new", "--non-interactive"])
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    assert (root / "company.yaml").exists()
    assert (root.with_name("sro.del") / "company.yaml").exists()


def test_remove_again_refuses_replacing_archive_without_separate_confirmation(runner, sandbox):
    root = make_company(runner, sandbox)
    assert runner.invoke(app, ["company", "remove", "sro", "--yes"]).exit_code == 0
    archive = root.with_name("sro.del")
    (archive / "old.txt").write_text("old invoice")
    assert runner.invoke(app, ["init", "--company", "sro", "--name", "Second", "--new", "--non-interactive"]).exit_code == 0
    (root / "new.txt").write_text("new invoice")
    result = runner.invoke(app, ["company", "remove", "sro", "--yes"])
    assert getattr(result.exception, "code", None) == "ARCHIVE_EXISTS"
    assert (archive / "old.txt").read_text() == "old invoice"
    assert (root / "new.txt").read_text() == "new invoice"
    assert "sro" in load_registry()["companies"]


def test_replace_old_archive_requires_explicit_flags_then_replaces(runner, sandbox):
    root = make_company(runner, sandbox)
    assert runner.invoke(app, ["company", "remove", "sro", "--yes"]).exit_code == 0
    archive = root.with_name("sro.del")
    (archive / "old.txt").write_text("old")
    assert runner.invoke(app, ["init", "--company", "sro", "--name", "Second", "--new", "--non-interactive"]).exit_code == 0
    (root / "new.txt").write_text("new")
    result = runner.invoke(app, ["company", "remove", "sro", "--replace-archive"])
    assert getattr(result.exception, "code", None) == "CONFIRMATION_REQUIRED"
    assert (root / "new.txt").exists()
    result = runner.invoke(app, ["company", "remove", "sro", "--yes", "--replace-archive"])
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    assert not (archive / "old.txt").exists()
    assert (archive / "new.txt").read_text() == "new"
    assert not root.exists()
    assert load_registry()["companies"] == {}


def test_interactive_declining_archive_replace_preserves_both(runner, sandbox):
    root = make_company(runner, sandbox)
    assert runner.invoke(app, ["company", "remove", "sro", "--yes"]).exit_code == 0
    assert runner.invoke(app, ["init", "--company", "sro", "--name", "New", "--new", "--non-interactive"]).exit_code == 0
    result = runner.invoke(app, ["company", "remove", "sro"], input="y\nn\n")
    assert result.exit_code == 0, result.output
    assert root.exists()
    assert root.with_name("sro.del").exists()
    assert "sro" in load_registry()["companies"]


def test_restore_explicit_command_and_wrong_alias_guard(runner, sandbox):
    root = make_company(runner, sandbox)
    assert runner.invoke(app, ["company", "remove", "sro", "--yes"]).exit_code == 0
    bad = runner.invoke(app, ["company", "restore", "--company", "wrong", "--data-dir", str(root)])
    assert getattr(bad.exception, "code", None) == "COMPANY_ID_MISMATCH"
    result = runner.invoke(app, ["company", "restore", "--company", "sro", "--data-dir", str(root)])
    assert result.exit_code == 0, result.output
    assert root.exists() and not root.with_name("sro.del").exists()


def test_restore_does_not_overwrite_existing_active_root(runner, sandbox):
    root = make_company(runner, sandbox)
    assert runner.invoke(app, ["company", "remove", "sro", "--yes"]).exit_code == 0
    root.mkdir()
    (root / "something.txt").write_text("must remain")
    with pytest.raises(FirmanderError) as error:
        restore_archived_company("sro", root)
    assert error.value.code == "COMPANY_DIR_EXISTS"
    assert (root / "something.txt").read_text() == "must remain"
    assert root.with_name("sro.del").exists()


def test_custom_data_root_archives_alongside_root(runner, sandbox):
    custom = sandbox / "my-business" / "acme"
    custom.mkdir(parents=True)
    # Init accepts the selected data directory as a root even when pre-created.
    root = make_company(runner, sandbox, data_dir=custom)
    assert runner.invoke(app, ["company", "remove", "sro", "--yes"]).exit_code == 0
    assert not root.exists()
    assert (custom.parent / "acme.del" / "company.yaml").exists()
    assert runner.invoke(app, ["company", "restore", "--company", "sro", "--data-dir", str(custom)]).exit_code == 0
    assert (custom / "company.yaml").exists()


def test_archive_rolls_back_if_registry_write_fails(runner, sandbox, monkeypatch):
    root = make_company(runner, sandbox)
    from firmander.core import config
    original = config.write_yaml
    def fail_config(path, data, **kwargs):
        if path == config.config_path():
            raise OSError("simulated disk failure")
        return original(path, data, **kwargs)
    monkeypatch.setattr(config, "write_yaml", fail_config)
    with pytest.raises(OSError, match="simulated"):
        archive_company("sro")
    assert root.exists() and not root.with_name("sro.del").exists()
    assert "sro" in load_registry()["companies"]


def test_custom_root_recovered_by_id_without_reentering_data_dir(runner, sandbox):
    custom = sandbox / "elsewhere" / "special"
    root = make_company(runner, sandbox, data_dir=custom)
    assert runner.invoke(app, ["company", "remove", "sro", "--yes"]).exit_code == 0
    assert load_registry()["archived_companies"]["sro"] == str(root.with_name("special.del"))
    result = runner.invoke(app, ["init", "--company", "sro"], input="a\n")
    assert result.exit_code == 0, f"{result.output}\n{result.exception}"
    assert (root / "company.yaml").is_file()
    assert load_registry()["archived_companies"].get("sro") is None


def test_restore_old_registry_schema_no_archived_entries(runner, sandbox):
    make_company(runner, sandbox)
    from firmander.core.config import config_path
    from firmander.core.storage import write_yaml
    cfg = load_registry()
    del cfg["archived_companies"]
    write_yaml(config_path(), cfg)
    assert load_registry()["archived_companies"] == {}


def test_failed_replace_restores_both_archives(runner, sandbox, monkeypatch):
    root = make_company(runner, sandbox)
    assert runner.invoke(app, ["company", "remove", "sro", "--yes"]).exit_code == 0
    archive = root.with_name("sro.del")
    (archive / "old.txt").write_text("first")
    assert runner.invoke(app, ["init", "--company", "sro", "--name", "second", "--new", "--non-interactive"]).exit_code == 0
    (root / "new.txt").write_text("second")
    from firmander.core import config
    def fail_config(path, data, **kwargs):
        raise OSError("disk is full")
    monkeypatch.setattr(config, "write_yaml", fail_config)
    with pytest.raises(OSError, match="disk is full"):
        archive_company("sro", replace_archive=True)
    assert (root / "new.txt").read_text() == "second"
    assert (archive / "old.txt").read_text() == "first"
    assert "sro" in load_registry()["companies"]
