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


def _issued_input_path(final_path: Path) -> Path:
    return final_path.with_suffix(".input.yaml")


def _archive_invoice_input(final_path: Path, draft: dict[str, Any]) -> Path:
    """Persist original editable fields; crash-safe and idempotent under lock.

    If the process stopped after writing the issued YAML, the remaining draft
    lets a subsequent `invoice issue` complete the archive without rewriting
    the issued invoice. Never overwrite an archived source.
    """
    path = _issued_input_path(final_path)
    source = invoice_input_from_record(draft)
    if path.exists():
        ensure_checksum(path)
        if read_yaml(path) != source:
            raise FirmanderError(
                "INVOICE_INPUT_MISMATCH", f"Archived input differs from original draft: {path}", 4
            )
    else:
        write_yaml(path, source, create_only=True)
        ensure_checksum(path)
    return path


def issued_invoice_input(root: Path, invoice_number: str) -> tuple[dict[str, Any], bool]:
    """Return editable input for an issued invoice, without changing its archive.

    Older issued invoices (pre-input-archive) can be reconstructed from the
    immutable final record. The boolean indicates whether a source sidecar
    actually existed; reconstruction must not be presented as an original.
    """
    matches = [doc for doc in read_issued(root) if doc["invoice_number"] == invoice_number]
    if not matches:
        raise FirmanderError("INVOICE_NOT_FOUND", f"No issued invoice: {invoice_number}", 4)
    if len(matches) != 1:
        raise FirmanderError("NUMBER_COLLISION", f"Duplicate issued invoice number: {invoice_number}", 4)
    record = matches[0]
    source = invoice_input_from_record(record)
    basename = f"{safe_number(invoice_number)}_{record['issue_date']}"
    path = root / "documents" / "issued" / basename / f"{basename}.yaml"
    if not path.is_file():
        raise FirmanderError("ISSUED_DOCUMENT_INVALID", f"Issued invoice path not found: {path}", 4)
    source_path = _issued_input_path(path)
    if not source_path.is_file():
        return source, False
    checksum = source_path.with_suffix(".sha256")
    if not checksum.is_file():
        raise FirmanderError("DOCUMENT_HASH_MISMATCH", f"Missing source checksum: {checksum}", 4)
    digest = hashlib.sha256(source_path.read_bytes()).hexdigest()
    if checksum.read_bytes() != f"{digest}  {source_path.name}\n".encode("ascii"):
        raise FirmanderError("DOCUMENT_HASH_MISMATCH", f"Archived source changed: {source_path}", 4)
    archived = read_yaml(source_path)
    if archived != source:
        raise FirmanderError("INVOICE_INPUT_MISMATCH", f"Input source no longer matches issued invoice: {source_path}", 4)
    return archived, True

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
        # Idempotent crash recovery: an issued document may have been saved
        # before issued.yaml or draft cleanup completed. Never issue twice.
        for issued in read_issued(root):
            if issued["invoice_number"] == model.invoice_number:
                essentials = set(InvoiceInput.model_fields) | {"sequence", "year", "number_format"}
                if (any(issued.get(key) != draft.get(key) for key in essentials)
                        or issued.get("numbering_series") != {"first_number": first, "reset": reset}
                        or issued.get("artifact_status") != "local_yaml_only"
                        or not all(key in issued for key in ("amounts", "issuer_snapshot", "customer_snapshot"))):
                    raise FirmanderError("NUMBER_COLLISION", "Issued number belongs to a different invoice", 4)
                basename = f"{safe_number(model.invoice_number)}_{model.issue_date}"
                final_path = root / "documents" / "issued" / basename / f"{basename}.yaml"
                if not final_path.is_file() or read_yaml(final_path) != issued:
                    raise FirmanderError("NUMBER_COLLISION", "Issued record path or content does not match expected location", 4)
                ensure_checksum(final_path)
                _archive_invoice_input(final_path, draft)
                state_path = root / "numbering" / "issued.yaml"
                state = numbering_state(root)
                state["years"][str(model.year)] = {
                    "format": model.number_format,
                    "last_issued": max(model.sequence, state["years"].get(str(model.year), {}).get("last_issued", 0)),
                    "first_number": series_for_year(company, model.year)[1],
                    "reset": series_for_year(company, model.year)[2],
                }
                write_yaml(state_path, state)
                stale = _draft_path(root)
                assert stale is not None
                stale.unlink()
                sync_directory(stale.parent)
                return {"invoice_number": model.invoice_number, "recovered": True,
                        "issued_yaml": str(final_path),
                        "input_yaml": str(_issued_input_path(final_path)),
                        "amounts": issued["amounts"],
                        "notice": "Previously issued local YAML found; no duplicate created."}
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
        final = {**draft, "status": "issued", "issuer_snapshot": identity,
                 "customer_snapshot": customer, "amounts": amount,
                 "delivery": "not_sent", "artifact_status": "local_yaml_only",
                 "numbering_series": {"first_number": first, "reset": reset}}
        basename = f"{safe_number(model.invoice_number)}_{model.issue_date}"
        folder = root / "documents" / "issued" / basename
        if folder.exists():
            if folder.is_dir() and not any(folder.iterdir()):
                # Recovery for an interrupted mkdir before YAML was created.
                folder.rmdir()
            else:
                raise FirmanderError("NUMBER_COLLISION", f"Issued document folder already exists: {folder}", 4)
        folder.mkdir(mode=0o700, parents=True)
        path = folder / f"{basename}.yaml"
        write_yaml(path, final, create_only=True)
        ensure_checksum(path)
        source_path = _archive_invoice_input(path, draft)
        # A crash before this point leaves an issued record that next_number() scans.
        # Store high-water state after the durable issued document exists.
        state_path = root / "numbering" / "issued.yaml"
        state = numbering_state(root)
        state["years"][str(model.year)] = {"format": model.number_format,
                                            "last_issued": model.sequence,
                                            "first_number": first,
                                            "reset": reset}
        write_yaml(state_path, state)
        existing_path = _draft_path(root)
        assert existing_path is not None
        existing_path.unlink()
        sync_directory(existing_path.parent)
        return {"invoice_number": model.invoice_number, "issued_yaml": str(path),
                "input_yaml": str(source_path),
                "amounts": amount, "notice": "LOCAL YAML ONLY — no PDF, UBL XML or Peppol transmission"}


def list_issued(root: Path) -> list[dict[str, Any]]:
    entries = read_issued(root)
    return [
        {"invoice_number": doc["invoice_number"], "issue_date": doc["issue_date"],
         "customer_id": doc["customer_id"], "total": doc["amounts"]["total"],
         "currency": doc["currency"]}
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
                "total": amounts["total"],
                "currency": draft["currency"],
                "provisional": True,
            })
    if status in {"all", "issued"}:
        result.extend({"status": "issued", **row, "provisional": False}
                      for row in reversed(list_issued(root)))
    return result
