"""Company-local, optional YAML catalog of repeatable invoice line defaults.

Catalog entries are never linked to issued documents: selecting a service
copies description/unit/price/VAT into the invoice draft for independent edits.
"""

from __future__ import annotations

from pathlib import Path
from datetime import datetime, timezone
from typing import Literal
import re

from pydantic import Field, ValidationError, field_validator, model_validator

from .errors import FirmanderError
from .invoice_models import InvoiceLine
from .models import StrictModel, _slug
from .storage import locked, read_yaml, write_yaml, sync_directory
from .company import company_doc


class ServiceTemplate(StrictModel):
    schema_version: Literal[1]
    id: str
    description: str = Field(min_length=1, max_length=500)
    unit: str = Field(default='pcs', min_length=1, max_length=20)
    unit_price: str
    vat_rate: str
    # Service ordering metadata lives with the service itself, not in an index.
    # Older YAML files remain readable and are upgraded once when listed.
    created_at: str | None = None
    created_seq: int | None = Field(default=None, ge=1)

    @field_validator('created_at')
    @classmethod
    def validate_created_at(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str) or not re.fullmatch(
            r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z', value
        ):
            raise ValueError('created_at must be a UTC ISO 8601 timestamp ending in Z')
        try:
            datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError as exc:
            raise ValueError('created_at must be a valid UTC timestamp') from exc
        return value

    @field_validator('id')
    @classmethod
    def valid_id(cls, value: str) -> str:
        return _slug(value)

    @model_validator(mode='after')
    def valid_line(self) -> 'ServiceTemplate':
        line = InvoiceLine.model_validate({
            'description': self.description,
            'unit': self.unit,
            'quantity': '1',
            'unit_price': self.unit_price,
            'vat_rate': self.vat_rate,
        })
        self.unit_price = line.unit_price
        self.vat_rate = line.vat_rate
        return self


def _parse(doc: dict) -> ServiceTemplate:
    try:
        return ServiceTemplate.model_validate(doc)
    except (ValidationError, ValueError) as exc:
        raise FirmanderError('SERVICE_INVALID', str(exc), 3) from exc


def _service_files(root: Path) -> dict[str, Path]:
    # Deleted or renamed files disappear from the catalog naturally.
    return {
        path.stem: path
        for path in (root / 'services').glob('*.yaml')
        if path.is_file() and not path.name.startswith('.')
    }


def _load_existing(root: Path) -> dict[str, tuple[Path, ServiceTemplate]]:
    records = {}
    for service_id, path in _service_files(root).items():
        service = _parse(read_yaml(path))
        if service.id != service_id:
            raise FirmanderError('SERVICE_ID_MISMATCH',
                                 f'Service ID in {path} differs from filename', 3)
        records[service_id] = (path, service)
    return records


def _legacy_order(root: Path, files: dict[str, tuple[Path, ServiceTemplate]]) -> list[str]:
    """Read the a28 index *only* to migrate, never for normal service display."""
    old_index = root / '.firmander' / 'service-order.yaml'
    indexed: list[str] = []
    if old_index.exists():
        try:
            data = read_yaml(old_index)
            ids = data.get('service_ids')
            if isinstance(ids, list) and all(isinstance(v, str) for v in ids):
                indexed = list(dict.fromkeys(sid for sid in ids if sid in files))
        except FirmanderError:
            # A damaged *optional* legacy index must not block valid services.
            indexed = []
    unindexed = sorted((sid for sid in files if sid not in indexed),
                       key=lambda sid: (files[sid][0].stat().st_mtime_ns, sid))
    return indexed + unindexed


def _migrate_metadata_locked(root: Path) -> dict[str, tuple[Path, ServiceTemplate]]:
    """Upgrade old catalogs once, under the company lock.

    Existing a28 order wins during migration. Without an index, the modification
    timestamps are only a *best-effort* ordering for old files. Afterwards,
    created_seq and created_at live with each YAML service and stay stable on edits.
    """
    records = _load_existing(root)
    old_index = root / '.firmander' / 'service-order.yaml'
    # A manually copied service may carry the source file's created_seq.
    # Keep the older file's position and treat duplicate positions as newly
    # added. This makes manual copying robust without a central index.
    seen_sequences: set[int] = set()
    if not old_index.exists():
        for sid in sorted(records, key=lambda sid: (
            records[sid][0].stat().st_mtime_ns, sid
        )):
            path, svc = records[sid]
            if svc.created_seq is not None:
                if svc.created_seq in seen_sequences:
                    records[sid] = (path, svc.model_copy(update={'created_seq': None}))
                else:
                    seen_sequences.add(svc.created_seq)
    missing = [sid for sid, (_, svc) in records.items()
               if svc.created_seq is None or svc.created_at is None]
    if not missing and not old_index.exists():
        return records

    # On a partially completed migration, keep existing positions, then append
    # missing services. On the first migration preserve the a28 index ordering.
    if old_index.exists():
        desired = _legacy_order(root, records)
        planned = {sid: rank for rank, sid in enumerate(desired, 1)}
    else:
        planned = {}
        next_rank = max((svc.created_seq or 0 for _, svc in records.values()), default=0)
        for sid in sorted(missing, key=lambda sid: (
            records[sid][0].stat().st_mtime_ns, sid
        )):
            next_rank += 1
            planned[sid] = next_rank
    # Preserve timestamps assigned on prior attempts, and take the file's
    # pre-migration mtime as approximate creation time for legacy services.
    for sid in (_legacy_order(root, records) if old_index.exists() else
                sorted(missing, key=lambda sid: planned[sid])):
        path, svc = records[sid]
        if svc.created_seq is None or svc.created_at is None:
            changed = svc.model_copy(deep=True)
            if changed.created_seq is None:
                changed.created_seq = planned[sid]
            if changed.created_at is None:
                changed.created_at = datetime.fromtimestamp(
                    path.stat().st_mtime, timezone.utc
                ).isoformat(timespec='microseconds').replace('+00:00', 'Z')
            write_yaml(path, changed.model_dump(exclude_none=True))
            records[sid] = (path, changed)
    # Every file has its own metadata; the obsolete sidecar is safe to remove.
    if old_index.exists():
        old_index.unlink()
        sync_directory(old_index.parent)
    return records


def _ensure_metadata(root: Path) -> dict[str, tuple[Path, ServiceTemplate]]:
    # This first read may perform a one-time migration of legacy YAML entries.
    with locked(root / '.firmander' / 'lock'):
        return _migrate_metadata_locked(root)


def add_service(root: Path, data: dict) -> Path:
    template = _parse(data)
    dest = root / 'services' / f'{template.id}.yaml'
    with locked(root / '.firmander' / 'lock'):
        if dest.exists():
            raise FirmanderError('ALREADY_EXISTS', f'File already exists: {dest}', 4)
        records = _migrate_metadata_locked(root)
        template.created_seq = max((svc.created_seq or 0 for _, svc in records.values()), default=0) + 1
        template.created_at = datetime.now(timezone.utc).isoformat(
            timespec='microseconds'
        ).replace('+00:00', 'Z')
        write_yaml(dest, template.model_dump(exclude_none=True), create_only=True)
    return dest


def get_service(root: Path, service_id: str) -> dict:
    try:
        _slug(service_id)
    except ValueError as exc:
        raise FirmanderError('SERVICE_INVALID', str(exc), 3) from exc
    model = _parse(read_yaml(root / 'services' / f'{service_id}.yaml'))
    if model.id != service_id:
        raise FirmanderError('SERVICE_ID_MISMATCH', f'Service ID in file differs from {service_id}', 3)
    return model.model_dump(exclude_none=True)


def service_sort(root: Path) -> str:
    return company_doc(root).get('services', {}).get('sort', 'created')


def set_service_sort(root: Path, sorting: str) -> None:
    if sorting not in ('created', 'name'):
        raise FirmanderError('SERVICE_SORT_INVALID', 'Expected created or name', 3)
    from .validation import check_company
    with locked(root / '.firmander' / 'lock'):
        doc = company_doc(root)
        doc.setdefault('services', {})['sort'] = sorting
        check_company(doc)
        write_yaml(root / 'company.yaml', doc)


def list_services(root: Path, *, sort: str | None = None) -> list[dict]:
    order = sort if sort is not None else service_sort(root)
    if order not in ('created', 'name'):
        raise FirmanderError('SERVICE_SORT_INVALID', 'Expected created or name', 3)
    records = _ensure_metadata(root)
    if order == 'created':
        ids = sorted(records, key=lambda sid: (
            records[sid][1].created_seq or 0, sid
        ))
    else:
        ids = sorted(records, key=lambda sid: (
            records[sid][1].description.casefold(), sid
        ))
    return [records[sid][1].model_dump(exclude_none=True) for sid in ids]
