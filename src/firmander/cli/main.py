"""Local-first CLI. Domain rules live in core; CLI is an adapter."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
from typing import Any, Optional

import typer

from firmander.core.company import (
    company_doc, lifecycle_doc, pause_company, resume_company, status_info,
)
from firmander.core.config import (
    config_path, default_data_dir, load_registry, register_company, resolve_root, set_default,
)
from firmander.core.customers import get_customer, list_customers, save_customer, slugify
from firmander.core.errors import FirmanderError
from firmander.core.storage import read_yaml, write_yaml
from firmander.core.validation import check_company, check_customer, validate_id
from .i18n import configure, tr

app = typer.Typer(no_args_is_help=True, help="Firmander: local-first business toolkit")
company_app = typer.Typer(no_args_is_help=True, help="Manage isolated company profiles")
customer_app = typer.Typer(no_args_is_help=True, help="Manage customers")
config_app = typer.Typer(no_args_is_help=True, help="Show global configuration")
app.add_typer(company_app, name="company")
app.add_typer(customer_app, name="customer")
app.add_typer(config_app, name="config")


@app.callback(invoke_without_command=True)
def app_options(
    ctx: typer.Context,
    company: Optional[str] = typer.Option(None, "--company", help="Company alias"),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir", help="Explicit company data root"),
    lang: str = typer.Option("auto", "--lang", help="CLI language: auto, en, sk"),
    version: bool = typer.Option(False, "--version", is_eager=True, help="Show version and exit"),
) -> None:
    if version:
        typer.echo("Firmander 0.1.0a1")
        raise typer.Exit()
    configure(lang)
    ctx.obj = {"company": company, "data_dir": data_dir}
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())


def root_from(ctx: typer.Context) -> Path:
    return resolve_root(ctx.obj["company"], ctx.obj["data_dir"])


def output(data: Any, fmt: str = "table") -> None:
    if fmt == "json":
        typer.echo(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    elif isinstance(data, dict):
        for k, v in data.items():
            typer.echo(f"{k}: {v}")
    elif isinstance(data, list):
        if not data:
            typer.echo(tr("No records."))
        for row in data:
            typer.echo("  ".join(f"{k}={v}" for k, v in row.items()))
    else:
        typer.echo(str(data))


def edit_yaml(path: Path, validator) -> None:
    """Edit a private temp copy, validate, then commit atomically."""
    original = read_yaml(path)
    fd, temp_name = tempfile.mkstemp(prefix=f"firmander-{path.stem}-", suffix=".yaml")
    temp_path = Path(temp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(path.read_bytes())
        editor = shlex.split(os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi")
        if not editor:
            raise FirmanderError("EDITOR_INVALID", "EDITOR is empty", 2)
        try:
            proc = subprocess.run([*editor, str(temp_path)], check=False)
        except OSError as exc:
            raise FirmanderError("EDITOR_FAILED", f"Editor unavailable: {exc}", 5) from exc
        if proc.returncode != 0:
            raise FirmanderError("EDITOR_FAILED", "Editor failed; no changes written", 5)
        updated = read_yaml(temp_path)
        validator(updated)
        if (original.get("id") or original.get("company", {}).get("id")) != (
            updated.get("id") or updated.get("company", {}).get("id")
        ):
            raise FirmanderError("ID_IMMUTABLE", "Cannot change a document ID", 3)
        # Avoid silent lost updates when another process edited during external editor use.
        from firmander.core.storage import locked
        lockroot = path.parent if path.name == "company.yaml" else path.parent.parent
        with locked(lockroot / ".firmander" / "lock"):
            if read_yaml(path) != original:
                raise FirmanderError("EDIT_CONFLICT", "File changed while editing", 4)
            write_yaml(path, updated)
    finally:
        temp_path.unlink(missing_ok=True)


@app.command("init")
def init(
    company: str = typer.Option(..., "--company", help="Unique local alias"),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir"),
    name: Optional[str] = typer.Option(None, "--name"),
    country: str = typer.Option("SK", "--country"),
    legal_form: str = typer.Option("sro", "--legal-form"),
    ico: Optional[str] = typer.Option(None, "--ico"),
    dic: Optional[str] = typer.Option(None, "--dic"),
    vat_id: Optional[str] = typer.Option(None, "--vat-id"),
    vat_payer: bool = typer.Option(False, "--vat-payer", help="Set VAT payer flag"),
    street: Optional[str] = typer.Option(None, "--street"),
    city: Optional[str] = typer.Option(None, "--city"),
    postal_code: Optional[str] = typer.Option(None, "--postal-code"),
    iban: Optional[str] = typer.Option(None, "--iban"),
    non_interactive: bool = typer.Option(False, "--non-interactive"),
) -> None:
    validate_id(company)
    if not non_interactive:
        name = name or typer.prompt(tr("Company name"))
        ico = ico if ico is not None else typer.prompt("IČO", default="", show_default=False)
        dic = dic if dic is not None else typer.prompt("DIČ", default="", show_default=False)
        vat_id = vat_id if vat_id is not None else typer.prompt("IČ DPH", default="", show_default=False)
        street = street if street is not None else typer.prompt(tr("Street"), default="", show_default=False)
        city = city if city is not None else typer.prompt(tr("City"), default="", show_default=False)
        postal_code = postal_code if postal_code is not None else typer.prompt(tr("Postal code"), default="", show_default=False)
        iban = iban if iban is not None else typer.prompt("IBAN", default="", show_default=False)
    if not name or not name.strip():
        raise FirmanderError("COMPANY_NAME_REQUIRED", "--name is required", 3)
    root = data_dir if data_dir is not None else default_data_dir(company)
    document = {
        "schema_version": 1,
        "company": {
            "id": company, "name": name.strip(), "country": country.upper(),
            "legal_form": legal_form,
            "identifiers": {"company_id": ico or None, "tax_id": dic or None,
                            "vat_id": vat_id or None},
            "tax": {"vat_payer": vat_payer},
            "address": {"street": street or None, "city": city or None,
                        "postal_code": postal_code or None, "country": country.upper()},
            "bank_accounts": ([{"id": "primary", "currency": "EUR", "iban": iban}]
                              if iban else []),
        },
        "invoicing": {
            "currency": "EUR", "language": "sk", "due_days": 14,
            "numbering": {"format": "FV-{YYYY}-{NNNN}", "reset": "yearly"},
        },
    }
    register_company(company, root, document)
    typer.echo(tr("Company initialized.") + f" {company} → {root.expanduser().resolve()}")
    typer.echo(tr("No default company selected automatically."))


# Convenience alias for users who prefer the company subcommand hierarchy.
company_app.command("add")(init)


@company_app.command("list")
def company_list(fmt: str = typer.Option("table", "--format", help="table|json")) -> None:
    reg = load_registry()
    rows = []
    for alias, entry in sorted(reg["companies"].items()):
        root = Path(entry["data_dir"])
        try:
            doc = company_doc(root)
            status = status_info(root)
            rows.append({"id": alias, "name": doc["company"]["name"],
                         "status": status["status"], "data_dir": str(root),
                         "default": alias == reg.get("default_company")})
        except FirmanderError as exc:
            rows.append({"id": alias, "name": "<unavailable>", "status": exc.code,
                         "data_dir": str(root), "default": alias == reg.get("default_company")})
    output(rows, fmt)


@company_app.command("use")
def company_use(company_id: str) -> None:
    set_default(company_id)
    typer.echo(tr("Default company set.") + f" {company_id}")


@company_app.command("clear-default")
def company_clear_default() -> None:
    set_default(None)
    typer.echo(tr("Default company cleared."))


@company_app.command("show")
def company_show(ctx: typer.Context, fmt: str = typer.Option("table", "--format")) -> None:
    output(company_doc(root_from(ctx)), fmt)


@company_app.command("edit")
def company_edit(ctx: typer.Context) -> None:
    edit_yaml(root_from(ctx) / "company.yaml", check_company)
    typer.echo(tr("Company saved."))


@company_app.command("validate")
def company_validate(ctx: typer.Context) -> None:
    root = root_from(ctx)
    warnings = check_company(company_doc(root))
    lifecycle_doc(root)
    typer.echo(tr("Company configuration valid."))
    for warning in warnings:
        typer.echo("WARNING: " + warning)


@company_app.command("status")
def company_status(ctx: typer.Context, fmt: str = typer.Option("table", "--format")) -> None:
    root = root_from(ctx)
    info = {"name": company_doc(root)["company"]["name"], **status_info(root)}
    output(info, fmt)
    if fmt != "json" and info.get("reminder_due"):
        typer.echo(tr("WARNING: Planned business resumption is approaching or overdue."))


@company_app.command("pause")
def company_pause(
    ctx: typer.Context,
    start: str = typer.Option(..., "--from", help="YYYY-MM-DD"),
    until: Optional[str] = typer.Option(None, "--until", help="YYYY-MM-DD"),
    note: Optional[str] = typer.Option(None, "--note"),
) -> None:
    pause_company(root_from(ctx), start, until, note)
    typer.echo(tr("Company profile paused (internal status only)."))


@company_app.command("resume")
def company_resume(
    ctx: typer.Context,
    on: str = typer.Option(..., "--on", help="YYYY-MM-DD"),
) -> None:
    resume_company(root_from(ctx), on)
    typer.echo(tr("Company profile resumed (internal status only)."))


@customer_app.command("add")
def customer_add(
    ctx: typer.Context,
    name: Optional[str] = typer.Option(None, "--name"),
    customer_id: Optional[str] = typer.Option(None, "--id"),
    country: str = typer.Option("SK", "--country"),
    ico: Optional[str] = typer.Option(None, "--ico"),
    vat_id: Optional[str] = typer.Option(None, "--vat-id"),
    street: Optional[str] = typer.Option(None, "--street"),
    city: Optional[str] = typer.Option(None, "--city"),
    postal_code: Optional[str] = typer.Option(None, "--postal-code"),
    non_interactive: bool = typer.Option(False, "--non-interactive"),
) -> None:
    root = root_from(ctx)
    if name is None and not non_interactive:
        name = typer.prompt(tr("Customer name"))
    if not name or not name.strip():
        raise FirmanderError("CUSTOMER_NAME_REQUIRED", "Customer name is required", 3)
    customer_id = customer_id or slugify(name)
    doc = {
        "schema_version": 1, "id": customer_id, "name": name.strip(),
        "address": {"street": street, "city": city, "postal_code": postal_code,
                    "country": country.upper()},
        "identifiers": {"company_id": ico, "vat_id": vat_id},
        "defaults": {"currency": "EUR", "language": "sk", "due_days": 14},
    }
    path = save_customer(root, doc)
    typer.echo(tr("Customer created.") + f" {customer_id} → {path}")


@customer_app.command("list")
def customer_list(ctx: typer.Context, fmt: str = typer.Option("table", "--format")) -> None:
    output(list_customers(root_from(ctx)), fmt)


@customer_app.command("show")
def customer_show(
    ctx: typer.Context, customer_id: str, fmt: str = typer.Option("table", "--format")
) -> None:
    output(get_customer(root_from(ctx), customer_id), fmt)


@customer_app.command("edit")
def customer_edit(ctx: typer.Context, customer_id: str) -> None:
    root = root_from(ctx)
    get_customer(root, customer_id)
    edit_yaml(root / "customers" / f"{customer_id}.yaml", check_customer)
    typer.echo(tr("Customer saved."))


@config_app.command("show")
def config_show(fmt: str = typer.Option("table", "--format")) -> None:
    output({"path": str(config_path()), **load_registry()}, fmt)


def main() -> None:
    try:
        app(standalone_mode=False)
    except FirmanderError as exc:
        typer.echo(f"ERROR [{exc.code}]: {tr(str(exc))}", err=True)
        raise SystemExit(exc.exit_code) from exc
    except typer.Exit as exc:
        raise SystemExit(exc.exit_code) from exc


if __name__ == "__main__":
    main()
