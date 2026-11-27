"""Common units plus company-local reusable unit codes.

Arbitrary user units are allowed in draft invoices, but Peppol/UBL export must
later require an explicit UNECE Rec 20 mapping, never guess one from a label.
"""
from __future__ import annotations

from pathlib import Path
import re

from .errors import FirmanderError
from .storage import locked, read_yaml, write_yaml

COMMON_UNITS: tuple[tuple[str, str], ...] = (
    ('h', 'hour'), ('hr', 'hour'), ('pcs', 'pieces'), ('ks', 'pieces'),
    ('day', 'day'), ('kg', 'kilogram'), ('m', 'metre'),
    ('m2', 'square metre'), ('km', 'kilometre'), ('service', 'service'),
)
_CODE = re.compile(r'[A-Za-z][A-Za-z0-9._-]{0,19}\Z')


def validate_unit_code(value: str) -> str:
    if not isinstance(value, str) or not _CODE.fullmatch(value):
        raise ValueError('Unit must start with a letter and use 1–20 letters, digits, dot, underscore or hyphen')
    return value


def _custom_units(root: Path) -> dict[str, str]:
    path = root / 'units.yaml'
    if not path.exists():
        return {}
    data = read_yaml(path)
    if data.get('schema_version') != 1 or not isinstance(data.get('units'), dict):
        raise FirmanderError('UNITS_INVALID', f'Invalid unit catalog: {path}', 3)
    entries: dict[str, str] = {}
    for code, label in data['units'].items():
        try:
            validate_unit_code(code)
        except ValueError as exc:
            raise FirmanderError('UNITS_INVALID', str(exc), 3) from exc
        if not isinstance(label, str) or not label.strip() or len(label) > 100:
            raise FirmanderError('UNITS_INVALID', f'Invalid label for unit {code}', 3)
        entries[code] = label.strip()
    return entries


def list_units(root: Path) -> list[tuple[str, str]]:
    """Return user-selectable unit codes; service template codes are also known."""
    units = dict(COMMON_UNITS)
    units.update(_custom_units(root))
    from .services_catalog import list_services
    for template in list_services(root):
        units.setdefault(template['unit'], template['unit'])
    return list(units.items())


def add_unit(root: Path, code: str, label: str | None = None) -> Path:
    code = validate_unit_code(code)
    label = (label or code).strip()
    if not label or len(label) > 100:
        raise FirmanderError('UNITS_INVALID', 'Unit label must contain 1–100 characters', 3)
    path = root / 'units.yaml'
    with locked(root / '.firmander' / 'lock'):
        if code in dict(COMMON_UNITS) or code in _custom_units(root):
            raise FirmanderError('UNIT_EXISTS', f'Unit already exists: {code}', 4)
        entries = _custom_units(root)
        entries[code] = label
        write_yaml(path, {'schema_version': 1, 'units': entries})
    return path
