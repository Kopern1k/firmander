"""Local-first CLI. Domain rules live in core; CLI is an adapter."""

from __future__ import annotations

import json
from copy import deepcopy
import re
import os
import sys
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
    issue_draft, list_issued, list_invoices, issued_invoice_input, issued_invoice_details,
    preview_draft_pdf,
)
from firmander.core.invoice_models import InvoiceInput, InvoiceLine, calculate, decimal_text
from firmander.core.price_expression import price_from_input
from firmander.core.units import list_units, add_unit, validate_unit_code
from firmander.core.numbering import (
    next_number, configure_numbering, ensure_numbering_compatible,
    read_issued, render_number, series_for_year, validate_number_format,
    draft_renumber_preview, recover_pending_numbering, save_numbering_company_locked,
)
from firmander.core.company import (
    company_doc, lifecycle_doc, pause_company, resume_company, status_info,
)
from firmander.core.config import (
    attach_company, config_path, default_data_dir, find_duplicate_company, load_registry, register_company,
    resolve_root, set_default, archive_company, restore_archived_company, deleted_data_dir,
)
from firmander.core.customers import get_customer, list_customers, slugify, normalize_customer_id
from firmander.core.errors import FirmanderError
from firmander.core.storage import locked, read_yaml, write_yaml
from firmander.core.serialization import load_document
from firmander.core.contact import validate_phone, validate_email, normalize_document_contact
from firmander.core.services.company import create_company
from firmander.core.services.customer import create_customer
from firmander.core.services_catalog import (
    add_service, get_service, list_services, service_sort, set_service_sort,
)
from firmander.core.validation import check_company, check_customer, validate_id
from firmander.core.identifiers import (
    validate_ico, validate_dic, validate_vat_id, validate_iban, validate_bic,
    validate_postal_code,
)
from .i18n import configure, tr
from .company_selector import select_company
from .editable_prompt import editable_prompt

app = typer.Typer(no_args_is_help=False, help="Firmander: local-first business toolkit")
company_app = typer.Typer(no_args_is_help=False, help="Manage isolated company profiles")
customer_app = typer.Typer(no_args_is_help=False, help="Manage customers")
config_app = typer.Typer(no_args_is_help=False, help="Show global configuration")
invoice_app = typer.Typer(no_args_is_help=False, help="Invoice drafts and local records")
service_app = typer.Typer(no_args_is_help=False, help="Reusable invoice line templates")
unit_app = typer.Typer(no_args_is_help=False, help="Company-local invoice units")
numbering_app = typer.Typer(no_args_is_help=False, help="Inspect or configure invoice number series")
app.add_typer(company_app, name="company")
app.add_typer(customer_app, name="customer")
app.add_typer(config_app, name="config")
app.add_typer(invoice_app, name="invoice")
invoice_app.add_typer(numbering_app, name="numbering")
app.add_typer(service_app, name="service")
app.add_typer(unit_app, name="unit")


def _group_help(ctx: typer.Context) -> None:
    """A bare command group is a request for available actions, not an error.

    ``no_args_is_help=True`` in Typer raises NoArgsIsHelpError even after
    rendering the help when standalone_mode=False. Explicit callbacks avoid
    that exception and give exit status 0 with both Typer's Click backends.
    """
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())


for _group in (company_app, customer_app, config_app, invoice_app,
               service_app, unit_app):
    _group.callback(invoke_without_command=True)(_group_help)


@app.callback(invoke_without_command=True)
def app_options(
    ctx: typer.Context,
    company: Optional[str] = typer.Option(None, "--company", help="Company alias"),
    data_dir: Optional[Path] = typer.Option(None, "--data-dir", help="Explicit company data root"),
    lang: str = typer.Option("auto", "--lang", help="CLI language: auto, en, sk"),
    version: bool = typer.Option(False, "--version", is_eager=True, help="Show version and exit"),
) -> None:
    if version:
        typer.echo("Firmander 0.1.0a40")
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
    root = resolve_root(ctx.obj["company"], ctx.obj["data_dir"])
    recover_pending_numbering(root)
    return root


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


def edit_yaml(path: Path, validator, *, before_commit=None, custom_writer=None) -> None:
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
        if before_commit is not None:
            before_commit(original, updated)
        # Avoid silent lost updates when another process edited during external editor use.
        from firmander.core.storage import locked
        lockroot = path.parent if path.name == "company.yaml" else path.parent.parent
        with locked(lockroot / ".firmander" / "lock"):
            if read_yaml(path) != original:
                raise FirmanderError("EDIT_CONFLICT", "File changed while editing", 4)
            validator(updated)
            if custom_writer is not None:
                custom_writer(original, updated)
            else:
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
            # Company edits must not silently modify issued-number series.
            ensure_numbering_compatible(root, doc)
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
        if customer_id is not None:
            customer_id = normalize_customer_id(customer_id)
        if "id" in doc:
            normalized = normalize_customer_id(doc["id"])
            if customer_id is not None and normalized != customer_id:
                raise FirmanderError("CUSTOMER_ID_MISMATCH", "--id differs from id in customer document", 3)
            doc["id"] = normalized
        else:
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
    if customer_id is not None:
        original_id = customer_id
        customer_id = normalize_customer_id(customer_id)
        if customer_id != original_id:
            typer.echo(tr("Customer ID normalized to:") + f" {customer_id}")
    else:
        customer_id = slugify(name)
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
    customer_id = normalize_customer_id(customer_id)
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
    """Select a customer by legal name or menu number; persist only their stable ID.

    Users should not have to see two unlabeled near-identical names or remember an ID.
    Numeric menu choices, full legal names (case-insensitive), and legacy IDs
    are all supported. Ambiguous names require an explicit menu selection.
    """
    customers = list_customers(root)
    if not customers:
        typer.echo(tr("No customers registered yet. You can create one now."))

    def select_customer(customer: dict[str, Any]) -> str:
        # Verify that the source document can actually be read and validated.
        get_customer(root, customer["id"])
        typer.echo(f"{tr('Selected customer:')} {customer['name']}")
        return customer["id"]

    def show_customers(rows: list[dict[str, Any]], *, show_ids: bool = False) -> None:
        # Show the business name, never two unlabeled near-identical strings.
        # Include the technical ID only when names are duplicated or when
        # the user explicitly needs to disambiguate them.
        counts: dict[str, int] = {}
        for customer in customers:
            key = customer["name"].strip().casefold()
            counts[key] = counts.get(key, 0) + 1
        for customer in rows:
            index = customers.index(customer) + 1
            duplicate = counts[customer["name"].strip().casefold()] > 1
            suffix = f" (ID: {customer['id']})" if duplicate or show_ids else ""
            typer.echo(f"  {index}. {customer['name']}{suffix}")

    while True:
        entered = typer.prompt(tr("Customer (? = list; number, name or ID)")).strip()
        if entered == "?":
            if customers:
                show_customers(customers)
            else:
                typer.echo(tr("No customers registered."))
            continue

        if entered.isdecimal():
            selected_index = int(entered)
            if 1 <= selected_index <= len(customers):
                return select_customer(customers[selected_index - 1])
            typer.echo(tr("Customer selection out of range."), err=True)
            continue

        matching_names = [
            customer for customer in customers
            if customer["name"].strip().casefold() == entered.casefold()
        ]
        if len(matching_names) == 1:
            # A name may be identical to another customer's ID. Do not guess
            # which business the user means when creating a financial record.
            try:
                possible_id = normalize_customer_id(entered)
            except FirmanderError:
                possible_id = None
            conflicting_ids = [
                customer for customer in customers
                if customer["id"] == possible_id and customer != matching_names[0]
            ]
            if conflicting_ids:
                typer.echo(tr("Customer name or ID is ambiguous. Choose an item number:"),
                           err=True)
                show_customers([matching_names[0], *conflicting_ids], show_ids=True)
                continue
            return select_customer(matching_names[0])
        if len(matching_names) > 1:
            typer.echo(tr("Ambiguous customer name. Choose an item number:"), err=True)
            show_customers(matching_names, show_ids=True)
            continue

        # Legacy IDs remain accepted, including case/whitespace normalization.
        # The normalized ID is not shown when the customer is already found.
        entered_as_name = None
        try:
            customer_id = normalize_customer_id(entered)
        except FirmanderError as exc:
            # A legal name such as 'Company s.r.o.' is not a valid technical ID.
            # Accept it as a name when creating a customer; unsafe path-like
            # inputs must never become names or filenames implicitly.
            looks_like_name = (bool(entered) and
                               (any(c in entered for c in '.,&') or not entered.isascii()) and
                               '/' not in entered and '\\' not in entered and
                               not entered.startswith('.') and '..' not in entered)
            if not looks_like_name:
                typer.echo(f"ERROR [{exc.code}]: {localized_error(exc)}", err=True)
                typer.echo(tr("Please try again."), err=True)
                continue
            try:
                customer_id = slugify(entered)
            except FirmanderError as bad_name:
                typer.echo(f"ERROR [{bad_name.code}]: {localized_error(bad_name)}", err=True)
                continue
            entered_as_name = entered

        matching_ids = [customer for customer in customers if customer["id"] == customer_id]
        if matching_ids:
            if entered_as_name is not None:
                # Slug collision: never silently invoice a *different* company
                # merely because the new legal name maps to an existing ID.
                typer.echo(
                    f"ERROR [CUSTOMER_NAME_COLLISION]: "
                    f"{tr('This name maps to an existing ID with a different company name:')} "
                    f"{customer_id} ({matching_ids[0]['name']})",
                    err=True,
                )
                continue
            return select_customer(matching_ids[0])

        typer.echo(tr("Customer does not exist:") + f" {entered}")
        if not typer.confirm(tr("Create this customer now?"), default=True):
            typer.echo(tr("Choose an existing customer or create a new one."))
            continue
        values = prompt_customer_details(name=entered_as_name)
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
        typer.echo(f"{tr('Customer created.')} {values['name'].strip()} "
                   f"(ID: {customer_id}) → {path}")
        return customer_id


@unit_app.command('list')
def unit_list(ctx: typer.Context) -> None:
    """List built-in and company-specific units accepted by the invoice wizard."""
    for number, (code, label) in enumerate(list_units(root_from(ctx)), start=1):
        typer.echo(f"  {number}. {code:8} {tr(label)}")


def _invoice_unit(root: Path, default: str = 'pcs') -> str:
    """Select a numbered unit, or offer to remember a new code in units.yaml."""
    while True:
        units = list_units(root)
        value = typer.prompt(tr("Unit (? = list)"), default=default).strip()
        if value == '?':
            typer.echo(tr("Available units (? = list; enter number or unit code):"))
            for number, (code, label) in enumerate(units, start=1):
                typer.echo(f"  {number}. {code:8} {tr(label)}")
            continue
        if value.isdecimal():
            index = int(value)
            if 1 <= index <= len(units):
                return units[index - 1][0]
            typer.echo(tr('Unit number not found. Choose a number from the list or enter a unit code.'), err=True)
            continue
        try:
            validate_unit_code(value)
        except ValueError as exc:
            typer.echo(f"ERROR [UNIT_INVALID]: {tr(str(exc))}", err=True)
            continue
        if value in dict(units):
            return value
        typer.echo(f"{tr('Unit is not in the list:')} {value}")
        if typer.confirm(tr('Add this unit to your company list?'), default=False):
            try:
                add_unit(root, value)
            except FirmanderError as exc:
                # Do not lose the entered unit if a competing process added it.
                if exc.code != 'UNIT_EXISTS':
                    raise
            typer.echo(f"{tr('Unit saved to company list:')} {value}")
        else:
            typer.echo(tr('Unit used only for this item.'))
        return value


def _invoice_price(default: str | None) -> str:
    """Immediate expression feedback, explicit acceptance and numeric-only storage."""
    while True:
        proposed = editable_prompt(tr('Unit price without VAT (EUR)'), default)
        try:
            result = price_from_input(proposed)
        except ValueError as exc:
            typer.echo(f"ERROR [PRICE_INVALID]: {tr(str(exc))}", err=True)
            typer.echo(tr('Please try again.'), err=True)
            continue
        if result.formula:
            amount = Decimal(result.value)
            display = f"{amount:.2f}" if amount == amount.quantize(Decimal('0.01')) else result.value
            typer.echo(f"{tr('Calculated unit price:')} {display} EUR ({proposed.strip()})")
            if result.rounded:
                typer.echo(tr('Result rounded to 4 decimal places (ROUND_HALF_UP).'))
            if not typer.confirm(tr('Use this calculated price?'), default=True):
                continue
        return result.value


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
    unit = _invoice_unit(root, defaults.get('unit', 'pcs'))
    quantity = invoice_prompt('Quantity', original.get('quantity', '1'),
                              lambda v: decimal_text(v, 'quantity', allow_zero=False))
    unit_price = _invoice_price(defaults.get('unit_price'))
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
        line = InvoiceLine.model_validate({
            'description': description, 'unit': unit, 'quantity': quantity,
            'unit_price': unit_price, 'vat_rate': vat_rate,
        }).model_dump()
    except ValueError as exc:
        raise FirmanderError('INVOICE_INVALID', str(exc), 3) from exc
    # Only manual, newly entered lines are candidates for a new template.
    # Existing service selections already have a catalog entry; editing a line
    # must not unexpectedly save new entries either.
    if existing is None and selected is None and sys.stdin.isatty():
        _offer_save_invoice_service(root, line)
    return line


def _offer_save_invoice_service(root: Path, line: dict) -> None:
    """Optionally save a completed manual line as reusable company-local YAML.

    A failed/duplicate template save must never discard the invoice line.
    The catalog intentionally contains defaults, not a persistent link to
    the invoice line (changing service prices cannot change issued invoices).
    """
    typer.echo(f"{tr('Completed item:')} {line['description']} | "
               f"{line['unit_price']} EUR/{line['unit']} | "
               f"{tr('VAT rate (%)')} {line['vat_rate']}%")
    if not typer.confirm(tr('Save this item as a reusable service?'), default=False):
        return
    try:
        proposed_id = slugify(line['description'])
    except FirmanderError:
        proposed_id = None
    while True:
        raw_id = editable_prompt(tr('Service ID'), proposed_id).strip()
        try:
            service_id = _valid_service_id(raw_id)
        except ValueError as exc:
            typer.echo(f"ERROR [SERVICE_INVALID]: {tr(str(exc))}", err=True)
            typer.echo(tr('Please try again.'), err=True)
            continue
        try:
            path = add_service(root, {
                'schema_version': 1, 'id': service_id,
                'description': line['description'], 'unit': line['unit'],
                'unit_price': line['unit_price'], 'vat_rate': line['vat_rate'],
            })
        except FirmanderError as exc:
            if exc.code == 'ALREADY_EXISTS':
                typer.echo(f"ERROR [SERVICE_EXISTS]: "
                           f"{tr('A service with this ID already exists:')} {service_id}", err=True)
                if not typer.confirm(tr('Choose another service ID?'), default=True):
                    return
                proposed_id = None
                continue
            # Catalog persistence is independent of the invoice. Do not lose
            # the completed line if a service cannot be saved to disk.
            typer.echo(f"ERROR [{exc.code}]: {localized_error(exc)}", err=True)
            return
        typer.echo(f"{tr('Service saved.')}: {path}")
        return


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


def _try_invoice_item(root: Path, existing: dict | None = None) -> dict | None:
    """Ctrl+C inside a line editor cancels only that pending line.

    Typer translates interrupts raised by its prompts into ``Abort``. Our
    readline text-entry helper instead raises ``KeyboardInterrupt``. Catch
    both here (not at the app entrypoint), so a partially edited invoice line
    cannot destroy other lines already entered in this wizard. The completed
    line is committed to ``lines`` only after all its fields validate.
    """
    try:
        return _invoice_item(root, existing=existing)
    except (TyperAbort, KeyboardInterrupt):
        typer.echo("\n" + tr("Current invoice item cancelled; saved items are unchanged."), err=True)
        return None


def _invoice_items(root: Path, details: dict) -> list[dict]:
    lines: list[dict] = []
    typer.echo(tr("Invoice items: enter a description or type '?' to browse predefined services."))
    typer.echo(tr("Press Ctrl+C while entering an item to discard only that item."))
    while True:
        if not lines:
            candidate = _try_invoice_item(root)
            if candidate is None:
                # No valid lines yet: offer another attempt, but do not allow
                # saving an empty invoice. Cancel here aborts the full wizard.
                while True:
                    choice = typer.prompt(tr("No items yet: [r]etry item or [c]ancel invoice"),
                                          default='r').strip().lower()
                    if choice in ('r', 'retry'):
                        break
                    if choice in ('c', 'cancel', 'q', 'quit'):
                        raise TyperAbort()
                    typer.echo(tr("Choose r or c."), err=True)
                continue
            lines.append(candidate)
        _print_invoice_items(lines, details)
        action = typer.prompt(tr("Next: [a]dd item, [e]dit item, [d]elete item, [f]inish"),
                              default='f').strip().lower()
        if action in ('f', 'finish', 'n', 'no'):
            return lines
        if action in ('a', 'add', 'y', 'yes'):
            candidate = _try_invoice_item(root)
            if candidate is not None:
                lines.append(candidate)
            continue
        if action in ('e', 'edit'):
            index = _invoice_item_number(lines)
            candidate = _try_invoice_item(root, existing=lines[index])
            if candidate is not None:
                lines[index] = candidate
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
def service_list(ctx: typer.Context, fmt: str = typer.Option('table', '--format'),
                 sort: Optional[str] = typer.Option(None, '--sort', help='Override ordering: created|name')) -> None:
    """List reusable services, including prices and tax defaults."""
    items = list_services(root_from(ctx), sort=sort)
    if fmt == 'table':
        if not items:
            typer.echo(tr("No predefined services. Use 'firmander service add --from FILE'."))
        for item in items:
            typer.echo(f"{item['id']:20} {item['description']}  "
                       f"{item['unit_price']} EUR/{item['unit']}  "
                       f"DPH {item['vat_rate']}%")
    else:
        output(items, fmt)


@service_app.command("sort")
def service_sort_command(
    ctx: typer.Context,
    by: Optional[str] = typer.Option(None, '--by', help='Persist ordering: created|name'),
) -> None:
    """Choose how services are ordered in lists and invoice item selection."""
    root = root_from(ctx)
    current = service_sort(root)
    if by is None:
        typer.echo(f"{tr('Current service sorting:')} {current}")
        typer.echo(f"  1. {tr('Created (new services last)')}")
        typer.echo(f"  2. {tr('Name (alphabetical by description)')}")
        answer = typer.prompt(tr("Selection"), default='1' if current == 'created' else '2').strip()
        if answer not in ('1', '2'):
            raise FirmanderError('INVALID_CHOICE', 'Choose 1 or 2', 3)
        by = 'created' if answer == '1' else 'name'
    set_service_sort(root, by)
    typer.echo(f"{tr('Service sorting saved:')} {by}")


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
        unit = _invoice_unit(root_from(ctx))
        unit_price = _invoice_price(None)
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
    # Migrate legacy service metadata before opening $EDITOR.
    list_services(root)
    original = get_service(root, service_id)
    def validate(doc: dict) -> None:
        from firmander.core.services_catalog import _parse
        proposed = _parse(doc)
        if proposed.id != service_id:
            raise FirmanderError('SERVICE_ID_MISMATCH', 'Cannot change a service ID by editing YAML', 3)
        if (proposed.created_at != original.get('created_at') or
                proposed.created_seq != original.get('created_seq')):
            raise FirmanderError('SERVICE_METADATA_LOCKED',
                                 'Cannot change created_at or created_seq in service edit', 3)
    edit_yaml(root / 'services' / f'{service_id}.yaml', validate)
    typer.echo(tr("Service saved."))


def _wizard_year(initial: int) -> int:
    """Ask for an invoice year without ending the wizard on a typo."""
    while True:
        raw = typer.prompt(tr("Year to configure"), default=str(initial)).strip()
        if raw.isascii() and raw.isdecimal() and 2000 <= int(raw) <= 2999:
            return int(raw)
        typer.echo(f"ERROR [NUMBER_YEAR_INVALID]: {tr('Enter a year from 2000 to 2999.')}", err=True)


def _wizard_format(current: str, year: int, sequence: int) -> str:
    """Show examples: normal users should not need to know {NNNN} syntax."""
    standard = "FV-{YYYY}-{NNNN}"
    typer.echo(tr("Select invoice number format:"))
    typer.echo(f"  1. {tr('Current format')}: {render_number(current, year, sequence)} ({current})")
    typer.echo(f"  2. {tr('Firmander format')}: {render_number(standard, year, sequence)} ({standard})")
    typer.echo(f"  3. {tr('Custom format')}")
    while True:
        selection = typer.prompt(tr("Selection"), default="1").strip()
        if selection == "1":
            return current
        if selection == "2":
            return standard
        if selection == "3":
            typer.echo(tr("Use {YYYY} for the year and {NNNN} for the padded sequence."))
            while True:
                proposed = editable_prompt(tr("Number format"), default=current).strip()
                try:
                    validate_number_format(proposed)
                except ValueError as exc:
                    typer.echo(f"ERROR [NUMBER_FORMAT_INVALID]: {exc}", err=True)
                    continue
                return proposed
        typer.echo(f"ERROR [INVALID_CHOICE]: {tr('Choose 1, 2 or 3.')}", err=True)


def _wizard_first_number(current: int, year: int) -> int:
    typer.echo(tr("Starting number = first invoice created by Firmander in that year."))
    typer.echo(tr("Example: last invoice from old software ended in 42; enter 43."))
    while True:
        raw = typer.prompt(tr("Starting sequence number"), default=str(current)).strip()
        if raw.isascii() and raw.isdecimal() and 1 <= int(raw) <= 999_999_999:
            return int(raw)
        typer.echo(f"ERROR [NUMBER_FIRST_INVALID]: {tr('Enter a positive sequence number.')}", err=True)


def _numbering_setup(root: Path, default_year: int | None = None, *, fixed_year: bool = False) -> None:
    """Human-friendly transaction: collect, preview, confirm, then persist safely."""
    year = default_year if fixed_year and default_year is not None else _wizard_year(default_year or date.today().year)
    current = company_doc(root)
    mask, first, reset = series_for_year(current, year)
    number, sequence, _ = next_number(root, current, year)
    typer.echo(f"\n{tr('Current next invoice number')}: {number}")
    chosen_format = _wizard_format(mask, year, sequence)
    chosen_first = _wizard_first_number(first, year)
    reset_yearly = typer.confirm(tr("Start a new sequence each calendar year?"),
                                 default=(reset == "yearly"))
    chosen_reset = "yearly" if reset_yearly else "never"
    revised = deepcopy(current)
    spec = revised["invoicing"]["numbering"]
    spec.setdefault("years", {}).setdefault(str(year), {}).update(
        {"format": chosen_format, "first_number": chosen_first}
    )
    spec["reset"] = chosen_reset
    # Preview only — no write. Issued documents are always immutable;
    # the active draft can move to the new *provisional* number with consent.
    ensure_numbering_compatible(root, revised, allow_draft_renumber=True)
    proposed, proposed_sequence, _ = next_number(root, revised, year)
    draft_change = draft_renumber_preview(root, revised)
    typer.echo(f"\n{tr('Proposed next invoice number')}: {proposed}")
    typer.echo(f"{tr('Year')}: {year}")
    typer.echo(f"{tr('Starting sequence number')}: {chosen_first}")
    typer.echo(f"{tr('Reset sequence each year')}: {tr('yes') if reset_yearly else tr('no')}")
    typer.echo(f"{tr('Configuration file')}: {root / 'company.yaml'}")
    if ((chosen_format, chosen_first, chosen_reset) == (mask, first, reset)
            and not draft_change):
        typer.echo(tr("No changes needed."))
        return
    if draft_change:
        typer.echo(f"{tr('Active draft provisional number will change')}: "
                   f"{draft_change['old_number']} → {draft_change['new_number']}")
        if not typer.confirm(tr("Accept draft renumbering?"), default=False):
            typer.echo(tr("No changes saved."))
            return
    if not typer.confirm(tr("Save numbering changes?"), default=False):
        typer.echo(tr("No changes saved."))
        return
    # Revalidate inside the actual storage lock before atomic commit.
    saved, _, _ = configure_numbering(root, year, chosen_format, chosen_first, chosen_reset,
                                     allow_draft_renumber=bool(draft_change))
    typer.echo(tr("Numbering saved.") + f" {saved}")


@numbering_app.callback(invoke_without_command=True)
def invoice_numbering(
    ctx: typer.Context,
    year: Optional[int] = typer.Option(None, "--year", min=2000, max=2999),
    fmt: str = typer.Option("table", "--format", help="table|json"),
) -> None:
    """Show the next number. In a terminal, optionally open the setup wizard."""
    if ctx.invoked_subcommand is not None:
        return
    selected_year = year or date.today().year
    root = root_from(ctx)
    number, sequence, mask = next_number(root, company_doc(root), selected_year)
    output({"year": selected_year, "next_invoice_number": number,
            "next_sequence": sequence, "format": mask,
            "config_file": str(root / "company.yaml"),
            "numbering_state_file": str(root / "numbering" / "issued.yaml")}, fmt)
    if fmt == "table" and sys.stdin.isatty() and sys.stdout.isatty():
        if typer.confirm(tr("Change invoice numbering?"), default=False):
            _numbering_setup(root, selected_year)
    elif fmt == "table":
        typer.echo(tr("To change numbering interactively: firmander invoice numbering setup"))


@numbering_app.command("setup")
def invoice_numbering_setup(
    ctx: typer.Context,
) -> None:
    """Interactively configure invoice numbering, no option names to remember."""
    _numbering_setup(root_from(ctx))


@numbering_app.command("set")
def invoice_numbering_set(
    ctx: typer.Context,
    year: Optional[int] = typer.Option(None, "--year", min=2000, max=2999),
    number_format: Optional[str] = typer.Option(None, "--number-format", help="E.g. 2026/{NNNN}"),
    first_number: Optional[int] = typer.Option(None, "--first-number", min=1, max=999999999),
    reset: Optional[str] = typer.Option(None, "--reset", help="yearly|never"),
) -> None:
    """Configure a year; no options in a terminal opens the guided setup."""
    if number_format is None and first_number is None and reset is None:
        if sys.stdin.isatty():
            _numbering_setup(root_from(ctx), year)
            return
        raise FirmanderError("CLI_USAGE", "For interactive setup use 'firmander invoice numbering setup' in a terminal, or supply --year and a numbering option", 2)
    if year is None:
        raise FirmanderError("CLI_USAGE", "--year is required for scripted numbering changes; interactive alternative: firmander invoice numbering setup", 2)
    root = root_from(ctx)
    result = configure_numbering(root, year, number_format, first_number, reset)
    output({"year": year, "next_invoice_number": result[0], "next_sequence": result[1],
            "format": result[2], "config_file": str(root / "company.yaml")})


@numbering_app.command("edit")
def invoice_numbering_edit(ctx: typer.Context) -> None:
    """Open company.yaml in $EDITOR to edit invoicing.numbering."""
    root = root_from(ctx)
    approved = False

    original_company = company_doc(root)

    def validate(doc: dict) -> None:
        # 'numbering edit' is scoped to numbering only. Use 'company edit'
        # for other fields to avoid accidental unrelated modifications.
        unchanged = deepcopy(original_company)
        proposed = deepcopy(doc)
        unchanged.get("invoicing", {}).pop("numbering", None)
        proposed.get("invoicing", {}).pop("numbering", None)
        if unchanged != proposed:
            raise FirmanderError("NUMBER_EDIT_SCOPE", "Only invoicing.numbering may be edited here; use company edit for other fields", 3)
        ensure_numbering_compatible(root, doc, allow_draft_renumber=True)

    def confirm_draft_change(old: dict, updated: dict) -> None:
        nonlocal approved
        changed = draft_renumber_preview(root, updated)
        if not changed:
            return
        typer.echo(f"{tr('Active draft provisional number will change')}: "
                   f"{changed['old_number']} → {changed['new_number']}")
        if not typer.confirm(tr("Accept draft renumbering?"), default=False):
            raise FirmanderError("NUMBER_CHANGE_CANCELLED", "Draft renumbering not confirmed; no changes saved", 2)
        approved = True

    def commit(old: dict, updated: dict) -> None:
        changed = draft_renumber_preview(root, updated)
        if changed and not approved:
            raise FirmanderError("NUMBER_CHANGE_CANCELLED", "Draft renumbering not confirmed", 2)
        save_numbering_company_locked(root, updated, allow_draft_renumber=approved)

    typer.echo(f"Editing invoicing.numbering in {root / 'company.yaml'}")
    edit_yaml(root / "company.yaml", validate, before_commit=confirm_draft_change,
              custom_writer=commit)
    typer.echo(tr("Company saved."))


def _offer_initial_numbering(root: Path, year: int) -> bool:
    """Only ask on an interactive terminal, before any invoice has been created.

    Any explicit year config indicates the user already made a choice. Piped
    inputs and --from remain deterministic for scripts and existing workflows.
    """
    return (sys.stdin.isatty()
            and str(year) not in company_doc(root)["invoicing"]["numbering"].get("years", {})
            and not read_issued(root)
            and not list((root / "drafts").glob("*.draft.yaml")))


def _handle_active_invoice_draft(ctx: typer.Context, root: Path, *, imported: bool) -> bool:
    """Preflight existing draft *before* collecting customer, dates or items.

    Returns True only if the current draft was explicitly discarded and a new
    invoice may be started. All other interactive actions end `invoice new`.
    --from is non-interactive; it fails immediately with actionable context.
    """
    from firmander.core.invoices import _draft_path

    if _draft_path(root) is None:
        return True
    draft = current_draft(root)
    number = draft["invoice_number"]
    if imported:
        raise FirmanderError(
            "DRAFT_EXISTS",
            f"{tr('An active draft already exists')}: {number}. "
            f"{tr('Use invoice list, invoice show, invoice edit or invoice cancel.')}",
            4,
        )

    typer.echo(f"\n{tr('An active draft already exists')}: {number}")
    typer.echo(f"{tr('Customer')}: {draft['customer_id']}  "
               f"{tr('Issue date')}: {draft['issue_date']}")
    while True:
        choice = typer.prompt(
            tr("Existing draft: [s]how, [e]dit, [i]ssue, [r]emove and start new, [c]ancel"),
            default="c",
        ).strip().lower()
        if choice in {"s", "show"}:
            invoice_show(ctx, number=None, fmt="table", open_viewer=False)
        elif choice in {"e", "edit"}:
            invoice_edit(ctx, from_file=None, input_format="auto")
            return False
        elif choice in {"i", "issue"}:
            invoice_issue(ctx, yes=False, fmt="table")
            return False
        elif choice in {"r", "remove"}:
            if typer.confirm(
                f"{tr('Discard draft and start a new invoice')} {number}?",
                default=False,
            ):
                cancel_draft(root)
                typer.echo(tr("Draft cancelled. Starting a new invoice."))
                return True
        elif choice in {"c", "cancel", "q", "quit"}:
            typer.echo(tr("Existing draft preserved. No new invoice created."))
            return False
        else:
            typer.echo(tr("Choose s, e, i, r or c."))


@invoice_app.command("new")
def invoice_new(
    ctx: typer.Context,
    from_file: Optional[str] = typer.Option(None, "--from", help="Invoice YAML/JSON (or - for stdin)"),
    input_format: str = typer.Option("auto", "--input-format", help="auto|yaml|json"),
) -> None:
    root = root_from(ctx)
    if not _handle_active_invoice_draft(ctx, root, imported=from_file is not None):
        return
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
        # Ask before collecting line items, so the user can continue an
        # external series without having to cancel a newly created draft.
        # A year configured explicitly in company.yaml is already a deliberate choice.
        if _offer_initial_numbering(root, int(issued_on[:4])):
            next_number_preview = next_number(root, company_doc(root), int(issued_on[:4]))[0]
            typer.echo(f"\n{tr('First invoice: current proposed number')}: {next_number_preview}")
            if typer.confirm(tr("Configure numbering for your first invoice?"), default=True):
                _numbering_setup(root, int(issued_on[:4]), fixed_year=True)
            # Record the selected year's defaults even when the user elects to
            # keep them, so cancelling a draft does not trigger onboarding again.
            selected = company_doc(root)
            if str(issued_on[:4]) not in selected["invoicing"]["numbering"].get("years", {}):
                fmt, first, reset = series_for_year(selected, int(issued_on[:4]))
                configure_numbering(root, int(issued_on[:4]), fmt, first, reset)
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


def _invoice_show_interactive() -> bool:
    """Interactive only with a user-facing stdin and stdout TTY."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def _show_selection_rows(root: Path, entries: list[dict[str, Any]], year: int) -> None:
    """Human-only invoice picker; does not modify or issue any records."""
    typer.echo(f"{tr('Invoices for year')} {year}:")
    for index, item in enumerate(entries, 1):
        state = tr('Draft') if item['status'] == 'draft' else tr('Issued')
        # Customer name is the primary human-facing label; internal IDs remain
        # in YAML/JSON. Issued records use the immutable invoice snapshot.
        try:
            if item['status'] == 'issued':
                record = issued_invoice_details(root, item['invoice_number'])['invoice']
                name = record.get('customer_snapshot', {}).get('name', item['customer_id'])
            else:
                name = get_customer(root, item['customer_id'])['name']
        except FirmanderError:
            name = item['customer_id']
        customer_label = (name if name == item['customer_id'] else f"{name} ({item['customer_id']})")
        typer.echo(
            f"  {index}. [{state}] {item['invoice_number']}  "
            f"{item['issue_date']}  {customer_label}  "
            f"{item['total']} {item['currency']}"
        )


def _pick_invoice(root: Path, year: Optional[int], *, interactive: bool) -> str | None:
    """Choose an existing draft/issued invoice, optionally filtered by year.

    The menu is deliberately read-only. Non-interactive callers receive a
    searchable list and never consume stdin or open a PDF viewer.
    """
    all_rows = list_invoices(root)
    if not all_rows:
        typer.echo(tr('No invoices found.'))
        return None
    years = sorted({int(row['issue_date'][:4]) for row in all_rows})
    if year is None:
        year = date.today().year if date.today().year in years else years[-1]
        if interactive and len(years) > 1:
            typer.echo(f"{tr('Available years')}: {', '.join(map(str, years))}")
            while True:
                chosen = typer.prompt(tr('Invoice year'), default=str(year)).strip()
                if chosen in {'?', 'list'}:
                    typer.echo(f"{tr('Available years')}: {', '.join(map(str, years))}")
                    continue
                if chosen.isdigit() and int(chosen) in years:
                    year = int(chosen)
                    break
                typer.echo(f"{tr('Select an available year')}: {', '.join(map(str, years))}", err=True)
    rows = [row for row in all_rows if int(row['issue_date'][:4]) == year]
    if not rows:
        typer.echo(f"{tr('No invoices for year')} {year}.")
        return None
    _show_selection_rows(root, rows, year)
    if not interactive:
        typer.echo(tr('Use invoice show NUMBER to view a record.'))
        return None
    while True:
        chosen = typer.prompt(tr('Select invoice (number or list index, Enter to cancel)'), default='').strip()
        if not chosen or chosen.lower() in {'c', 'q', 'cancel'}:
            return None
        # Exact numbers win over numerical list positions if ambiguous.
        matching = [row for row in rows if row['invoice_number'] == chosen]
        if not matching and chosen.isdigit() and 1 <= int(chosen) <= len(rows):
            matching = [rows[int(chosen) - 1]]
        if len(matching) == 1:
            return matching[0]['invoice_number']
        typer.echo(tr('Unknown invoice selection; choose a listed number or index.'), err=True)


def _invoice_show_interactive() -> bool:
    """Interactive only with a user-facing stdin and stdout TTY."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def _show_selection_rows(root: Path, entries: list[dict[str, Any]], year: int) -> None:
    """Human-only invoice picker; does not modify or issue any records."""
    typer.echo(f"{tr('Invoices for year')} {year}:")
    for index, item in enumerate(entries, 1):
        state = tr('Draft') if item['status'] == 'draft' else tr('Issued')
        # Customer name is the primary human-facing label; internal IDs remain
        # in YAML/JSON. Issued records use the immutable invoice snapshot.
        try:
            if item['status'] == 'issued':
                record = issued_invoice_details(root, item['invoice_number'])['invoice']
                name = record.get('customer_snapshot', {}).get('name', item['customer_id'])
            else:
                name = get_customer(root, item['customer_id'])['name']
        except FirmanderError:
            name = item['customer_id']
        customer_label = (name if name == item['customer_id'] else f"{name} ({item['customer_id']})")
        typer.echo(
            f"  {index}. [{state}] {item['invoice_number']}  "
            f"{item['issue_date']}  {customer_label}  "
            f"{item['total']} {item['currency']}"
        )


def _pick_invoice(root: Path, year: Optional[int], *, interactive: bool) -> str | None:
    """Choose an existing draft/issued invoice, optionally filtered by year.

    The menu is deliberately read-only. Non-interactive callers receive a
    searchable list and never consume stdin or open a PDF viewer.
    """
    all_rows = list_invoices(root)
    if not all_rows:
        typer.echo(tr('No invoices found.'))
        return None
    years = sorted({int(row['issue_date'][:4]) for row in all_rows})
    if year is None:
        year = date.today().year if date.today().year in years else years[-1]
        if interactive and len(years) > 1:
            typer.echo(f"{tr('Available years')}: {', '.join(map(str, years))}")
            while True:
                chosen = typer.prompt(tr('Invoice year'), default=str(year)).strip()
                if chosen in {'?', 'list'}:
                    typer.echo(f"{tr('Available years')}: {', '.join(map(str, years))}")
                    continue
                if chosen.isdigit() and int(chosen) in years:
                    year = int(chosen)
                    break
                typer.echo(f"{tr('Select an available year')}: {', '.join(map(str, years))}", err=True)
    rows = [row for row in all_rows if int(row['issue_date'][:4]) == year]
    if not rows:
        typer.echo(f"{tr('No invoices for year')} {year}.")
        return None
    _show_selection_rows(root, rows, year)
    if not interactive:
        typer.echo(tr('Use invoice show NUMBER to view a record.'))
        return None
    while True:
        chosen = typer.prompt(tr('Select invoice (number or list index, Enter to cancel)'), default='').strip()
        if not chosen or chosen.lower() in {'c', 'q', 'cancel'}:
            return None
        # Exact numbers win over numerical list positions if ambiguous.
        matching = [row for row in rows if row['invoice_number'] == chosen]
        if not matching and chosen.isdigit() and 1 <= int(chosen) <= len(rows):
            matching = [rows[int(chosen) - 1]]
        if len(matching) == 1:
            return matching[0]['invoice_number']
        typer.echo(tr('Unknown invoice selection; choose a listed number or index.'), err=True)


@invoice_app.command("show")
def invoice_show(
    ctx: typer.Context,
    number: Optional[str] = typer.Argument(None, help="Issued invoice number; omit to browse available invoices"),
    fmt: str = typer.Option("table", "--format", help="table|json"),
    year: Optional[int] = typer.Option(None, "--year", min=2000, max=2999,
                                     help="Filter the invoice picker by issue year"),
    open_viewer: Optional[bool] = typer.Option(
        None, "--open/--no-open", help="Open the stored issued PDF (default: ask in an interactive terminal)"),
) -> None:
    """Browse invoices by year, display selected details, optionally open PDF."""
    if fmt not in ('table', 'json'):
        raise FirmanderError('CLI_USAGE', '--format must be table or json', 2)
    if number is not None and year is not None:
        raise FirmanderError('CLI_USAGE', '--year is only for browsing without an invoice number', 2)
    root = root_from(ctx)
    interactive = _invoice_show_interactive()
    if number is None:
        if fmt == 'json':
            entries = list_invoices(root)
            if year is not None:
                entries = [row for row in entries if int(row['issue_date'][:4]) == year]
            output(entries, 'json')
            return
        number = _pick_invoice(root, year, interactive=interactive)
        if number is None:
            return

    # Draft numbers are provisional. A selected draft is shown without
    # generating a PDF and without changing its state.
    rows = list_invoices(root, status='draft')
    if any(row['invoice_number'] == number for row in rows):
        draft = current_draft(root)
        if fmt == 'json':
            output(draft, 'json')
            return
        amounts = inspect_draft(root)['amounts']
        try:
            customer_name = get_customer(root, draft['customer_id'])['name']
        except FirmanderError:
            customer_name = draft['customer_id']
        typer.echo(f"{tr('Draft (provisional number)')}: {draft['invoice_number']}")
        _print_invoice_details(draft, amounts, customer_name)
        typer.echo(f"\n{tr('Draft PDF preview')}: {root / 'drafts' / 'preview.pdf'}")
        return

    details = issued_invoice_details(root, number)
    record = details['invoice']
    if fmt == 'json':
        output(details, 'json')
    else:
        typer.echo(f"{tr('Issued invoice')}: {record['invoice_number']}")
        name = record.get('customer_snapshot', {}).get('name', record['customer_id'])
        _print_invoice_details(record, record['amounts'], name)
        typer.echo(f"\n{tr('Issued invoice file')}: {details['issued_yaml']}")
        if details['issued_pdf']:
            typer.echo(f"PDF: {details['issued_pdf']}")
        else:
            typer.echo(tr('PDF is not available for this older issued invoice.'))

    if details['issued_pdf'] and open_viewer is True:
        _open_pdf_in_system_viewer(Path(details['issued_pdf']))
    elif details['issued_pdf'] and open_viewer is None and interactive and fmt == 'table':
        if typer.confirm(tr('Open PDF in default viewer?'), default=False):
            _open_pdf_in_system_viewer(Path(details['issued_pdf']))
    elif open_viewer is True and not details['issued_pdf']:
        typer.echo(f"WARNING [PDF_NOT_AVAILABLE]: {tr('PDF is not available for this older issued invoice.')}", err=True)


def _print_invoice_details(invoice: dict[str, Any], amounts: dict[str, Any],
                           customer_name: str) -> None:
    """Display validated invoice input and authoritative Decimal-based totals.

    Both ``invoice check`` and ``invoice issue`` use this renderer; it never
    computes totals independently of the core calculation engine.
    """
    currency = amounts["currency"]
    typer.echo(f"{tr('Customer')}: {customer_name} ({invoice['customer_id']})")
    typer.echo(f"{tr('Issue date')}: {invoice['issue_date']}")
    typer.echo(f"{tr('Supply date')}: {invoice['supply_date']}")
    typer.echo(f"{tr('Due date')}: {invoice['due_date']}")
    typer.echo("")
    typer.echo(tr('Invoice items:'))
    for index, line in enumerate(amounts['items'], start=1):
        typer.echo(f"  {index}. {line['description']}")
        typer.echo(
            f"     {line['quantity']} {line['unit']} × {line['unit_price']} {currency}"
            f" = {line['net']} {currency} {tr('(without VAT)')}"
            f" | {tr('VAT rate')}: {line['vat_rate']}%"
        )

    typer.echo("")
    typer.echo(f"{tr('VAT breakdown')}:")
    for group in amounts['tax_breakdown']:
        typer.echo(
            f"  {group['vat_rate']}%  |  {tr('Tax base')}: {group['net']} {currency}"
            f"  |  {tr('VAT amount')}: {group['vat']} {currency}"
        )
    typer.echo("")
    typer.echo(f"{tr('Subtotal without VAT')}: {amounts['net_total']} {currency}")
    typer.echo(f"{tr('VAT total')}: {amounts['vat_total']} {currency}")
    typer.echo(f"{tr('Total with VAT')}: {amounts['total']} {currency}")
    if invoice.get('note'):
        typer.echo(f"{tr('Note')}: {invoice['note']}")


def _print_invoice_check(checked: dict[str, Any], root: Path) -> None:
    """Human-friendly local draft check, distinct from machine-readable JSON."""
    invoice = checked["invoice"]
    customer = get_customer(root, invoice["customer_id"])
    typer.echo(f"{tr('Invoice check')} — {invoice['invoice_number']}")
    typer.echo(f"{tr('Status')}: {tr('Draft (provisional number)')}")
    _print_invoice_details(invoice, checked['amounts'], customer['name'])
    typer.echo("")
    typer.echo(tr('CHECK OK: Local input validation and arithmetic passed.'))
    typer.echo(tr('Not verified: Tax law compliance, Peppol/UBL XML, delivery.'))


def _print_invoice_issue(result: dict[str, Any], root: Path) -> None:
    """Show the issued snapshot, not a Python representation of ``amounts``.

    The snapshot is read from the durable issued record, not from mutable
    company/customer profiles. This also works for interrupted-issue recovery.
    """
    invoice = next(
        (row for row in read_issued(root)
         if row['invoice_number'] == result['invoice_number']),
        None,
    )
    if invoice is None:
        raise FirmanderError(
            'INVOICE_NOT_FOUND',
            f"Issued invoice record not found: {result['invoice_number']}", 4,
        )
    typer.echo(f"{tr('Invoice issued locally')} — {invoice['invoice_number']}")
    if result.get('recovered'):
        typer.echo(tr('Previously issued record recovered; no duplicate invoice created.'))
    typer.echo(f"{tr('Status')}: {tr('Issued locally (PDF + YAML)')}")
    _print_invoice_details(invoice, invoice['amounts'], invoice['customer_snapshot']['name'])
    typer.echo('')
    if result.get('issued_pdf'):
        typer.echo(f"PDF: {result['issued_pdf']}")
    if result.get('issued_yaml'):
        typer.echo(f"{tr('Issued invoice file')}: {result['issued_yaml']}")
    if result.get('input_yaml'):
        typer.echo(f"{tr('Archived editable input')}: {result['input_yaml']}")
    typer.echo('')
    typer.echo(tr('Notice: Local PDF/YAML only; UBL XML, tax compliance and Peppol transmission are not validated.'))


@invoice_app.command("check")
def invoice_check(ctx: typer.Context, fmt: str = typer.Option("table", "--format", help="table|json")) -> None:
    """Validate a draft and preview its totals; does not issue an invoice."""
    if fmt not in ('table', 'json'):
        raise FirmanderError('CLI_USAGE', '--format must be table or json', 2)
    root = root_from(ctx)
    checked = inspect_draft(root)
    if fmt == 'json':
        output(checked, 'json')
    else:
        _print_invoice_check(checked, root)


def _should_open_pdf_viewer(option: Optional[bool]) -> bool:
    """Auto-open only in a graphical, interactive Linux desktop session.

    Scripts, pipes, SSH/headless sessions and test runners should create a
    preview without launching desktop applications. The caller can always
    override this behaviour with --open/--no-open.
    """
    if option is not None:
        return option
    return (sys.platform.startswith('linux')
            and sys.stdin.isatty() and sys.stdout.isatty()
            and bool(os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')))


def _open_pdf_in_system_viewer(path: Path) -> None:
    """Hand the saved file to the OS default MIME handler, without a shell.

    The viewer is independent of generating the PDF and should never cause a
    successfully generated preview to fail. Do not wait for the viewer to exit.
    """
    if not sys.platform.startswith('linux'):
        typer.echo('WARNING [PDF_VIEWER_UNAVAILABLE]: automatic viewer opening requires Linux/xdg-open.', err=True)
        return
    try:
        subprocess.Popen(
            ['xdg-open', str(path.resolve())],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        typer.echo(f'WARNING [PDF_VIEWER_UNAVAILABLE]: could not launch xdg-open: {exc}', err=True)


@invoice_app.command("preview")
def invoice_preview(
    ctx: typer.Context,
    output_file: Optional[Path] = typer.Option(None, "--output", help="Save draft PDF at PATH"),
    open_viewer: Optional[bool] = typer.Option(
        None, "--open/--no-open",
        help="Open in default PDF app (automatic on interactive Linux desktops; --no-open disables)"),
) -> None:
    """Generate a clearly marked PDF preview of the active draft (not issued)."""
    root = root_from(ctx)
    path = output_file.expanduser() if output_file is not None else root / 'drafts' / 'preview.pdf'
    preview_draft_pdf(root, path)
    typer.echo(f"{tr('Draft PDF preview')}: {path}")
    typer.echo(tr('Preview only: no invoice issued or delivered.'))
    if _should_open_pdf_viewer(open_viewer):
        _open_pdf_in_system_viewer(path)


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
def invoice_issue(
    ctx: typer.Context,
    yes: bool = typer.Option(False, "--yes", help="Skip interactive confirmation"),
    fmt: str = typer.Option("table", "--format", help="table|json"),
) -> None:
    """Issue immutable local YAML and a PDF rendering; not an e-invoice."""
    # Invalid output format must never create an issued invoice as a side effect.
    if fmt not in ('table', 'json'):
        raise FirmanderError('CLI_USAGE', '--format must be table or json', 2)
    root = root_from(ctx)
    doc = current_draft(root)
    if not yes and not typer.confirm(
        f"{tr('Finalize invoice locally')} {doc['invoice_number']}? "
        f"{tr('(local PDF/YAML; no UBL XML or Peppol)')}", default=False
    ):
        return
    result = issue_draft(root)
    if fmt == 'json':
        output(result, 'json')
    else:
        _print_invoice_issue(result, root)


@invoice_app.command("source")
def invoice_source(
    ctx: typer.Context,
    number: Optional[str] = typer.Argument(None, help="Number of an issued invoice"),
    output_file: Optional[Path] = typer.Option(None, "--output", help="Save editable YAML copy to a new file"),
) -> None:
    """Show the original editable input of an issued invoice (or reconstruct old ones)."""
    import yaml
    from firmander.core.storage import write_yaml

    if number is None:
        typer.echo(ctx.get_help())
        typer.echo("\n" + tr('Hint: use invoice list to find an invoice number.'))
        return
    source, archived = issued_invoice_input(root_from(ctx), number)
    if not archived:
        typer.echo(
            tr("Note: this invoice predates input archiving; input reconstructed from the issued record."),
            err=True,
        )
    if output_file is not None:
        path = output_file.expanduser()
        write_yaml(path, source, create_only=True)
        typer.echo(f"{tr('Editable invoice input saved to')}: {path}")
    else:
        typer.echo(yaml.safe_dump(source, sort_keys=False, allow_unicode=True), nl=False)


def _print_invoice_list(entries: list[dict[str, Any]]) -> None:
    """Compact financial overview, including the VAT-exclusive amount."""
    if not entries:
        typer.echo(tr('No records.'))
        return
    columns = [
        ('status', tr('Status')),
        ('invoice_number', tr('Invoice number')),
        ('issue_date', tr('Issue date')),
        ('customer_id', tr('Customer')),
        ('net_total', tr('Without VAT')),
        ('vat_total', tr('VAT')),
        ('total', tr('Total')),
        ('currency', tr('Currency')),
    ]
    numeric = {'net_total', 'vat_total', 'total'}
    rows = [[str(entry.get(key, '')) for key, _ in columns] for entry in entries]
    headings = [title for _, title in columns]
    widths = [max(len(headings[i]), *(len(row[i]) for row in rows))
              for i in range(len(columns))]
    def cell(value: str, i: int) -> str:
        return value.rjust(widths[i]) if columns[i][0] in numeric else value.ljust(widths[i])
    typer.echo('  '.join(cell(header, i) for i, header in enumerate(headings)))
    typer.echo('  '.join('-' * width for width in widths))
    for row in rows:
        typer.echo('  '.join(cell(value, i) for i, value in enumerate(row)))


@invoice_app.command("list")
def invoice_list(
    ctx: typer.Context,
    fmt: str = typer.Option("table", "--format", help="table|json"),
    status: str = typer.Option("all", "--status", help="all|draft|issued"),
) -> None:
    """List active draft first, then issued invoices (newest first)."""
    if fmt not in ('table', 'json'):
        raise FirmanderError('CLI_USAGE', '--format must be table or json', 2)
    entries = list_invoices(root_from(ctx), status=status)
    if fmt == 'json':
        output(entries, 'json')
    else:
        _print_invoice_list(entries)

def info_data(company: Optional[str] = None, data_dir: Optional[Path] = None) -> dict[str, Any]:
    """Read-only local context; works even if no company can be selected."""
    registry = load_registry()
    companies = registry["companies"]
    direct_root = data_dir is not None or (company is None and bool(os.environ.get("FIRMANDER_DATA_DIR")))
    active_alias = company if company is not None else (None if direct_root else registry.get("default_company"))
    if active_alias is None and data_dir is None and not os.environ.get("FIRMANDER_DATA_DIR") and len(companies) == 1:
        active_alias = next(iter(companies))
    result: dict[str, Any] = {
        "config_file": str(config_path()),
        "default_company": registry.get("default_company"),
        "registered_companies": sorted(companies),
        "company_data_dirs": {alias: entry["data_dir"] for alias, entry in sorted(companies.items())},
        "selected_company": active_alias,
        "data_dir": None,
        "company_file": None,
        "numbering_config": None,
        "numbering_state_file": None,
        "draft_invoices": None,
        "issued_invoices": None,
        "issued_by_year": {},
    }
    # No selection is normal when multiple companies are registered without a
    # default. 'firmander info' must still show where the registry is stored.
    if active_alias is None and data_dir is None and not os.environ.get("FIRMANDER_DATA_DIR"):
        return result
    root = resolve_root(company, data_dir)
    if active_alias is None:
        active_alias = next((key for key, entry in companies.items()
                             if Path(entry["data_dir"]).expanduser().resolve() == root), None)
    result["selected_company"] = active_alias or "(direct data directory)"
    result["data_dir"] = str(root)
    result["company_file"] = str(root / "company.yaml")
    result["numbering_config"] = "invoicing.numbering in company.yaml"
    result["numbering_state_file"] = str(root / "numbering" / "issued.yaml")
    result["draft_invoices"] = len(list((root / "drafts").glob("*.draft.yaml")))
    issued = read_issued(root)
    by_year: dict[str, int] = {}
    for document in issued:
        key = str(document["year"])
        by_year[key] = by_year.get(key, 0) + 1
    result["issued_invoices"] = len(issued)
    result["issued_by_year"] = dict(sorted(by_year.items()))
    return result


@app.command("info")
def info(ctx: typer.Context, fmt: str = typer.Option("table", "--format", help="table|json")) -> None:
    """Show configuration paths, selected company and invoice counts by year."""
    output(info_data(ctx.obj["company"], ctx.obj["data_dir"]), fmt)


@config_app.command("show")
def config_show(fmt: str = typer.Option("table", "--format")) -> None:
    output({"path": str(config_path()), **load_registry()}, fmt)


def main() -> None:
    # Compatibility with the intuitive shorthand 'invoice numbering 2026'.
    # A numbering subcommand group cannot also declare an optional positional
    # argument in Typer: it would swallow 'set' and 'edit'. Rewrite only a
    # four-digit year passed immediately after the preview command.
    for index in range(1, len(sys.argv) - 2):
        if (sys.argv[index:index+2] == ["invoice", "numbering"]
                and re.fullmatch(r"[12][0-9]{3}", sys.argv[index+2])):
            sys.argv[index+2:index+3] = ["--year", sys.argv[index+2]]
            break
    try:
        if sys.argv[1:] == ["--data-dir"]:
            # Typer normally raises "Option '--data-dir' requires an argument".
            # Provide the current selection before exiting with a usage error.
            result = info_data()
            typer.echo(f"Current data directory: {result['data_dir'] or '(no company selected)'}")
            typer.echo(f"Config file: {result['config_file']}")
            typer.echo("ERROR [CLI_USAGE]: --data-dir requires PATH (a directory).", err=True)
            typer.echo("Usage: firmander --data-dir PATH <command>   |   firmander info", err=True)
            raise SystemExit(2)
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
