"""Versioned, human-friendly issued-invoice paths and a single integrity manifest.

New records live under year/sources/<number>/issued.yaml. The invoice PDF and
reusable input are displayed beside each other in year/. Old layouts remain
readable in place and are *never* silently migrated.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
from typing import Any, Iterable

from .errors import FirmanderError
from .storage import read_yaml, write_yaml, write_bytes_atomic


@dataclass(frozen=True)
class IssuedPaths:
    record: Path
    input: Path
    pdf: Path
    manifest: Path


def paths_for(root: Path, invoice_number: str, issue_date: str) -> IssuedPaths:
    from .numbering import safe_number
    name = safe_number(invoice_number)
    if len(issue_date) < 4 or not issue_date[:4].isdigit():
        raise FirmanderError('ISSUED_DOCUMENT_INVALID', 'Invalid issued invoice year', 4)
    year_dir = root / 'documents' / 'issued' / issue_date[:4]
    directory = year_dir / 'sources' / name
    return IssuedPaths(directory / 'issued.yaml', year_dir / f'{name}.input.yaml',
                       year_dir / f'{name}.pdf', directory / 'manifest.yaml')


def paths_from_record(root: Path, record: dict[str, Any]) -> IssuedPaths:
    return paths_for(root, record['invoice_number'], record['issue_date'])


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_manifest(paths: IssuedPaths) -> None:
    manifest = read_yaml(paths.manifest)
    if manifest.get('schema_version') != 1 or not isinstance(manifest.get('sha256'), dict):
        raise FirmanderError('DOCUMENT_HASH_MISMATCH', f'Invalid manifest: {paths.manifest}', 4)
    mapping = {'issued': paths.record, 'input': paths.input, 'pdf': paths.pdf}
    if set(manifest['sha256']) != set(mapping):
        raise FirmanderError('DOCUMENT_HASH_MISMATCH', f'Incomplete manifest: {paths.manifest}', 4)
    for key, path in mapping.items():
        if not path.is_file() or _hash(path) != manifest['sha256'][key]:
            raise FirmanderError('DOCUMENT_HASH_MISMATCH', f'Issued artifact was changed or removed: {path}', 4)


def write_manifest(paths: IssuedPaths) -> None:
    """Create only after all artifacts exist; never rewrite a committed manifest."""
    if paths.manifest.exists():
        verify_manifest(paths)
        return
    mapping = {'issued': paths.record, 'input': paths.input, 'pdf': paths.pdf}
    for path in mapping.values():
        if not path.is_file():
            raise FirmanderError('ISSUED_DOCUMENT_INVALID', f'Missing issued artifact: {path}', 4)
    write_yaml(paths.manifest, {'schema_version': 1, 'sha256': {
        key: _hash(path) for key, path in mapping.items()
    }}, create_only=True)


def iter_records(root: Path) -> Iterable[tuple[Path, dict[str, Any], bool]]:
    """Yield (canonical record path, data, new_layout). Validate metadata on read.

    A missing manifest is allowed *only* while a draft remains for interrupted
    issue recovery; otherwise its absence is an integrity failure.
    """
    base = root / 'documents' / 'issued'
    for path in sorted(base.glob('*/*.yaml')):
        # Older immutable record: <number>_<date>/<same>.yaml
        if path.name != f'{path.parent.name}.yaml':
            continue
        sidecar = path.with_suffix('.sha256')
        if sidecar.is_file():
            expected = f'{_hash(path)}  {path.name}\n'.encode('ascii')
            if sidecar.read_bytes() != expected:
                raise FirmanderError('DOCUMENT_HASH_MISMATCH', f'Issued document changed: {path}', 4)
        yield path, read_yaml(path), False
    for path in sorted(base.glob('*/sources/*/issued.yaml')):
        doc = read_yaml(path)
        paths = paths_from_record(root, doc)
        if path != paths.record:
            raise FirmanderError('ISSUED_DOCUMENT_INVALID', f'Issued record in unexpected path: {path}', 4)
        if paths.manifest.is_file():
            verify_manifest(paths)
        else:
            # Only the *matching* unfinished draft can authorize resume of a
            # canonical issued record whose manifest was never written.
            pending = []
            for draft_path in (root / 'drafts').glob('*.draft.yaml'):
                draft = read_yaml(draft_path)
                if (draft.get('invoice_number') == doc.get('invoice_number')
                        and draft.get('status') == 'draft'):
                    pending.append(draft)
            if len(pending) != 1:
                raise FirmanderError('DOCUMENT_HASH_MISMATCH', f'Missing integrity manifest: {paths.manifest}', 4)
        yield path, doc, True
