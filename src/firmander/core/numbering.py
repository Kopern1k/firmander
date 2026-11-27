"""Invoice number series. Human invoice numbers are not filesystem paths."""

from __future__ import annotations

import re
import hashlib
from pathlib import Path
from typing import Any

from .errors import FirmanderError
from .storage import read_yaml, write_yaml, sync_directory, locked

_TOKEN = re.compile(r"\{N{1,9}\}")
_ALLOWED = re.compile(r"^[A-Za-z0-9_ ./+-]+$")


def validate_number_format(fmt: str) -> None:
    """Exactly one numeric placeholder; no path-like sequences or unknown tokens."""
    if not isinstance(fmt, str) or len(fmt) > 80:
        raise ValueError("NUMBER_FORMAT_INVALID: format must be a short string")
    matches = _TOKEN.findall(fmt)
    if len(matches) != 1:
        raise ValueError("NUMBER_FORMAT_INVALID: expected exactly one {N}, {NN}, ... token")
    text = _TOKEN.sub("1", fmt.replace("{YYYY}", "2027").replace("{YY}", "27"))
    if (not _ALLOWED.fullmatch(text) or "{" in text or "}" in text
            or ".." in text or fmt.startswith(('/', '.')) or fmt.endswith(('/', '.'))):
        raise ValueError("NUMBER_FORMAT_INVALID: unsupported characters in numbering format")


def render_number(fmt: str, year: int, sequence: int) -> str:
    validate_number_format(fmt)
    if not 1 <= sequence <= 999_999_999:
        raise FirmanderError("NUMBER_OVERFLOW", "Numbering sequence exceeds limit", 3)
    return _TOKEN.sub(lambda m: str(sequence).zfill(len(m.group()) - 2),
                      fmt.replace("{YYYY}", str(year)).replace("{YY}", str(year)[-2:]))


def safe_number(value: str) -> str:
    """Display number may have '/', but cannot become a path traversal."""
    output = re.sub(r"[^A-Za-z0-9_.-]", "_", value)
    if not output or output.startswith("."):
        raise FirmanderError("NUMBER_FORMAT_INVALID", "Unsafe invoice number", 3)
    return output


def series_for_year(company: dict[str, Any], year: int) -> tuple[str, int, str]:
    numbering = company["invoicing"]["numbering"]
    specific = numbering.get("years", {}).get(str(year), {})
    fmt = specific.get("format") or numbering["format"]
    start = specific.get("first_number") or 1
    validate_number_format(fmt)
    return fmt, start, numbering.get("reset", "yearly")


def numbering_state(root: Path) -> dict[str, Any]:
    path = root / "numbering" / "issued.yaml"
    state = read_yaml(path) if path.exists() else {"schema_version": 1, "years": {}}
    if (state.get("schema_version") != 1 or not isinstance(state.get("years"), dict)
            or any(not isinstance(key, str) or not re.fullmatch(r"[12][0-9]{3}", key)
                   or not isinstance(value, dict)
                   or not isinstance(value.get("last_issued"), int)
                   or isinstance(value.get("last_issued"), bool)
                   or value["last_issued"] < 1
                   or not isinstance(value.get("format"), str)
                   for key, value in state["years"].items())):
        raise FirmanderError("NUMBER_STATE_INVALID", f"Invalid invoice numbering state: {path}", 3)
    return state


def read_issued(root: Path) -> list[dict[str, Any]]:
    """Scan immutable YAML files too: recovery after power loss before state update."""
    result = []
    for path in (root / "documents" / "issued").glob("*/*.yaml"):
        # Only the document matching its containing directory is an issued
        # record. Adjacent *.input.yaml files are source snapshots, not invoices.
        if path.name != f"{path.parent.name}.yaml":
            continue
        checksum = path.with_suffix(".sha256")
        if checksum.is_file():
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            expected = f"{digest}  {path.name}\n".encode("ascii")
            if checksum.read_bytes() != expected:
                raise FirmanderError("DOCUMENT_HASH_MISMATCH", f"Issued document changed: {path}", 4)
        doc = read_yaml(path)
        if doc.get("status") == "issued" and doc.get("document_type") == "invoice":
            required = ("invoice_number", "sequence", "year", "number_format", "issue_date", "customer_id", "amounts")
            if (not all(key in doc for key in required)
                    or not isinstance(doc["sequence"], int)
                    or isinstance(doc["sequence"], bool)
                    or not isinstance(doc["year"], int)
                    or isinstance(doc["year"], bool)
                    or not isinstance(doc["invoice_number"], str)
                    or not isinstance(doc["amounts"], dict)):
                raise FirmanderError("ISSUED_DOCUMENT_INVALID", f"Corrupt issued record: {path}", 4)
            result.append(doc)
    return result


def next_number(root: Path, company: dict[str, Any], year: int) -> tuple[str, int, str]:
    fmt, start, reset = series_for_year(company, year)
    state = numbering_state(root)
    year_state = state["years"].get(str(year))
    if year_state and year_state["format"] != fmt:
        raise FirmanderError("NUMBER_FORMAT_LOCKED", f"Number format for {year} is already in use", 4)
    if year_state and (year_state.get("first_number", start) != start
                       or year_state.get("reset", reset) != reset):
        raise FirmanderError("NUMBER_SERIES_LOCKED", f"Number series for {year} is already in use", 4)
    issued = read_issued(root)
    for doc in issued:
        if doc["year"] == year and doc.get("number_format") != fmt:
            raise FirmanderError("NUMBER_FORMAT_LOCKED", f"Existing invoice in {year} uses another format", 4)
    last_year = max(
        [doc["sequence"] for doc in issued if doc["year"] == year]
        + ([year_state["last_issued"]] if year_state else [0])
    )
    if reset == "never":
        previous = [doc["sequence"] for doc in issued if doc["year"] < year]
        previous.extend(entry["last_issued"] for key, entry in state["years"].items() if int(key) < year)
        last_year = max(last_year, max(previous, default=0))
    sequence = max(start, last_year + 1)
    number = render_number(fmt, year, sequence)
    if any(doc["invoice_number"] == number for doc in issued):
        raise FirmanderError("NUMBER_COLLISION", f"Invoice number already issued: {number}", 4)
    return number, sequence, fmt


def ensure_numbering_compatible(root: Path, updated_company: dict[str, Any], *,
                                allow_draft_renumber: bool = False) -> None:
    """Validate edits before committing them, protecting issued docs and drafts."""
    from .validation import check_company
    check_company(updated_company)
    state = numbering_state(root)
    issued = read_issued(root)
    years = {int(y) for y in state["years"]} | {doc["year"] for doc in issued}
    for year in years:
        # This checks locked format, first number, reset policy and collisions.
        next_number(root, updated_company, year)
    draft_paths = list((root / "drafts").glob("*.draft.yaml"))
    if len(draft_paths) > 1:
        raise FirmanderError("MULTIPLE_DRAFTS", "More than one draft exists", 4)
    for path in draft_paths:
        doc = read_yaml(path)
        if doc.get("status") != "draft" or not isinstance(doc.get("year"), int):
            raise FirmanderError("DRAFT_INVALID", f"Invalid draft at {path}", 4)
        if (any(item["invoice_number"] == doc.get("invoice_number") for item in issued)
                or path.name != f"{safe_number(doc.get('invoice_number', ''))}.draft.yaml"):
            raise FirmanderError("DRAFT_ALREADY_ISSUED", "Draft is not safe to renumber", 4)
        if next_number(root, updated_company, doc["year"])[0] != doc.get("invoice_number"):
            if not allow_draft_renumber:
                raise FirmanderError("NUMBER_STATE_CHANGED", "Numbering change conflicts with active draft; use 'invoice numbering setup' to confirm renumbering", 4)



def draft_renumber_preview(root: Path, updated_company: dict[str, Any]) -> dict[str, Any] | None:
    """Determine proposed number without mutating the active draft."""
    ensure_numbering_compatible(root, updated_company, allow_draft_renumber=True)
    paths = sorted((root / "drafts").glob("*.draft.yaml"))
    if not paths:
        return None
    doc = read_yaml(paths[0])
    target, sequence, mask = next_number(root, updated_company, doc["year"])
    if doc["invoice_number"] == target and doc["sequence"] == sequence and doc["number_format"] == mask:
        return None
    return {"old_number": doc["invoice_number"], "new_number": target,
            "year": doc["year"], "sequence": sequence, "format": mask}


def _journal_path(root: Path) -> Path:
    return root / ".firmander" / "numbering-change.yaml"


def _finish_pending_change_locked(root: Path) -> None:
    """Replay an explicitly confirmed draft renumber after an interrupted write.

    This operation MUST run under the company lock. The journal is durable
    before changes to either document and all operations are idempotent.
    """
    path = _journal_path(root)
    if not path.exists():
        return
    record = read_yaml(path)
    required = {"before_company", "after_company", "old_draft", "new_draft"}
    if set(record) != required or not all(isinstance(record[k], dict) for k in required):
        raise FirmanderError("NUMBER_RECOVERY_INVALID", f"Invalid journal at {path}", 4)
    old_doc, new_doc = record["old_draft"], record["new_draft"]
    # File names are *derived* from validated document data, never from journal paths.
    from .invoice_models import InvoiceDraft
    from pydantic import ValidationError
    try:
        old_doc = InvoiceDraft.model_validate(old_doc).model_dump(mode="json")
        new_doc = InvoiceDraft.model_validate(new_doc).model_dump(mode="json")
    except (ValidationError, ValueError) as exc:
        raise FirmanderError("NUMBER_RECOVERY_INVALID", f"Invalid draft in journal: {exc}", 4) from exc
    old_path = root / "drafts" / f"{safe_number(old_doc['invoice_number'])}.draft.yaml"
    new_path = root / "drafts" / f"{safe_number(new_doc['invoice_number'])}.draft.yaml"
    if old_path == new_path:
        # Number text may be unchanged but sequence/format changed.
        # Journal a single-file replacement instead of creating a duplicate.
        if old_doc == new_doc:
            raise FirmanderError("NUMBER_RECOVERY_INVALID", "Redundant renumber journal", 4)
    existing_company = read_yaml(root / "company.yaml")
    if existing_company not in (record["before_company"], record["after_company"]):
        raise FirmanderError("NUMBER_RECOVERY_CONFLICT", "Company file changed during numbering recovery", 4)
    if old_path.exists() and read_yaml(old_path) != old_doc and old_path != new_path:
        raise FirmanderError("NUMBER_RECOVERY_CONFLICT", "Original draft changed during recovery", 4)
    if new_path.exists() and read_yaml(new_path) not in (new_doc, old_doc if old_path == new_path else new_doc):
        raise FirmanderError("NUMBER_RECOVERY_CONFLICT", "New draft path is occupied", 4)
    if not old_path.exists() and not new_path.exists():
        raise FirmanderError("NUMBER_RECOVERY_CONFLICT", "Both old and new draft files missing", 4)
    if old_path != new_path:
        if not new_path.exists():
            write_yaml(new_path, new_doc, create_only=True)
    elif read_yaml(old_path) != new_doc:
        write_yaml(old_path, new_doc)
    if existing_company != record["after_company"]:
        write_yaml(root / "company.yaml", record["after_company"])
    if old_path != new_path and old_path.exists():
        old_path.unlink()
        sync_directory(old_path.parent)
    path.unlink()
    sync_directory(path.parent)


def recover_pending_numbering(root: Path) -> None:
    """Make the journaled two-file change complete before using draft or config."""
    if _journal_path(root).exists():
        with locked(root / ".firmander" / "lock"):
            _finish_pending_change_locked(root)


def save_numbering_company_locked(root: Path, revised: dict[str, Any], *,
                                  allow_draft_renumber: bool = False) -> dict[str, Any] | None:
    """Commit updated company plus (if explicitly approved) renumbered draft.

    The caller holds the company lock. Never silently renumber a draft.
    """
    _finish_pending_change_locked(root)
    changed = draft_renumber_preview(root, revised)
    if changed and not allow_draft_renumber:
        raise FirmanderError("NUMBER_STATE_CHANGED", "Confirm draft renumbering in the interactive setup", 4)
    if not changed:
        ensure_numbering_compatible(root, revised)
        write_yaml(root / "company.yaml", revised)
        return None
    paths = sorted((root / "drafts").glob("*.draft.yaml"))
    old_doc = read_yaml(paths[0])
    new_doc = {**old_doc, "invoice_number": changed["new_number"],
               "sequence": changed["sequence"], "number_format": changed["format"]}
    record = {"before_company": read_yaml(root / "company.yaml"), "after_company": revised,
              "old_draft": old_doc, "new_draft": new_doc}
    write_yaml(_journal_path(root), record, create_only=True)
    _finish_pending_change_locked(root)
    return changed


def configure_numbering(root: Path, year: int, number_format: str | None = None,
                        first_number: int | None = None, reset: str | None = None, *,
                        allow_draft_renumber: bool = False) -> tuple[str, int, str]:
    """Atomic, validated per-company numbering update; never edits high-water state."""
    from .company import company_doc
    if not 2000 <= year <= 2999:
        raise FirmanderError("NUMBER_YEAR_INVALID", "Year must be between 2000 and 2999", 3)
    if reset is not None and reset not in ("yearly", "never"):
        raise FirmanderError("NUMBER_RESET_INVALID", "Use yearly or never", 3)
    if number_format is not None:
        try:
            validate_number_format(number_format)
        except ValueError as exc:
            raise FirmanderError("NUMBER_FORMAT_INVALID", str(exc), 3) from exc
    if first_number is not None and (not isinstance(first_number, int)
                                     or not 1 <= first_number <= 999_999_999):
        raise FirmanderError("NUMBER_FIRST_INVALID", "Invalid first number", 3)
    with locked(root / ".firmander" / "lock"):
        _finish_pending_change_locked(root)
        current = company_doc(root)
        numbering = current["invoicing"]["numbering"]
        override = numbering.setdefault("years", {}).setdefault(str(year), {})
        if number_format is not None:
            override["format"] = number_format
        if first_number is not None:
            override["first_number"] = first_number
        if reset is not None:
            numbering["reset"] = reset
        ensure_numbering_compatible(root, current, allow_draft_renumber=allow_draft_renumber)
        preview = next_number(root, current, year)
        save_numbering_company_locked(root, current, allow_draft_renumber=allow_draft_renumber)
        return preview
