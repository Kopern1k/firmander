"""Year directories, source metadata, integrity and readable PDFs."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest

from firmander.cli.main import app
from firmander.core.errors import FirmanderError
from firmander.core.invoices import issue_draft, new_draft, list_issued, preview_draft_pdf
from firmander.core.issued_store import paths_for, verify_manifest
from firmander.core.storage import read_yaml
from test_invoices import setup_company, invoice_payload


def test_new_issued_artifacts_are_neatly_grouped_by_year(runner, sandbox):
    root = setup_company(runner, sandbox)
    first = new_draft(root, invoice_payload())
    result = issue_draft(root)
    year = root / 'documents' / 'issued' / '2026'
    safe = first['invoice_number']
    assert Path(result['issued_pdf']) == year / f'{safe}.pdf'
    assert Path(result['input_yaml']) == year / f'{safe}.input.yaml'
    assert Path(result['issued_yaml']) == year / 'sources' / safe / 'issued.yaml'
    assert set(p.name for p in year.iterdir()) == {f'{safe}.pdf', f'{safe}.input.yaml', 'sources'}
    assert Path(result['issued_pdf']).read_bytes().startswith(b'%PDF-')
    paths = paths_for(root, safe, first['issue_date'])
    verify_manifest(paths)
    assert set(read_yaml(paths.manifest)['sha256']) == {'pdf', 'input', 'issued'}
    assert len(list_issued(root)) == 1


def test_year_layout_is_stable_without_year_end_move(runner, sandbox):
    root = setup_company(runner, sandbox)
    first = new_draft(root, invoice_payload())
    first_result = issue_draft(root)
    second = deepcopy(invoice_payload())
    second['issue_date'] = '2027-01-05'
    second['supply_date'] = '2026-12-31'
    second['due_date'] = '2027-01-20'
    new_draft(root, second)
    second_result = issue_draft(root)
    assert Path(first_result['issued_pdf']).parent.name == '2026'
    assert Path(second_result['issued_pdf']).parent.name == '2027'
    assert Path(first_result['issued_pdf']).exists()
    assert len(list_issued(root)) == 2


def test_no_symlinks_and_manifest_detects_any_changed_pdf(runner, sandbox):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    issued = issue_draft(root)
    public_pdf = Path(issued['issued_pdf'])
    assert not public_pdf.is_symlink()
    public_pdf.write_bytes(public_pdf.read_bytes() + b'\nEXTRA\n')
    with pytest.raises(FirmanderError) as err:
        list_issued(root)
    assert err.value.code == 'DOCUMENT_HASH_MISMATCH'


def test_draft_pdf_preview_is_not_an_issued_invoice(runner, sandbox):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    target = root / 'drafts' / 'preview.pdf'
    preview_draft_pdf(root, target)
    assert target.read_bytes().startswith(b'%PDF-')
    assert not list((root / 'documents' / 'issued').glob('*'))
    assert list_issued(root) == []
    res = runner.invoke(app, ['--company', 'sro', 'invoice', 'preview'])
    assert res.exit_code == 0, res.output
    assert 'preview.pdf' in res.output
    assert list_issued(root) == []


def test_issued_pdf_contains_expected_numbers_and_sk_chars(runner, sandbox):
    from pypdf import PdfReader
    root = setup_company(runner, sandbox, vat_payer=True)
    doc = invoice_payload(vat_rate='23', unit_price='40', quantity='40')
    doc['items'][0]['description'] = 'Softvérové služby'
    new_draft(root, doc)
    result = issue_draft(root)
    text = ''.join(page.extract_text() or '' for page in PdfReader(result['issued_pdf']).pages)
    assert 'Softvérové služby' in text
    assert '1 600,00' in text
    assert '1 968,00' in text
    assert 'FV-2026-0001' in text


def test_preexisting_legacy_record_remains_readable(runner, sandbox):
    # Create a synthetic pre-a24 record with the old directory naming layout.
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    issued = issue_draft(root)
    from firmander.core.invoices import ensure_checksum, issued_invoice_input
    from firmander.core.storage import write_yaml
    from shutil import rmtree
    record = read_yaml(Path(issued['issued_yaml']))
    base = root / 'documents' / 'issued'
    rmtree(base / '2026')
    folder = base / 'FV-2026-0001_2026-11-08'
    legacy = folder / f'{folder.name}.yaml'
    write_yaml(legacy, record, create_only=True)
    ensure_checksum(legacy)
    assert len(list_issued(root)) == 1
    editable, archived = issued_invoice_input(root, issued['invoice_number'])
    assert not archived
    assert editable['customer_id'] == 'partner'


def test_preview_is_disposable_after_issue(runner, sandbox):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    preview = root / 'drafts' / 'preview.pdf'
    preview_draft_pdf(root, preview)
    assert preview.is_file()
    issued = issue_draft(root)
    assert not preview.exists()
    assert Path(issued['issued_pdf']).is_file()
