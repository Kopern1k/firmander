"""Company-local, optional YAML catalog of repeatable invoice line defaults.

Catalog entries are never linked to issued documents: selecting a service
copies description/unit/price/VAT into the invoice draft for independent edits.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError, field_validator, model_validator

from .errors import FirmanderError
from .invoice_models import InvoiceLine
from .models import StrictModel, _slug
from .storage import locked, read_yaml, write_yaml


class ServiceTemplate(StrictModel):
    schema_version: Literal[1]
    id: str
    description: str = Field(min_length=1, max_length=500)
    unit: str = Field(default='pcs', min_length=1, max_length=20)
    unit_price: str
    vat_rate: str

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


def add_service(root: Path, data: dict) -> Path:
    template = _parse(data)
    dest = root / 'services' / f'{template.id}.yaml'
    with locked(root / '.firmander' / 'lock'):
        write_yaml(dest, template.model_dump(), create_only=True)
    return dest


def get_service(root: Path, service_id: str) -> dict:
    try:
        _slug(service_id)
    except ValueError as exc:
        raise FirmanderError('SERVICE_INVALID', str(exc), 3) from exc
    model = _parse(read_yaml(root / 'services' / f'{service_id}.yaml'))
    if model.id != service_id:
        raise FirmanderError('SERVICE_ID_MISMATCH', f'Service ID in file differs from {service_id}', 3)
    return model.model_dump()


def list_services(root: Path) -> list[dict]:
    return [get_service(root, path.stem) for path in sorted((root / 'services').glob('*.yaml'))]
