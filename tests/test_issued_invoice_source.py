"""An issued invoice retains independently reusable input alongside immutable details."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import make_company
from firmander.cli.main import app
from firmander.core.company import company_doc
from firmander.core.customers import save_customer
from firmander.core.errors import FirmanderError
from firmander.core.invoice_models import InvoiceInput
from firmander.core.invoices import (
    invoice_input_from_record, issued_invoice_input, issue_draft, list_issued,
    new_draft, update_draft,
)
from firmander.core.numbering import next_number
from firmander.core.storage import read_yaml, write_yaml


def prepared_company(runner, sandbox):
    root = make_company(runner, sandbox)
    doc = read_yaml(root / 'company.yaml')
    from firmander.core.identifiers import validate_ico
    for check in range(10):
        number = f'1234567{check}'
        try:
            validate_ico(number, 'SK')
            doc['company']['identifiers']['company_id'] = number
            break
        except FirmanderError:
            pass
    else:
        raise AssertionError('Test fixture ICO is not valid')
    doc['company']['address'] = {'street': 'Example 11', 'city': 'Bratislava', 'postal_code': '81101', 'country': 'SK'}
    write_yaml(root / 'company.yaml', doc)
    save_customer(root, {
        'schema_version': 1, 'id': 'customer', 'name': 'Company s.r.o.',
        'address': {'street': 'Street 1', 'city': 'Bratislava', 'postal_code': '81101', 'country': 'SK'},
        'identifiers': {},
    })
    return root


def payload(quantity='3'):
    return {
        'schema_version': 1, 'customer_id': 'customer', 'issue_date': '2026-11-27',
        'supply_date': '2026-10-31', 'due_date': '2026-12-11', 'currency': 'EUR',
        'note': 'Consulting for October',
        'items': [
            {'description': 'Software development', 'unit': 'h', 'quantity': quantity,
             'unit_price': '40.0000', 'vat_rate': '0'},
            {'description': 'Design', 'unit': 'pcs', 'quantity': '2',
             'unit_price': '15.50', 'vat_rate': '0'},
        ],
    }


def test_issued_invoice_archives_final_edited_draft_and_does_not_count_input_as_invoice(runner, sandbox):
    root = prepared_company(runner, sandbox)
    new_draft(root, payload())
    changed = update_draft(root, payload(quantity='40'))
    result = issue_draft(root)
    final_path = Path(result['issued_yaml'])
    input_path = Path(result['input_yaml'])
    assert input_path.name == 'FV-2026-0001.input.yaml'
    assert final_path.with_name('manifest.yaml').is_file()
    assert input_path.parent == root / 'documents' / 'issued' / '2026'
    assert read_yaml(input_path) == invoice_input_from_record(changed)
    assert read_yaml(input_path)['items'][0]['quantity'] == '40'
    assert 'status' not in read_yaml(input_path)
    assert 'invoice_number' not in read_yaml(input_path)
    assert 'issuer_snapshot' not in read_yaml(input_path)
    assert 'amounts' not in read_yaml(input_path)
    assert InvoiceInput.model_validate(read_yaml(input_path))
    assert read_yaml(final_path)['status'] == 'issued'
    assert len(list_issued(root)) == 1
    assert next_number(root, company_doc(root), 2026)[0] == 'FV-2026-0002'


def test_archive_is_directly_reusable_as_new_invoice_template(runner, sandbox):
    root = prepared_company(runner, sandbox)
    new_draft(root, payload(quantity='4'))
    issued = issue_draft(root)
    template = read_yaml(Path(issued['input_yaml']))
    template['issue_date'] = '2026-12-01'
    template['supply_date'] = '2026-11-30'
    template['due_date'] = '2026-12-15'
    template['items'][0]['quantity'] = '8'
    created = new_draft(root, template)
    assert created['invoice_number'] == 'FV-2026-0002'
    assert created['items'][0]['quantity'] == '8'
    assert len(list_issued(root)) == 1


def test_issued_invoice_input_cli_writes_reusable_copy_and_never_overwrites(runner, sandbox, tmp_path):
    root = prepared_company(runner, sandbox)
    new_draft(root, payload())
    issued = issue_draft(root)
    number = issued['invoice_number']
    shown = runner.invoke(app, ['--company', 'sro', 'invoice', 'source', number])
    assert shown.exit_code == 0, shown.output
    assert 'customer_id: customer' in shown.output
    assert 'invoice_number:' not in shown.output
    result_path = tmp_path / 'reuse.yaml'
    exported = runner.invoke(app, ['--company', 'sro', 'invoice', 'source', number,
                                   '--output', str(result_path)])
    assert exported.exit_code == 0, exported.output
    assert read_yaml(result_path) == read_yaml(Path(issued['input_yaml']))
    exported_again = runner.invoke(app, ['--company', 'sro', 'invoice', 'source', number,
                                         '--output', str(result_path)])
    assert exported_again.exit_code != 0
    assert read_yaml(result_path) == read_yaml(Path(issued['input_yaml']))


def test_source_from_legacy_issued_invoice_is_reconstructed_without_archive(runner, sandbox, capsys):
    root = prepared_company(runner, sandbox)
    new_draft(root, payload())
    issued = issue_draft(root)
    from firmander.core.invoices import ensure_checksum
    from shutil import rmtree
    final_record = read_yaml(Path(issued['issued_yaml']))
    original_dir = Path(issued['issued_yaml']).parents[3]
    # Recreate a genuine pre-a24 legacy issued record; older files have no input.
    basename = 'FV-2026-0001_2026-11-27'
    old_path = root / 'documents' / 'issued' / basename / f'{basename}.yaml'
    write_yaml(old_path, final_record, create_only=True)
    ensure_checksum(old_path)
    year_dir = root / 'documents' / 'issued' / '2026'
    rmtree(year_dir)
    source, archived = issued_invoice_input(root, issued['invoice_number'])
    assert not archived
    assert source['items'][0]['description'] == 'Software development'
    assert len(list_issued(root)) == 1
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'source', issued['invoice_number']])
    assert result.exit_code == 0
    assert 'reconstructed from the issued record' in result.output
    assert 'Software development' in result.output


def test_source_detects_tampering_without_changing_issued_record(runner, sandbox):
    root = prepared_company(runner, sandbox)
    new_draft(root, payload())
    issued = issue_draft(root)
    original = Path(issued['input_yaml'])
    original.write_text(original.read_text(encoding='utf-8').replace('40.0000', '400.0000'), encoding='utf-8')
    with pytest.raises(FirmanderError) as exc:
        issued_invoice_input(root, issued['invoice_number'])
    assert exc.value.code == 'DOCUMENT_HASH_MISMATCH'
    with pytest.raises(FirmanderError) as tampered:
        list_issued(root)
    assert tampered.value.code == 'DOCUMENT_HASH_MISMATCH'


def test_crash_recovery_rebuilds_missing_input_when_draft_remains(runner, sandbox, monkeypatch):
    root = prepared_company(runner, sandbox)
    draft = new_draft(root, payload(quantity='9'))
    from firmander.core import invoices
    original = invoices._archive_invoice_input
    once = {'raised': False}
    def interrupt(path, document, **kwargs):
        if not once['raised']:
            once['raised'] = True
            raise OSError('Interrupted after canonical record write')
        return original(path, document, **kwargs)
    monkeypatch.setattr(invoices, '_archive_invoice_input', interrupt)
    with pytest.raises(OSError):
        issue_draft(root)
    assert list((root / 'drafts').glob('*.draft.yaml'))
    monkeypatch.setattr(invoices, '_archive_invoice_input', original)
    recovered = issue_draft(root)
    assert recovered['recovered']
    assert Path(recovered['input_yaml']).exists()
    assert Path(recovered['issued_pdf']).exists()
    assert issued_invoice_input(root, recovered['invoice_number'])[1]
    assert not list((root / 'drafts').glob('*.draft.yaml'))
    assert len(list_issued(root)) == 1
