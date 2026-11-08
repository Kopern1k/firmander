"""Local-first CLI. Domain rules live in core; CLI is an adapter."""

from __future__ import annotations

import json
import re
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Optional

import typer

# Typer 0.26+ ships an internal Click compatibility layer and does not need
# the separate `click` package. Earlier Typer releases use external Click.
# Import ONLY the exception types from the backend actually used by Typer.
# An unconditional `from click ...` breaks `firmander` on Typer 0.26+ when
# external Click is not installed.
try:
    from typer._click.exceptions import ClickException as TyperClickException
    from typer._click.exceptions import MissingParameter as TyperMissingParameter
    from typer._click.exceptions import Abort as TyperAbort
except ImportError:  # pragma: no cover - compatibility with older Typer
    from click.exceptions import ClickException as TyperClickException
    from click.exceptions import MissingParameter as TyperMissingParameter
    from click.exceptions import Abort as TyperAbort

from firmander.core.invoices import (
    new_draft, inspect_draft, current_draft, update_draft, cancel_draft,
    issue_draft, list_issued,
)
from firmander.core.invoice_models import InvoiceInput, InvoiceLine, calculate, decimal_text
from firmander.core.numbering import next_number
from firmander.core.company import (
    company_doc, lifecycle_doc, pause_company, resume_company, status_info,
)
from firmander.core.config import (
    attach_company, config_path, default_data_dir, find_duplicate_company, load_registry, register_company,
    resolve_root, set_default, archive_company, restore_archived_company, deleted_data_dir,
)
from firmander.core.customers import get_customer, list_customers, slugify
from firmander.core.errors import FirmanderError
from firmander.core.storage import locked, read_yaml, write_yaml
from firmander.core.serialization import load_document
from firmander.core.contact import validate_phone, validate_email, normalize_document_contact
from firmander.core.services.company import create_company
from firmander.core.services.customer import create_customer
from firmander.core.services_catalog import add_service, get_service, list_services
from firmander.core.validation import check_company, check_customer, validate_id
from firmander.core.identifiers import (
    validate_ico, validate_dic, validate_vat_id, validate_iban, validate_bic,
    validate_postal_code,
)
from .i18n import configure, tr
from .company_selector import select_company

app = typer.Typer(no_args_is_help=True, help="Firmander: local-first business toolkit")
company_app = typer.Typer(no_args_is_help=True, help="Manage isolated company profiles")
customer_app = typer.Typer(no_args_is_help=True, help="Manage customers")
config_app = typer.Typer(no_args_is_help=True, help="Show global configuration")
invoice_app = typer.Typer(no_args_is_help=True, help="Invoice drafts and local records")
service_app = typer.Typer(no_args_is_help=True, help="Reusable invoice line templates")
app.add_typer(company_app, name="company")
app.add_typer(customer_app, name="customer")
app.add_typer(config_app, name="config")
app.add_typer(invoice_app, name="invoice")
app.add_typer(service_app, name="service")


@app.callback(invoke_without_command=True)
def app_options(
    ctx: typer.Context,
    company: Optional[str] = typer.Option(None, "--company", help="Company alias"),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir", help="Explicit company data root"),
    lang: str = typer.Option("auto", "--lang", help="CLI language: auto, en, sk"),
    version: bool = typer.Option(False, "--version", is_eager=True, help="Show version and exit"),
) -> None:
    if version:
        typer.echo("Firmander 0.1.0a14")
        raise typer.Exit()
    configure(lang)
    ctx.obj = {"company": company, "data_dir": data_dir}
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())


def localized_error(exc: FirmanderError) -> str:
    """Translate the diagnostic while keeping a stable error code/location."""
    message = str(exc)
    match = re.fullmatch(r"(.*?): Value error, [A-Z_]+: (.*)", message)
    if match:
        return f"{match.group(1)}: {tr(match.group(2))}"
    return tr(message)


# Common country choices for a compact onboarding hint. Other ISO alpha-2
# codes are accepted; country-specific identifier validation currently exists
# only for SK. The full list is intentionally *not* a list of validated countries.
COUNTRY_EXAMPLES = (
    ("SK", "Slovakia"), ("CZ", "Czechia"), ("AT", "Austria"),
    ("DE", "Germany"), ("PL", "Poland"), ("HU", "Hungary"),
    ("FR", "France"), ("IT", "Italy"), ("ES", "Spain"),
    ("NL", "Netherlands"), ("BE", "Belgium"), ("CH", "Switzerland"),
    ("GB", "United Kingdom"),
)


def prompt_country() -> str:
    """Country is the first onboarding answer; '?' lists common ISO codes."""
    typer.echo(tr("Enter '?' to show common country codes."))
    while True:
        proposed = typer.prompt(tr("Country (ISO code)"), default="SK").strip().upper()
        if proposed in ("?", "LIST", "HELP"):
            typer.echo(tr("Common country codes (examples):"))
            for code, name in COUNTRY_EXAMPLES:
                typer.echo(f"  {code}  {tr(name)}")
            typer.echo(tr("Other ISO 3166-1 alpha-2 country codes can also be entered."))
            continue
        if len(proposed) == 2 and proposed.isalpha() and proposed.isascii():
            return proposed
        typer.echo(f"ERROR [COUNTRY_INVALID]: {tr('Country must be a two-letter ISO code.')}", err=True)


def prompt_validated(label: str, validator, *, allow_empty: bool = True) -> str | None:
    """Validate after EACH answer and ask again rather than restarting init.

    Validation lives in core; this is presentation logic only.
    """
    while True:
        raw = typer.prompt(label, default="", show_default=False).strip()
        if not raw and allow_empty:
            return None
        try:
            return validator(raw)
        except FirmanderError as exc:
            typer.echo(f"ERROR [{exc.code}]: {localized_error(exc)}", err=True)
            typer.echo(tr("Please try again."), err=True)



REGISTER_DEFAULTS = {
    "SK": "Obchodný register",
    "CZ": "Obchodní rejstřík",
    "DE": "Handelsregister",
    "AT": "Firmenbuch",
}


def prompt_contact() -> dict[str, str] | None:
    """Optional contact fields, checked before advancing to the next prompt."""
    phone = prompt_validated(tr("Phone (international + prefix)"), validate_phone)
    email = prompt_validated(tr("Contact email"), validate_email)
    return {"phone": phone, "email": email} if phone or email else None


def prompt_registration(country: str) -> dict[str, str] | None:
    """Country-aware labels over a portable register data model.

    Registration is optional at this stage. Display/legal obligations will be
    enforced by the future document/compliance module, not assumed here.
    """
    register_name = typer.prompt(tr("Register name (optional)"), default="", show_default=False).strip()
    if country == "SK":
        prompts = ("Registration court", "Register section", "Register file number")
    elif country == "CZ":
        prompts = ("Registry court", "Register section", "Register file number")
    elif country == "DE":
        prompts = ("Register court", "Register type (HRB/HRA)", "Register number")
    elif country == "AT":
        prompts = ("Register court", "Register section/type (optional)", "Firmenbuch number")
    else:
        prompts = ("Registration authority", "Register section/type (optional)", "Registration number")
    authority, section, entry_number = (
        typer.prompt(tr(label), default="", show_default=False).strip() or None
        for label in prompts
    )
    if not any((register_name, authority, section, entry_number)):
        return None
    return {
        "register_name": register_name or REGISTER_DEFAULTS.get(country),
        "authority": authority,
        "section": section,
        "entry_number": entry_number,
    }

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
        normalize_document_contact(updated)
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
    legal_form: str = typer.Option("sro", "--legal-form"),
    ico: Optional[str] = typer.Option(None, "--ico"),
    dic: Optional[str] = typer.Option(None, "--dic"),
    vat_id: Optional[str] = typer.Option(None, "--vat-id"),
    vat_payer: Optional[bool] = typer.Option(None, "--vat-payer/--no-vat-payer", help="VAT payer status"),
    street: Optional[str] = typer.Option(None, "--street"),
    city: Optional[str] = typer.Option(None, "--city"),
    postal_code: Optional[str] = typer.Option(None, "--postal-code"),
    iban: Optional[str] = typer.Option(None, "--iban"),
    bic: Optional[str] = typer.Option(None, "--bic", help="BIC/SWIFT (8 or 11 characters)"),
    non_interactive: bool = typer.Option(False, "--non-interactive"),
    from_file: Optional[str] = typer.Option(None, "--from", help="Load company YAML/JSON (or - for stdin)"),
    input_format: str = typer.Option("auto", "--input-format", help="auto|yaml|json"),
    new: bool = typer.Option(False, "--new", help="Create a new company instead of restoring its .del archive"),
) -> None:
    validate_id(company)
    # Resolve obvious conflicts before asking for a second set of company details.
    reg = load_registry()
    archived_at = reg["archived_companies"].get(company) if data_dir is None else None
    # Remember non-default company roots after removal so init can find the archive.
    if archived_at and Path(archived_at).name.endswith(".del"):
        remembered_root = Path(archived_at).with_name(Path(archived_at).name[:-4])
    else:
        remembered_root = default_data_dir(company)
    intended_root = (data_dir if data_dir is not None else remembered_root).expanduser().resolve()
    existing_alias = next((alias for alias, entry in reg["companies"].items()
                           if alias == company or Path(entry["data_dir"]).expanduser().resolve() == intended_root), None)
    if existing_alias is not None:
        _handle_existing_company(existing_alias, "alias or data directory", non_interactive)
        return
    if (intended_root / "company.yaml").exists():
        _handle_unregistered_company(company, intended_root, non_interactive)
        return
    archive = deleted_data_dir(intended_root)
    if (archive.exists() or archive.is_symlink()) and not new:
        if not _handle_archived_company(company, intended_root, non_interactive):
            return
    if from_file is not None:
        # Do not silently merge CLI flags and the external document: one source of truth.
        if any(v is not None for v in (name, ico, dic, vat_id, vat_payer, street,
                                       city, postal_code, iban, bic)) or legal_form != "sro":
            raise FirmanderError("INPUT_CONFLICT", "--from cannot be combined with company detail flags", 3)
        document = load_document(from_file, fmt=input_format)
        if not isinstance(document.get("company"), dict):
            raise FirmanderError("COMPANY_SCHEMA_INVALID", "Expected company mapping", 3)
        document["company"].setdefault("id", company)
        check_company(document)
        conflict = find_duplicate_company(load_registry(), company, intended_root, document)
        if conflict:
            _handle_existing_company(conflict[0], conflict[1], non_interactive)
            return
        root = create_company(company, intended_root, document)
        typer.echo(tr("Company initialized.") + f" {company} → {root}")
        typer.echo(tr("A single registered company is used automatically; choose a default if you add more."))
        return
    if input_format != "auto":
        raise FirmanderError("INPUT_FORMAT_INVALID", "--input-format requires --from", 3)
    contact = None
    registration = None
    if not non_interactive:
        country = prompt_country()
        name = name or typer.prompt(tr("Company name"))
        id_label = tr("Company ID (IČO)") if country == "SK" else tr("Company ID")
        tax_label = tr("Tax ID (DIČ)") if country == "SK" else tr("Tax ID")
        vat_label = tr("VAT ID (IČ DPH)") if country == "SK" else tr("VAT ID")
        ico = ico if ico is not None else prompt_validated(
            id_label, lambda v: validate_ico(v, country))
        dic = dic if dic is not None else prompt_validated(
            tax_label, lambda v: validate_dic(v, country))
        vat_id = vat_id if vat_id is not None else prompt_validated(
            vat_label, lambda v: validate_vat_id(v, country))
        street = street if street is not None else typer.prompt(tr("Street"), default="", show_default=False)
        city = city if city is not None else typer.prompt(tr("City"), default="", show_default=False)
        postal_code = postal_code if postal_code is not None else prompt_validated(
            tr("Postal code"), lambda v: validate_postal_code(v, country))
        iban = iban if iban is not None else prompt_validated("IBAN", validate_iban)
        bic = bic if bic is not None else (prompt_validated("BIC/SWIFT", validate_bic) if iban else None)
        if vat_payer is None:
            vat_payer = typer.confirm(tr("Is the company a VAT payer?"), default=bool(vat_id))
        contact = prompt_contact()
        registration = prompt_registration(country)
    # Legacy --non-interactive CLI field flags default to SK. Other jurisdictions
    # in automated workflows must specify the country in --from YAML/JSON.
    country = (country if not non_interactive else "SK").upper()
    # The same validators protect unattended CLI use; prompts cannot bypass them.
    ico = validate_ico(ico, country)
    dic = validate_dic(dic, country)
    vat_id = validate_vat_id(vat_id, country)
    postal_code = validate_postal_code(postal_code, country)
    iban = validate_iban(iban)
    bic = validate_bic(bic)
    if vat_payer is None:
        vat_payer = False
    if not name or not name.strip():
        raise FirmanderError("COMPANY_NAME_REQUIRED", "--name is required", 3)
    if bic and not iban:
        raise FirmanderError("BANK_IBAN_REQUIRED", "BIC requires --iban", 3)
    root = intended_root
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
            "bank_accounts": ([{"id": "primary", "currency": "EUR", "iban": iban, "bic": bic}]
                              if iban else []),
            "contact": contact,
            "registration": registration,
        },
        "invoicing": {
            "currency": "EUR", "language": "sk", "due_days": 14,
            "numbering": {"format": "FV-{YYYY}-{NNNN}", "reset": "yearly"},
            "display_contact": True, "display_registration": True,
        },
    }
    check_company(document)
    conflict = find_duplicate_company(load_registry(), company, root, document)
    if conflict:
        _handle_existing_company(conflict[0], conflict[1], non_interactive)
        return
    create_company(company, root, document)
    typer.echo(tr("Company initialized.") + f" {company} → {root.expanduser().resolve()}")
    typer.echo(tr("A single registered company is used automatically; choose a default if you add more."))


def _handle_archived_company(company_id: str, root: Path, non_interactive: bool) -> bool:
    """Return True to continue init with a new company; False to stop."""
    archive = deleted_data_dir(root)
    if not (archive / "company.yaml").is_file():
        raise FirmanderError("ARCHIVE_INVALID", f"Archive exists but has no company.yaml: {archive}", 4)
    from firmander.core.company import company_doc
    stored_id = company_doc(archive)["company"]["id"]
    if stored_id != company_id:
        raise FirmanderError("COMPANY_ID_MISMATCH", f"Archive {archive} belongs to '{stored_id}', not '{company_id}'", 4)
    if non_interactive:
        raise FirmanderError("COMPANY_ARCHIVED", f"Archived company at {archive}. Use 'firmander company restore --company {company_id} --data-dir {root}' or 'firmander init --company {company_id} --new ...'", 4)
    typer.echo(f"{tr('Archived company found at')} {archive}")
    answer = typer.prompt(
        tr("Choose: [a]ttach archived, [n]ew company, [c]ancel"), default="c"
    ).strip().lower()
    if answer in ("a", "attach"):
        restored = restore_archived_company(company_id, root)
        typer.echo(f"{tr('Archived company restored.')} {company_id} → {restored}")
        return False
    if answer in ("n", "new"):
        return True
    if answer in ("c", "cancel"):
        return False
    raise FirmanderError("INVALID_CHOICE", "No changes made; invalid choice", 2)


def _handle_unregistered_company(company_id: str, root: Path, non_interactive: bool) -> None:
    from firmander.core.company import company_doc

    doc = company_doc(root)
    stored_id = doc["company"]["id"]
    if stored_id != company_id:
        raise FirmanderError(
            "COMPANY_ID_MISMATCH",
            f"Data directory contains company '{stored_id}', not '{company_id}'; "
            f"use firmander company attach --company {stored_id} --data-dir {root}", 4
        )
    typer.echo(f"{tr('Company data already exists on disk.')} {root}")
    if non_interactive:
        raise FirmanderError(
            "COMPANY_EXISTS", f"Unregistered existing company data at {root}. "
            f"Use 'firmander company attach --company {company_id} --data-dir {root}'", 4
        )
    answer = typer.prompt(tr("Choose: [a]ttach existing, [e]dit existing, [c]ancel"), default="c")
    answer = answer.strip().lower()
    if answer in ("a", "attach", "e", "edit"):
        attach_company(company_id, root)
        typer.echo(f"{tr('Existing company attached.')} {company_id} → {root}")
        if answer in ("e", "edit"):
            _edit_company_file(root)
    elif answer not in ("c", "cancel"):
        raise FirmanderError("INVALID_CHOICE", "No changes made; invalid choice", 2)


def _handle_existing_company(alias: str, reason: str, non_interactive: bool) -> None:
    message = f"{tr('Company already exists.')} {alias} ({reason})."
    if non_interactive:
        raise FirmanderError(
            "COMPANY_EXISTS",
            message + f" Edit: firmander --company {alias} company edit; "
            f"remove profile: firmander company remove {alias} (documents kept).", 4
        )
    typer.echo(message)
    selection = typer.prompt(
        tr("Choose: [e]dit existing, [r]emove to .del, [c]ancel"),
        default="c", show_default=True
    ).strip().lower()
    if selection in ("e", "edit"):
        entry = load_registry()["companies"][alias]
        _edit_company_file(Path(entry["data_dir"]))
    elif selection in ("r", "remove"):
        _remove_company_interactive(alias)
    elif selection not in ("c", "cancel"):
        raise FirmanderError("INVALID_CHOICE", "No changes made; invalid choice", 2)


def _edit_company_file(root: Path) -> None:
    # Keep creation and legal-identity edits under the same registry lock.
    from firmander.core.config import registry_lock

    with locked(registry_lock()):
        def validate_unique(doc: dict[str, Any]) -> None:
            check_company(doc)
            cfg = load_registry()
            # Exclude the entry being edited from the duplicate scan.
            aliases = [alias for alias, entry in cfg["companies"].items()
                       if Path(entry["data_dir"]).expanduser().resolve() == root.resolve()]
            other = {**cfg, "companies": {alias: entry for alias, entry in cfg["companies"].items()
                                         if alias not in aliases}}
            conflict = find_duplicate_company(other, doc["company"]["id"], root.resolve(), doc)
            if conflict:
                raise FirmanderError("COMPANY_EXISTS", f"Duplicate company identity with {conflict[0]} ({conflict[1]})", 4)
        edit_yaml(root / "company.yaml", validate_unique)
    typer.echo(tr("Company saved."))


# Convenience alias for users who prefer the company subcommand hierarchy.
company_app.command("add")(init)


@company_app.command("attach")
def company_attach(
    company: str = typer.Option(..., "--company", help="Existing company alias"),
    data_dir: Path = typer.Option(..., "--data-dir", help="Existing company data root"),
) -> None:
    attach_company(company, data_dir)
    typer.echo(f"{tr('Existing company attached.')} {company} → {data_dir.expanduser().resolve()}")


def _remove_company_interactive(company_id: str, *, yes: bool = False, replace_archive: bool = False) -> None:
    cfg = load_registry()
    entry = cfg["companies"].get(company_id)
    if entry is None:
        raise FirmanderError("UNKNOWN_COMPANY", f"Unknown company: {company_id}", 2)
    root = Path(entry["data_dir"]).expanduser().resolve()
    archive = deleted_data_dir(root)
    typer.echo(f"{tr('Company data will be moved to')} {archive}")
    if not yes and not typer.confirm(f"{tr('Archive company')} '{company_id}'?", default=False):
        return
    if archive.exists() or archive.is_symlink():
        if not replace_archive:
            if yes:
                raise FirmanderError("ARCHIVE_EXISTS", f"Archive {archive} already exists. To permanently replace it, use --replace-archive --yes", 4)
            typer.echo(tr("WARNING: The previous .del archive will be PERMANENTLY DELETED."))
            if not typer.confirm(tr("Replace previous archive?"), default=False):
                return
            replace_archive = True
    path = archive_company(company_id, replace_archive=replace_archive)
    typer.echo(f"{tr('Company archived at')} {path}")


@company_app.command("remove")
def company_remove(
    company_id: str,
    yes: bool = typer.Option(False, "--yes", help="Confirm archiving the company"),
    replace_archive: bool = typer.Option(False, "--replace-archive", help="Replace existing .del; permanently deletes the previous archive"),
) -> None:
    if replace_archive and not yes:
        raise FirmanderError("CONFIRMATION_REQUIRED", "--replace-archive requires --yes", 2)
    _remove_company_interactive(company_id, yes=yes, replace_archive=replace_archive)


@company_app.command("restore")
def company_restore(
    company: str = typer.Option(..., "--company", help="Company alias to restore"),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir", help="Original active company root"),
) -> None:
    archive_entry = load_registry()["archived_companies"].get(company)
    if data_dir is not None:
        root = data_dir
    elif archive_entry and Path(archive_entry).name.endswith(".del"):
        name = Path(archive_entry).name
        root = Path(archive_entry).with_name(name[:-4])
    else:
        root = default_data_dir(company)
    restored = restore_archived_company(company, root)
    typer.echo(f"{tr('Archived company restored.')} {company} → {restored}")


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
    if fmt == "table":
        only = len(rows) == 1 and reg.get("default_company") is None
        if not rows:
            typer.echo(tr("No records."))
        for row in rows:
            mark = "*" if row["default"] or only else " "
            typer.echo(f"{mark} {row['id']} — {row['name']} ({row['status']})  {row['data_dir']}")
        if rows:
            typer.echo(tr("* = saved default or sole available company"))
    else:
        output(rows, fmt)


def _company_choices() -> list[tuple[str, str]]:
    """Labels are informational only; a corrupt profile must not hide its alias."""
    cfg = load_registry()
    choices = []
    for alias, entry in sorted(cfg["companies"].items()):
        try:
            name = company_doc(Path(entry["data_dir"]))["company"]["name"]
        except (FirmanderError, OSError, KeyError, TypeError, ValueError):
            name = "<unavailable>"
        choices.append((alias, name))
    return choices


@company_app.command("select")
def company_select(
    company_id: Optional[str] = typer.Argument(None, help="Optional alias for non-interactive selection"),
    simple: bool = typer.Option(False, "--simple", help="Use a numbered menu instead of arrow keys"),
) -> None:
    """Choose a saved default company; arrow keys work in normal Linux terminals."""
    cfg = load_registry()
    if not cfg["companies"]:
        raise FirmanderError("NO_COMPANIES", "No registered companies. Run 'firmander init --company ID'.", 2)
    if company_id is None:
        selected = select_company(_company_choices(), cfg.get("default_company"), simple=simple)
        if selected is None:
            typer.echo(tr("Operation cancelled."))
            return
    else:
        selected = company_id
    set_default(selected)
    typer.echo(tr("Default company set.") + f" {selected}")


@company_app.command("use")
def company_use(company_id: str) -> None:
    """Backwards-compatible shortcut: firmander company use ID."""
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
    _edit_company_file(root_from(ctx))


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


def prompt_customer_details(
    *, name: str | None = None, ico: str | None = None,
    vat_id: str | None = None, street: str | None = None,
    city: str | None = None, postal_code: str | None = None,
) -> dict[str, Any]:
    """Interactive customer input shared by `customer add` and `invoice new`."""
    country = prompt_country()
    name = name or typer.prompt(tr("Customer name"))
    id_label = tr("Company ID (IČO)") if country == "SK" else tr("Company ID")
    tax_label = tr("Tax ID (DIČ)") if country == "SK" else tr("Tax ID")
    vat_label = tr("VAT ID (IČ DPH)") if country == "SK" else tr("VAT ID")
    ico = ico if ico is not None else prompt_validated(
        id_label, lambda value: validate_ico(value, country))
    dic = prompt_validated(tax_label, lambda value: validate_dic(value, country))
    vat_id = vat_id if vat_id is not None else prompt_validated(
        vat_label, lambda value: validate_vat_id(value, country))
    street = street if street is not None else typer.prompt(
        tr("Street"), default="", show_default=False)
    city = city if city is not None else typer.prompt(
        tr("City"), default="", show_default=False)
    postal_code = postal_code if postal_code is not None else prompt_validated(
        tr("Postal code"), lambda value: validate_postal_code(value, country))
    contact = prompt_contact()
    return {"country": country, "name": name, "ico": ico, "dic": dic,
            "vat_id": vat_id, "street": street, "city": city,
            "postal_code": postal_code, "contact": contact}


@customer_app.command("add")
def customer_add(
    ctx: typer.Context,
    name: Optional[str] = typer.Option(None, "--name"),
    customer_id: Optional[str] = typer.Option(None, "--id"),
    country: Optional[str] = typer.Option(None, "--country", help="For --non-interactive CLI use; otherwise asked first"),
    ico: Optional[str] = typer.Option(None, "--ico"),
    vat_id: Optional[str] = typer.Option(None, "--vat-id"),
    street: Optional[str] = typer.Option(None, "--street"),
    city: Optional[str] = typer.Option(None, "--city"),
    postal_code: Optional[str] = typer.Option(None, "--postal-code"),
    non_interactive: bool = typer.Option(False, "--non-interactive"),
    from_file: Optional[str] = typer.Option(None, "--from", help="Load customer YAML/JSON (or - for stdin)"),
    input_format: str = typer.Option("auto", "--input-format", help="auto|yaml|json"),
) -> None:
    root = root_from(ctx)
    if from_file is not None:
        if any(v is not None for v in (name, ico, vat_id, street, city, postal_code, country)):
            raise FirmanderError("INPUT_CONFLICT", "--from cannot be combined with customer detail flags", 3)
        doc = load_document(from_file, fmt=input_format)
        if customer_id is not None and "id" in doc and doc["id"] != customer_id:
            raise FirmanderError("CUSTOMER_ID_MISMATCH", "--id differs from id in customer document", 3)
        if "id" not in doc:
            if customer_id is None:
                if not isinstance(doc.get("name"), str):
                    raise FirmanderError("CUSTOMER_NAME_REQUIRED", "Customer name is required", 3)
                customer_id = slugify(doc["name"])
            doc["id"] = customer_id
        path = create_customer(root, doc)
        typer.echo(tr("Customer created.") + f" {doc['id']} → {path}")
        return
    if input_format != "auto":
        raise FirmanderError("INPUT_FORMAT_INVALID", "--input-format requires --from", 3)

    # Interactive mode always starts with customer country, like 'init'.
    # For scripts use --non-interactive with flags or --from YAML/JSON.
    if not non_interactive:
        if country is not None:
            raise FirmanderError("INPUT_CONFLICT", "Interactive customer creation asks for country first; omit --country", 3)
        customer_details = prompt_customer_details(
            name=name, ico=ico, vat_id=vat_id,
            street=street, city=city, postal_code=postal_code,
        )
        country = customer_details["country"]
        name = customer_details["name"]
        ico = customer_details["ico"]
        dic = customer_details["dic"]
        vat_id = customer_details["vat_id"]
        street = customer_details["street"]
        city = customer_details["city"]
        postal_code = customer_details["postal_code"]
        contact = customer_details["contact"]
    else:
        country = (country or "SK").strip().upper()
        dic = None
        contact = None

    if not name or not name.strip():
        raise FirmanderError("CUSTOMER_NAME_REQUIRED", "Customer name is required", 3)
    # Validate flagged values too: otherwise they would bypass immediate checks.
    ico = validate_ico(ico, country)
    dic = validate_dic(dic, country)
    vat_id = validate_vat_id(vat_id, country)
    postal_code = validate_postal_code(postal_code, country)
    customer_id = customer_id or slugify(name)
    doc = {
        "schema_version": 1, "id": customer_id, "name": name.strip(),
        "address": {"street": street, "city": city, "postal_code": postal_code,
                    "country": country},
        "identifiers": {"company_id": ico, "tax_id": dic, "vat_id": vat_id},
        "defaults": {"currency": "EUR", "language": "sk", "due_days": 14},
        "contact": contact,
    }
    path = create_customer(root, doc)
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




def _validate_vat_prompt(value: str) -> str:
    amount = decimal_text(value, "vat_rate", max_scale=2)
    if Decimal(amount) > 100:
        raise ValueError("VAT rate must be between 0 and 100")
    return amount


def invoice_prompt(label: str, default: str | None, validator) -> str:
    """Validate an invoice answer immediately, without aborting the wizard."""
    while True:
        proposed = (typer.prompt(tr(label), default=default) if default is not None
                    else typer.prompt(tr(label)))
        try:
            return validator(proposed)
        except (FirmanderError, ValueError) as exc:
            typer.echo(f"ERROR [INVOICE_INVALID]: {tr(str(exc))}", err=True)
            typer.echo(tr("Please try again."), err=True)


def last_day_previous_month(day: date) -> date:
    """Previous month's final calendar day, including January/year rollover."""
    return day.replace(day=1) - timedelta(days=1)


def _invoice_customer(root: Path) -> str:
    """Check the customer BEFORE gathering invoice items, offering creation."""
    customers = list_customers(root)
    if not customers:
        typer.echo(tr("No customers registered yet. You can create one now."))
    while True:
        customer_id = typer.prompt(tr("Customer ID (? = list)"))
        customer_id = customer_id.strip()
        if customer_id == "?":
            if not customers:
                typer.echo(tr("No customers registered."))
            else:
                for customer in customers:
                    typer.echo(f"  {customer['id']}  {customer['name']}")
            continue
        try:
            validate_id(customer_id)
        except FirmanderError as exc:
            typer.echo(f"ERROR [{exc.code}]: {localized_error(exc)}", err=True)
            continue
        if any(row['id'] == customer_id for row in customers):
            # Also validate that the file is accessible and correctly formed.
            get_customer(root, customer_id)
            return customer_id
        typer.echo(tr("Customer does not exist:") + f" {customer_id}")
        if not typer.confirm(tr("Create this customer now?"), default=True):
            typer.echo(tr("Choose an existing customer ID or create a new one."))
            continue
        values = prompt_customer_details()
        # The ID chosen at invoice creation is preserved, even if name differs.
        customer_doc = {
            'schema_version': 1, 'id': customer_id, 'name': values['name'].strip(),
            'address': {'street': values['street'], 'city': values['city'],
                        'postal_code': values['postal_code'], 'country': values['country']},
            'identifiers': {'company_id': values['ico'], 'tax_id': values['dic'],
                            'vat_id': values['vat_id']},
            'defaults': {'currency': 'EUR', 'language': 'sk', 'due_days': 14},
            'contact': values['contact'],
        }
        path = create_customer(root, customer_doc)
        typer.echo(tr("Customer created.") + f" {customer_id} → {path}")
        return customer_id


UNITS = (
    ('h', 'hour'), ('pcs', 'pieces'), ('day', 'day'),
    ('kg', 'kilogram'), ('m', 'metre'), ('m2', 'square metre'),
    ('km', 'kilometre'), ('service', 'service'),
)


def _invoice_unit(default: str = 'pcs') -> str:
    while True:
        value = typer.prompt(tr("Unit (? = list)"), default=default).strip()
        if value == '?':
            typer.echo(tr("Common units (other units can also be entered):"))
            for code, label in UNITS:
                typer.echo(f"  {code:8} {tr(label)}")
            continue
        if not value or len(value) > 20:
            typer.echo(tr("Unit must contain 1–20 characters."), err=True)
            continue
        return value


def _invoice_description(root: Path, default: str | None = None) -> tuple[str, dict | None]:
    """A service ID or a list index selects defaults; any other text is a description."""
    catalog = list_services(root)
    while True:
        value = typer.prompt(tr("Description / service ID (? = list)"), default=default) if default else typer.prompt(
            tr("Description / service ID (? = list)"))
        value = value.strip()
        if value == '?':
            if not catalog:
                typer.echo(tr("No predefined services. Use 'firmander service add --from FILE'."))
            else:
                typer.echo(tr("Predefined services:"))
                for i, service in enumerate(catalog, start=1):
                    typer.echo(f"  {i}. {service['id']} — {service['description']}  "
                               f"{service['unit_price']} EUR/{service['unit']}  "
                               f"DPH {service['vat_rate']}%")
            continue
        preset = next((service for service in catalog if service['id'] == value), None)
        if preset is None and value.isdigit() and int(value) in range(1, len(catalog)+1):
            preset = catalog[int(value) - 1]
        if preset:
            return preset['description'], preset
        if not value or len(value) > 500:
            typer.echo(tr("Description must contain 1–500 characters."), err=True)
            continue
        return value, None


def _invoice_item(root: Path, existing: dict | None = None) -> dict:
    original = existing or {}
    description, selected = _invoice_description(root, original.get('description'))
    defaults = selected or original
    unit = _invoice_unit(defaults.get('unit', 'pcs'))
    quantity = invoice_prompt('Quantity', original.get('quantity', '1'),
                              lambda v: decimal_text(v, 'quantity', allow_zero=False))
    unit_price = invoice_prompt('Unit price without VAT (EUR)', defaults.get('unit_price'),
                                lambda v: decimal_text(v, 'unit_price'))
    vat_payer = company_doc(root)['company']['tax']['vat_payer']
    default_rate = defaults.get('vat_rate', None if vat_payer else '0')
    if not vat_payer and default_rate is not None and Decimal(default_rate) > 0:
        typer.echo(tr('This company is not a VAT payer; the catalog VAT rate was ignored.'))
        default_rate = '0'
    def rate_for_company(raw: str) -> str:
        rate = _validate_vat_prompt(raw)
        if not vat_payer and Decimal(rate) > 0:
            raise ValueError('Non-VAT payer cannot invoice VAT')
        return rate
    vat_rate = invoice_prompt('VAT rate (%)', default_rate, rate_for_company)
    try:
        return InvoiceLine.model_validate({
            'description': description, 'unit': unit, 'quantity': quantity,
            'unit_price': unit_price, 'vat_rate': vat_rate,
        }).model_dump()
    except ValueError as exc:
        raise FirmanderError('INVOICE_INVALID', str(exc), 3) from exc


def _print_invoice_items(lines: list[dict], details: dict) -> None:
    """Net line amounts and rate-grouped invoice totals; no false per-line VAT total."""
    totals = calculate(InvoiceInput.model_validate({**details, 'items': lines}))
    typer.echo(tr("Invoice items:"))
    for number, (line, calculated) in enumerate(zip(lines, totals['items']), start=1):
        typer.echo(f"  {number}. {line['description']} | "
                   f"{line['quantity']} {line['unit']} × {line['unit_price']} EUR "
                   f"= {calculated['net']} EUR {tr('(without VAT)')} "
                   f"| DPH {line['vat_rate']}%")
    typer.echo(f"  {tr('Subtotal without VAT')}: {totals['net_total']} EUR")
    typer.echo(f"  {tr('VAT total')}: {totals['vat_total']} EUR")
    typer.echo(f"  {tr('Total with VAT')}: {totals['total']} EUR")


def _invoice_items(root: Path, details: dict) -> list[dict]:
    lines: list[dict] = []
    typer.echo(tr("Invoice items: enter a description or type '?' to browse predefined services."))
    while True:
        if not lines:
            lines.append(_invoice_item(root))
        _print_invoice_items(lines, details)
        action = typer.prompt(tr("Next: [a]dd item, [e]dit item, [d]elete item, [f]inish"),
                              default='f').strip().lower()
        if action in ('f', 'finish', 'n', 'no'):
            return lines
        if action in ('a', 'add', 'y', 'yes'):
            lines.append(_invoice_item(root))
            continue
        if action in ('e', 'edit'):
            index = _invoice_item_number(lines)
            lines[index] = _invoice_item(root, existing=lines[index])
            continue
        if action in ('d', 'delete'):
            index = _invoice_item_number(lines)
            del lines[index]
            continue
        typer.echo(tr("Choose a, e, d or f."), err=True)


def _invoice_item_number(lines: list[dict]) -> int:
    return int(invoice_prompt(tr("Item number"), str(len(lines)),
                              lambda raw: _valid_line_index(raw, len(lines)))) - 1


def _valid_line_index(value: str, count: int) -> str:
    if not value.isdigit() or not 1 <= int(value) <= count:
        raise ValueError(f"Item number must be between 1 and {count}")
    return value


def _valid_service_id(value: str) -> str:
    from firmander.core.models import _slug
    return _slug(value)


def _valid_description(value: str) -> str:
    if not value.strip() or len(value) > 500:
        raise ValueError('Description must contain 1–500 characters.')
    return value.strip()


@service_app.command("list")
def service_list(ctx: typer.Context, fmt: str = typer.Option('table', '--format')) -> None:
    """List reusable services, including prices and tax defaults."""
    items = list_services(root_from(ctx))
    if fmt == 'table':
        if not items:
            typer.echo(tr("No predefined services. Use 'firmander service add --from FILE'."))
        for item in items:
            typer.echo(f"{item['id']:20} {item['description']}  "
                       f"{item['unit_price']} EUR/{item['unit']}  "
                       f"DPH {item['vat_rate']}%")
    else:
        output(items, fmt)


@service_app.command("add")
def service_add(
    ctx: typer.Context,
    from_file: Optional[str] = typer.Option(None, '--from', help='YAML/JSON service file (or - for stdin)'),
    input_format: str = typer.Option('auto', '--input-format'),
) -> None:
    """Add a company-local service template interactively or from YAML/JSON."""
    if from_file is not None:
        data = load_document(from_file, fmt=input_format)
    else:
        if input_format != 'auto':
            raise FirmanderError('INPUT_FORMAT_INVALID', '--input-format requires --from', 3)
        service_id = invoice_prompt('Service ID', None, _valid_service_id)
        description = invoice_prompt('Service description', None, _valid_description)
        unit = _invoice_unit()
        unit_price = invoice_prompt('Unit price without VAT (EUR)', None,
                                    lambda v: decimal_text(v, 'unit_price'))
        vat_rate = invoice_prompt('VAT rate (%)', None, _validate_vat_prompt)
        data = {'schema_version': 1, 'id': service_id, 'description': description,
                'unit': unit, 'unit_price': unit_price, 'vat_rate': vat_rate}
    dest = add_service(root_from(ctx), data)
    typer.echo(tr("Service added.") + f" {dest}")


@service_app.command("show")
def service_show(ctx: typer.Context, service_id: str,
                 fmt: str = typer.Option('table', '--format')) -> None:
    output(get_service(root_from(ctx), service_id), fmt)


@service_app.command("edit")
def service_edit(ctx: typer.Context, service_id: str) -> None:
    root = root_from(ctx)
    get_service(root, service_id)
    def validate(doc: dict) -> None:
        from firmander.core.services_catalog import _parse
        _parse(doc)
    edit_yaml(root / 'services' / f'{service_id}.yaml', validate)
    typer.echo(tr("Service saved."))


@invoice_app.command("numbering")
def invoice_numbering(
    ctx: typer.Context,
    year: int = typer.Option(..., "--year", min=2000, max=2999),
    fmt: str = typer.Option("table", "--format", help="table|json"),
) -> None:
    """Preview next free number. Does not reserve it."""
    root = root_from(ctx)
    from firmander.core.company import company_doc
    number, sequence, mask = next_number(root, company_doc(root), year)
    output({"year": year, "next_invoice_number": number,
            "next_sequence": sequence, "format": mask}, fmt)


@invoice_app.command("new")
def invoice_new(
    ctx: typer.Context,
    from_file: Optional[str] = typer.Option(None, "--from", help="Invoice YAML/JSON (or - for stdin)"),
    input_format: str = typer.Option("auto", "--input-format", help="auto|yaml|json"),
) -> None:
    root = root_from(ctx)
    if from_file:
        source = load_document(from_file, fmt=input_format)
    else:
        if input_format != "auto":
            raise FirmanderError("INPUT_FORMAT_INVALID", "--input-format requires --from", 3)
        today = date.today()
        from firmander.core.validation import date_iso
        due_days = company_doc(root)["invoicing"]["due_days"]
        customer_id = _invoice_customer(root)
        issued_on = invoice_prompt("Issue date (YYYY-MM-DD)", today.isoformat(),
                                   lambda raw: date_iso(raw, "issue_date"))
        # Derive the supply-date default from the selected issue date, not
        # directly from the system clock (important for backdated invoices).
        previous_month = last_day_previous_month(date.fromisoformat(issued_on))
        supplied_on = invoice_prompt("Supply date (YYYY-MM-DD)", previous_month.isoformat(),
                                     lambda raw: date_iso(raw, "supply_date"))
        def validate_due(raw: str) -> str:
            value = date_iso(raw, 'due_date')
            if value < issued_on:
                raise ValueError('Due date must not precede issue date')
            return value
        due_on = invoice_prompt("Due date (YYYY-MM-DD)",
                                (date.fromisoformat(issued_on) + timedelta(days=due_days)).isoformat(),
                                validate_due)
        details = {"schema_version": 1, "customer_id": customer_id,
                   "issue_date": issued_on, "supply_date": supplied_on,
                   "due_date": due_on, "currency": "EUR"}
        lines = _invoice_items(root, details)
        source = {**details, "items": lines}
    draft = new_draft(root, source)
    output({"status": "draft", "invoice_number": draft["invoice_number"],
            "notice": "Provisional number; final only on issue."})


@invoice_app.command("show")
def invoice_show(ctx: typer.Context, fmt: str = typer.Option("table", "--format")) -> None:
    output(current_draft(root_from(ctx)), fmt)


@invoice_app.command("check")
def invoice_check(ctx: typer.Context, fmt: str = typer.Option("table", "--format")) -> None:
    output(inspect_draft(root_from(ctx)), fmt)


@invoice_app.command("edit")
def invoice_edit(
    ctx: typer.Context,
    from_file: Optional[str] = typer.Option(None, "--from", help="Replace draft fields from YAML/JSON"),
    input_format: str = typer.Option("auto", "--input-format"),
) -> None:
    root = root_from(ctx)
    if from_file:
        doc = update_draft(root, load_document(from_file, fmt=input_format))
        output({"status": "draft", "invoice_number": doc["invoice_number"]})
        return
    if input_format != "auto":
        raise FirmanderError("INPUT_FORMAT_INVALID", "--input-format requires --from", 3)
    old = current_draft(root)
    from firmander.core.invoices import _draft_path, _validate_business, _parse
    from firmander.core.invoice_models import InvoiceDraft
    path = _draft_path(root)
    assert path is not None
    def validate_after_edit(doc):
        parsed = _parse(InvoiceDraft, doc)
        for key in ("invoice_number", "sequence", "year", "number_format", "status", "document_type"):
            if getattr(parsed, key) != old[key]:
                raise FirmanderError("INVOICE_FIELD_LOCKED", f"Cannot modify {key}", 3)
        if int(parsed.issue_date[:4]) != old["year"]:
            raise FirmanderError("INVOICE_YEAR_LOCKED", "Cancel and recreate to change year", 3)
        _validate_business(root, parsed)
    edit_yaml(path, validate_after_edit)
    typer.echo(tr("Draft saved."))


@invoice_app.command("cancel")
def invoice_cancel(ctx: typer.Context, yes: bool = typer.Option(False, "--yes")) -> None:
    root = root_from(ctx)
    doc = current_draft(root)
    if yes or typer.confirm(f"{tr('Cancel draft')} {doc['invoice_number']}?", default=False):
        output({"cancelled_draft": cancel_draft(root), "notice": "Provisional number released."})


@invoice_app.command("issue")
def invoice_issue(ctx: typer.Context, yes: bool = typer.Option(False, "--yes")) -> None:
    root = root_from(ctx)
    doc = current_draft(root)
    if not yes and not typer.confirm(
        f"{tr('Finalize invoice locally')} {doc['invoice_number']}? "
        "(YAML only: no PDF, XML or Peppol)", default=False
    ):
        return
    output(issue_draft(root))


@invoice_app.command("list")
def invoice_list(ctx: typer.Context, fmt: str = typer.Option("table", "--format")) -> None:
    output(list_issued(root_from(ctx)), fmt)

@config_app.command("show")
def config_show(fmt: str = typer.Option("table", "--format")) -> None:
    output({"path": str(config_path()), **load_registry()}, fmt)


def main() -> None:
    try:
        app(standalone_mode=False)
    except FirmanderError as exc:
        typer.echo(f"ERROR [{exc.code}]: {localized_error(exc)}", err=True)
        raise SystemExit(exc.exit_code) from exc
    except TyperClickException as exc:
        # A missing or malformed CLI argument is an ordinary user error,
        # not a software failure. Do not expose Python/Rich tracebacks.
        if isinstance(exc, TyperMissingParameter):
            flags = getattr(exc.param, "opts", ())
            if flags:
                message = f"Missing required option: {flags[0]}"
            else:
                message = str(exc)
        else:
            message = str(exc)
        typer.echo(f"ERROR [CLI_USAGE]: {message}", err=True)
        command_path = getattr(getattr(exc, "ctx", None), "command_path", None)
        if command_path:
            typer.echo(f"Try '{command_path} --help' for usage.", err=True)
        raise SystemExit(exc.exit_code) from None
    except (TyperAbort, KeyboardInterrupt):
        # typer.prompt/typer.confirm convert Ctrl+C and EOF into Abort.
        # Abort does not derive from ClickException and standalone_mode=False
        # leaves it uncaught unless we handle it explicitly here.
        typer.echo("\n" + tr("Operation cancelled."), err=True)
        raise SystemExit(130) from None
    except EOFError:
        # Also handle direct reads from stdin outside Typer's prompt helpers.
        typer.echo("\n" + tr("Operation cancelled."), err=True)
        raise SystemExit(1) from None
    except typer.Exit as exc:
        raise SystemExit(exc.exit_code) from None


if __name__ == "__main__":
    main()
