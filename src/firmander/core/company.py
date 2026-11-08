"""Per-company data is independent from the global profile registry."""

from __future__ import annotations

from pathlib import Path
from datetime import date
from typing import Any

from .errors import FirmanderError
from .storage import locked, read_yaml, write_yaml
from .validation import check_company, date_iso


def initialize_company(root: Path, doc: dict[str, Any]) -> None:
    check_company(doc)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with locked(root / ".firmander" / "lock"):
        if (root / "company.yaml").exists():
            raise FirmanderError("DATA_DIR_EXISTS", f"Company data already exists at {root}", 4)
        for subdir in (
            "customers", "suppliers", "services", "templates", "drafts", "queue", "documents/issued",
            "documents/received", "documents/quotations", "statistics/history", "exports", "imports"
        ):
            (root / subdir).mkdir(mode=0o700, parents=True, exist_ok=True)
        write_yaml(root / "company.yaml", doc, create_only=True)
        write_yaml(root / "lifecycle.yaml", {
            "schema_version": 1,
            "operational": {"status": "active"},
            "suspensions": [],
            "reminders": {"before_resume_days": [90, 30, 7], "tasks": []},
        }, create_only=True)


def company_doc(root: Path) -> dict[str, Any]:
    doc = read_yaml(root / "company.yaml")
    check_company(doc)
    return doc


def lifecycle_doc(root: Path) -> dict[str, Any]:
    path = root / "lifecycle.yaml"
    doc = read_yaml(path) if path.exists() else {
        "schema_version": 1, "operational": {"status": "active"}, "suspensions": []
    }
    if doc.get("schema_version") != 1 or not isinstance(doc.get("operational"), dict):
        raise FirmanderError("LIFECYCLE_INVALID", "Invalid lifecycle.yaml", 3)
    if doc["operational"].get("status") not in ("active", "paused"):
        raise FirmanderError("LIFECYCLE_INVALID", "Expected active/paused status", 3)
    if not isinstance(doc.get("suspensions"), list):
        raise FirmanderError("LIFECYCLE_INVALID", "suspensions must be a list", 3)
    for period in doc["suspensions"]:
        if not isinstance(period, dict):
            raise FirmanderError("LIFECYCLE_INVALID", "Invalid suspension entry", 3)
        start = date_iso(period.get("from"), "suspensions.from")
        if period.get("until") is not None:
            end = date_iso(period["until"], "suspensions.until")
            if end < start:
                raise FirmanderError("LIFECYCLE_INVALID", "End before start", 3)
    return doc


def pause_company(root: Path, start: str, until: str | None, note: str | None) -> None:
    start = date_iso(start, "from")
    if until is not None:
        until = date_iso(until, "until")
        if until < start:
            raise FirmanderError("INVALID_DATE", "Suspension end is before its start", 3)
    with locked(root / ".firmander" / "lock"):
        doc = lifecycle_doc(root)
        if doc["operational"]["status"] == "paused":
            raise FirmanderError("ALREADY_PAUSED", "Company profile already paused", 4)
        doc["operational"]["status"] = "paused"
        doc["suspensions"].append({
            "from": start, "until": until, "note": note, "resumed_on": None
        })
        write_yaml(root / "lifecycle.yaml", doc)


def resume_company(root: Path, resumed_on: str) -> None:
    resumed_on = date_iso(resumed_on, "resumed_on")
    with locked(root / ".firmander" / "lock"):
        doc = lifecycle_doc(root)
        if doc["operational"]["status"] != "paused":
            raise FirmanderError("NOT_PAUSED", "Company profile is not paused", 4)
        last = doc["suspensions"][-1]
        if resumed_on < date_iso(last["from"], "suspensions.from"):
            raise FirmanderError("INVALID_DATE", "Resume date precedes suspension", 3)
        last["resumed_on"] = resumed_on
        doc["operational"]["status"] = "active"
        write_yaml(root / "lifecycle.yaml", doc)


def status_info(root: Path, today: date | None = None) -> dict[str, Any]:
    doc = lifecycle_doc(root)
    status = doc["operational"]["status"]
    result: dict[str, Any] = {"status": status}
    if status == "paused" and doc["suspensions"]:
        period = doc["suspensions"][-1]
        result["paused_since"] = date_iso(period["from"], "suspensions.from")
        result["planned_resume"] = (
            date_iso(period["until"], "suspensions.until") if period.get("until") else None
        )
        if result["planned_resume"] is not None:
            remaining = (date.fromisoformat(result["planned_resume"]) - (today or date.today())).days
            result["days_until_planned_resume"] = remaining
            reminder_days = doc.get("reminders", {}).get("before_resume_days", [90, 30, 7])
            if not isinstance(reminder_days, list) or any(
                not isinstance(v, int) or isinstance(v, bool) or v < 0 for v in reminder_days
            ):
                raise FirmanderError("LIFECYCLE_INVALID", "Invalid reminder thresholds", 3)
            result["reminder_due"] = remaining <= max(reminder_days, default=0)
    return result
