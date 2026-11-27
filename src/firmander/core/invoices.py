"""Invoice lifecycle: one draft per company, immutable local-only issued record."""

from __future__ import annotations

from decimal import Decimal
import hashlib
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .company import company_doc, lifecycle_doc
from .customers import get_customer
from .errors import FirmanderError
from .invoice_models import InvoiceInput, InvoiceDraft, calculate
from .numbering import (next_number, read_issued, safe_number, series_for_year,
                        numbering_state, _finish_pending_change_locked, recover_pending_numbering)
from .storage import locked, read_yaml, write_yaml, sync_directory, write_bytes_atomic
from .issued_store import paths_for, paths_from_record, iter_records, verify_manifest, write_manifest
from .invoice_pdf import render_invoice_pdf


def _parse(model, doc: dict[str, Any]):
    try:
        return model.model_validate(doc)
    except ValidationError as exc:
        entry = exc.errors()[0]
        location = ".".join(str(s) for s in entry["loc"]) or "root"
        raise FirmanderError("INVOICE_INVALID", f"{location}: {entry['msg']}", 3) from exc
    except ValueError as exc:
        raise FirmanderError("INVOICE_INVALID", str(exc), 3) from exc


def ensure_checksum(path: Path) -> None:
    """Integrity check only (not authentication or backup). Under company lock."""
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    checksum = path.with_suffix(".sha256")
    expected = f"{digest}  {path.name}\n".encode("ascii")
    if checksum.exists():
        if checksum.read_bytes() != expected:
            raise FirmanderError("DOCUMENT_HASH_MISMATCH", f"Issued document changed: {path}", 4)
    else:
        write_bytes_atomic(checksum, expected, create_only=True)



def invoice_input_from_record(record: dict[str, Any]) -> dict[str, Any]:
    """Canonical *user-editable* input, independent of issue metadata.

    It is taken from the last saved draft, not from templates or the current
    customer/company profile.  The result can be passed to `invoice new --from`.
    """
    fields = set(InvoiceInput.model_fields)
    parsed = _parse(InvoiceInput, {key: value for key, value in record.items() if key in fields})
    return parsed.model_dump(mode="json", exclude_none=True)


def _archive_invoice_input(final_path: Path, draft: dict[str, Any], *, new_layout: bool = False,
                           root: Path | None = None) -> Path:
    """Archive original editable fields without changing the issued record.

    Older records keep their legacy sidecar and checksum. New records have one
    public <number>.input.yaml whose integrity is tracked in manifest.yaml.
    """
    path = (paths_from_record(root, draft).input if new_layout and root is not None
            else final_path.with_suffix('.input.yaml'))
    source = invoice_input_from_record(draft)
    if path.exists():
        if not new_layout:
            ensure_checksum(path)
        if read_yaml(path) != source:
            raise FirmanderError('INVOICE_INPUT_MISMATCH', f'Archived input differs from original draft: {path}', 4)
    else:
        # A committed manifest always protects the archived input from recreation.
        if new_layout and paths_from_record(root, draft).manifest.exists():
            raise FirmanderError('DOCUMENT_HASH_MISMATCH', f'Missing archived input: {path}', 4)
        write_yaml(path, source, create_only=True)
    if not new_layout:
        ensure_checksum(path)
    return path


def issued_invoice_input(root: Path, invoice_number: str) -> tuple[dict[str, Any], bool]:
    """Read archived input without mutating past records; old invoices supported."""
    matches = [(path, doc, is_new) for path, doc, is_new in iter_records(root)
               if doc.get('status') == 'issued' and doc.get('invoice_number') == invoice_number]
    if not matches:
        raise FirmanderError('INVOICE_NOT_FOUND', f'No issued invoice: {invoice_number}', 4)
    if len(matches) > 1:
        raise FirmanderError('NUMBER_COLLISION', f'Duplicate issued invoice: {invoice_number}', 4)
    final_path, record, new_layout = matches[0]
    source = invoice_input_from_record(record)
    source_path = (paths_from_record(root, record).input if new_layout
                   else final_path.with_suffix('.input.yaml'))
    if not source_path.is_file():
        if new_layout:
            raise FirmanderError('DOCUMENT_HASH_MISMATCH', f'Missing archived input: {source_path}', 4)
        return source, False
    if new_layout:
        verify_manifest(paths_from_record(root, record))
    else:
        checksum = source_path.with_suffix('.sha256')
        if not checksum.is_file():
            raise FirmanderError('DOCUMENT_HASH_MISMATCH', f'Missing source checksum: {checksum}', 4)
        ensure_checksum(source_path)
    archived = read_yaml(source_path)
    if archived != source:
        raise FirmanderError('INVOICE_INPUT_MISMATCH', f'Input differs from issued record: {source_path}', 4)
    return archived, True


def preview_draft_pdf(root: Path, output_path: Path) -> Path:
    """Regenerable draft-only PDF: never counts as an issued document."""
    draft = current_draft(root)
    model = _parse(InvoiceDraft, draft)
    company, customer = _validate_business(root, model)
    settings = company.get('invoicing', {})
    snapshot = {**draft, 'issuer_snapshot': company['company'], 'customer_snapshot': customer,
                'amounts': calculate(model)}
    data = render_invoice_pdf(snapshot, draft=True,
        display_contact=settings.get('display_contact', True),
        display_registration=settings.get('display_registration', True))
    write_bytes_atomic(output_path, data)
    return output_path


def _lock(root: Path) -> Path:
    return root / ".firmander" / "lock"


def _draft_path(root: Path) -> Path | None:
    paths = sorted((root / "drafts").glob("*.draft.yaml"))
    if len(paths) > 1:
        raise FirmanderError("MULTIPLE_DRAFTS", "More than one draft exists; manual recovery needed", 4)
    return paths[0] if paths else None


def current_draft(root: Path) -> dict[str, Any]:
    path = _draft_path(root)
    if path is None:
        raise FirmanderError("DRAFT_NOT_FOUND", "No active invoice draft", 4)
    doc = read_yaml(path)
    draft = _parse(InvoiceDraft, doc)
    if path.name != f"{safe_number(draft.invoice_number)}.draft.yaml":
        raise FirmanderError("DRAFT_FILENAME_INVALID", f"Unexpected draft filename: {path.name}", 4)
    return draft.model_dump(mode="json")


def _validate_business(root: Path, invoice: InvoiceInput) -> tuple[dict, dict]:
    company = company_doc(root)
    customer = get_customer(root, invoice.customer_id)
    if company["company"]["country"] != "SK" or customer["address"]["country"] != "SK":
        raise FirmanderError("INVOICE_UNSUPPORTED", "Only SK-to-SK invoices are supported in this initial core", 3)
    if invoice.currency != "EUR":
        raise FirmanderError("INVOICE_UNSUPPORTED", "Only EUR invoices are supported", 3)
    if lifecycle_doc(root)["operational"]["status"] != "active":
        raise FirmanderError("COMPANY_PAUSED", "Cannot issue invoice while company is paused", 4)
    vat_payer = company["company"]["tax"]["vat_payer"]
    if not vat_payer and any(Decimal(line.vat_rate) > 0 for line in invoice.items):
        raise FirmanderError("VAT_STATUS_CONFLICT", "Non-VAT payer cannot invoice VAT", 3)
    try:
        calculate(invoice)
    except ValueError as exc:
        raise FirmanderError("INVOICE_TOTAL_INVALID", str(exc), 3) from exc
    return company, customer


def new_draft(root: Path, doc: dict[str, Any]) -> dict[str, Any]:
    # Insert a company default only if the source did not specify an author.
    # An explicit null means that the author should not be printed.
    if 'issued_by' not in doc:
        default_author = (company_doc(root).get('invoicing') or {}).get('issued_by')
        if default_author:
            doc = {**doc, 'issued_by': default_author}
    inp = _parse(InvoiceInput, doc)
    with locked(_lock(root)):
        _finish_pending_change_locked(root)
        if _draft_path(root):
            raise FirmanderError("DRAFT_EXISTS", "An active draft already exists", 4)
        company, _ = _validate_business(root, inp)
        year = int(inp.issue_date[:4])
        number, sequence, fmt = next_number(root, company, year)
        data = {**inp.model_dump(mode="json"), "document_type": "invoice", "status": "draft",
                "invoice_number": number, "year": year, "sequence": sequence, "number_format": fmt}
        draft = _parse(InvoiceDraft, data)
        write_yaml(root / "drafts" / f"{safe_number(number)}.draft.yaml", draft.model_dump(), create_only=True)
        return draft.model_dump(mode="json")


def inspect_draft(root: Path) -> dict[str, Any]:
    draft = current_draft(root)
    model = _parse(InvoiceDraft, draft)
    _, _ = _validate_business(root, model)
    return {"invoice": draft, "amounts": calculate(model)}


def update_draft(root: Path, changes: dict[str, Any]) -> dict[str, Any]:
    """Replace user-editable fields only; no number or metadata changes."""
    with locked(_lock(root)):
        _finish_pending_change_locked(root)
        old = current_draft(root)
        if any(item["invoice_number"] == old["invoice_number"] for item in read_issued(root)):
            raise FirmanderError("DRAFT_ALREADY_ISSUED", "Record was issued; run invoice issue to reconcile", 4)
        allowed = set(InvoiceInput.model_fields)
        if set(changes) - allowed:
            raise FirmanderError("INVOICE_FIELD_LOCKED", "Cannot modify numbering/status fields", 3)
        input_doc = _parse(InvoiceInput, changes)
        if int(input_doc.issue_date[:4]) != old["year"]:
            raise FirmanderError("INVOICE_YEAR_LOCKED", "Cancel and recreate to change invoice year", 4)
        _validate_business(root, input_doc)
        doc = {**input_doc.model_dump(mode="json"), **{
            k: old[k] for k in ("document_type", "status", "invoice_number", "year", "sequence", "number_format")}}
        path = _draft_path(root)
        assert path is not None
        write_yaml(path, doc)
        return doc


def cancel_draft(root: Path) -> str:
    with locked(_lock(root)):
        _finish_pending_change_locked(root)
        doc = current_draft(root)
        if any(item["invoice_number"] == doc["invoice_number"] for item in read_issued(root)):
            raise FirmanderError("DRAFT_ALREADY_ISSUED", "Record was issued; run invoice issue to reconcile", 4)
        path = _draft_path(root)
        assert path is not None
        path.unlink()
        sync_directory(path.parent)
        return doc["invoice_number"]


def issue_draft(root: Path) -> dict[str, Any]:
    """Finalize locally; deliberately DOES NOT generate UBL/XML, PDF or send Peppol."""
    with locked(_lock(root)):
        _finish_pending_change_locked(root)
        draft = current_draft(root)
        model = _parse(InvoiceDraft, draft)
        company, customer = _validate_business(root, model)
        fmt, first, reset = series_for_year(company, model.year)
        # Idempotent recovery after a crash between writing the canonical record,
        # PDF/manifest, the high-water mark and draft removal.
        for final_path, issued, new_layout in iter_records(root):
            if issued.get('invoice_number') != model.invoice_number or issued.get('status') != 'issued':
                continue
            essentials = set(InvoiceInput.model_fields) | {'sequence', 'year', 'number_format'}
            if (any(issued.get(key) != draft.get(key) for key in essentials)
                    or issued.get('numbering_series') != {'first_number': first, 'reset': reset}
                    or issued.get('artifact_status') not in ('local_yaml_only', 'local_pdf_no_ubl')
                    or not all(key in issued for key in ('amounts', 'issuer_snapshot', 'customer_snapshot'))):
                raise FirmanderError('NUMBER_COLLISION', 'Issued number belongs to a different invoice', 4)
            if read_yaml(final_path) != issued:
                raise FirmanderError('NUMBER_COLLISION', 'Issued record changed during recovery', 4)
            if new_layout:
                paths = paths_from_record(root, issued)
                if paths.manifest.exists():
                    verify_manifest(paths)
                else:
                    _archive_invoice_input(final_path, draft, new_layout=True, root=root)
                    if not paths.pdf.exists():
                        settings = company.get('invoicing', {})
                        pdf = render_invoice_pdf(issued,
                            display_contact=settings.get('display_contact', True),
                            display_registration=settings.get('display_registration', True))
                        write_bytes_atomic(paths.pdf, pdf, create_only=True)
                    write_manifest(paths)
                source_path = paths.input
                pdf_path = paths.pdf
            else:
                ensure_checksum(final_path)
                source_path = _archive_invoice_input(final_path, draft)
                pdf_path = None
            state_path = root / 'numbering' / 'issued.yaml'
            state = numbering_state(root)
            state['years'][str(model.year)] = {
                'format': model.number_format,
                'last_issued': max(model.sequence, state['years'].get(str(model.year), {}).get('last_issued', 0)),
                'first_number': first,
                'reset': reset,
            }
            write_yaml(state_path, state)
            stale = _draft_path(root)
            assert stale is not None
            stale.unlink()
            preview = root / 'drafts' / 'preview.pdf'
            preview.unlink(missing_ok=True)
            sync_directory(stale.parent)
            result = {'invoice_number': model.invoice_number, 'recovered': True,
                      'issued_yaml': str(final_path), 'input_yaml': str(source_path),
                      'amounts': issued['amounts'], 'notice': 'Previously issued local record recovered.'}
            if pdf_path is not None:
                result['issued_pdf'] = str(pdf_path)
            return result
        expected, expected_seq, _ = next_number(root, company, model.year)
        if (fmt != model.number_format or model.invoice_number != expected
                or model.sequence != expected_seq):
            raise FirmanderError("NUMBER_STATE_CHANGED", "Provisional invoice number no longer matches the configured series; use invoice numbering setup/edit to review and confirm renumbering before issue", 4)
        # Minimal required issuer/recipient details before marking a local invoice issued.
        identity = company["company"]
        for label, party in (("issuer", identity), ("customer", customer)):
            if not party.get("name") or not all(party.get("address", {}).get(key) for key in ("street", "city", "postal_code")):
                raise FirmanderError("INVOICE_PARTY_INCOMPLETE", f"{label} name/address is incomplete", 3)
        if not identity["identifiers"].get("company_id"):
            raise FirmanderError("INVOICE_PARTY_INCOMPLETE", "Issuer identification number is missing", 3)
        if identity["tax"]["vat_payer"] and not identity["identifiers"].get("vat_id"):
            raise FirmanderError("INVOICE_PARTY_INCOMPLETE", "VAT payer has no VAT ID", 3)
        amount = calculate(model)
        final = {**draft, 'status': 'issued', 'issuer_snapshot': identity,
                 'customer_snapshot': customer, 'amounts': amount,
                 'delivery': 'not_sent', 'artifact_status': 'local_pdf_no_ubl',
                 'numbering_series': {'first_number': first, 'reset': reset}}
        paths = paths_for(root, model.invoice_number, model.issue_date)
        if paths.record.exists() or paths.manifest.exists() or paths.input.exists() or paths.pdf.exists():
            raise FirmanderError('NUMBER_COLLISION', f'Issued invoice files already exist: {paths.record}', 4)
        settings = company.get('invoicing', {})
        # Render *before* committing the issued record: missing PDF library/font
        # must never create an issued invoice without its expected PDF.
        pdf = render_invoice_pdf(final,
            display_contact=settings.get('display_contact', True),
            display_registration=settings.get('display_registration', True))
        # Canonical record MUST be the first durable write; recovery scans it.
        write_yaml(paths.record, final, create_only=True)
        _archive_invoice_input(paths.record, draft, new_layout=True, root=root)
        write_bytes_atomic(paths.pdf, pdf, create_only=True)
        write_manifest(paths)
        # High-water state after the canonical issued YAML and manifest.
        state_path = root / 'numbering' / 'issued.yaml'
        state = numbering_state(root)
        state['years'][str(model.year)] = {'format': model.number_format,
                                           'last_issued': model.sequence,
                                           'first_number': first,
                                           'reset': reset}
        write_yaml(state_path, state)
        existing_path = _draft_path(root)
        assert existing_path is not None
        existing_path.unlink()
        (root / 'drafts' / 'preview.pdf').unlink(missing_ok=True)
        sync_directory(existing_path.parent)
        return {'invoice_number': model.invoice_number, 'issued_yaml': str(paths.record),
                'input_yaml': str(paths.input), 'issued_pdf': str(paths.pdf),
                'amounts': amount,
                'notice': 'LOCAL PDF/YAML ONLY — no UBL XML or Peppol transmission'}



def list_issued(root: Path) -> list[dict[str, Any]]:
    entries = read_issued(root)
    return [
        {"invoice_number": doc["invoice_number"], "issue_date": doc["issue_date"],
         "customer_id": doc["customer_id"],
         "net_total": doc["amounts"]["net_total"],
         "vat_total": doc["amounts"]["vat_total"],
         "total": doc["amounts"]["total"], "currency": doc["currency"]}
        for doc in sorted(entries, key=lambda d: (d["year"], d["sequence"]))
    ]


def list_invoices(root: Path, status: str = "all") -> list[dict[str, Any]]:
    """List local invoice records, including the active provisional draft.

    Status is deliberately part of each result so JSON and human users can
    distinguish a draft from an immutable issued invoice.
    """
    if status not in {"all", "draft", "issued"}:
        raise FirmanderError("INVOICE_STATUS_INVALID", "Use all, draft or issued", 3)
    result: list[dict[str, Any]] = []
    if status in {"all", "draft"}:
        path = _draft_path(root)
        if path is not None:
            draft = current_draft(root)
            amounts = calculate(_parse(InvoiceDraft, draft))
            result.append({
                "status": "draft",
                "invoice_number": draft["invoice_number"],
                "issue_date": draft["issue_date"],
                "customer_id": draft["customer_id"],
                "net_total": amounts["net_total"],
                "vat_total": amounts["vat_total"],
                "total": amounts["total"],
                "currency": draft["currency"],
                "provisional": True,
            })
    if status in {"all", "issued"}:
        result.extend({"status": "issued", **row, "provisional": False}
                      for row in reversed(list_issued(root)))
    return result


def issued_invoice_details(root: Path, number: str) -> dict[str, Any]:
    """Return a verified issued record with paths, regardless of archive layout.

    Reading through iter_records validates the integrity of the new manifest (and
    legacy SHA-256 files where present). This function never modifies archives.
    """
    matches = [
        (path, doc, modern)
        for path, doc, modern in iter_records(root)
        if doc.get('status') == 'issued' and doc.get('invoice_number') == number
    ]
    if not matches:
        raise FirmanderError('INVOICE_NOT_FOUND', f'No issued invoice: {number}', 4)
    if len(matches) > 1:
        raise FirmanderError('NUMBER_COLLISION', f'Duplicate issued invoice: {number}', 4)
    path, record, modern = matches[0]
    if modern:
        pdf_path = paths_from_record(root, record).pdf
    else:
        # PDF wasn't created for invoices in pre-PDF Firmander releases.
        pdf_path = path.with_suffix('.pdf')
    return {
        'invoice': record,
        'issued_yaml': str(path),
        'issued_pdf': str(pdf_path) if pdf_path.is_file() else None,
    }
