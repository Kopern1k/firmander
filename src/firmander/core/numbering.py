"""Invoice number series. Human invoice numbers are not filesystem paths."""

from __future__ import annotations

import re
import hashlib
from pathlib import Path
from typing import Any

from .errors import FirmanderError
from .storage import read_yaml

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
