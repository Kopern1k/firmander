"""Invoice numbering, money and draft lifecycle integration tests."""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path

import pytest
import yaml

from firmander.core.company import company_doc
from firmander.core.customers import save_customer
from firmander.core.errors import FirmanderError
from firmander.core.invoice_models import InvoiceInput, calculate
from firmander.core.invoices import (
    new_draft, cancel_draft, inspect_draft, issue_draft, list_issued, update_draft,
    current_draft,
)
from firmander.core.numbering import next_number, render_number, validate_number_format, safe_number
from firmander.core.storage import write_yaml, read_yaml
from firmander.cli.main import app
from conftest import make_company


def invoice_payload(*, day='2026-11-08', vat_rate='0', quantity='2', unit_price='12.3456'):
    return {
        'schema_version': 1,
        'customer_id': 'partner',
        'issue_date': day,
        'supply_date': day,
        'due_date': f'{day[:4]}-12-20' if day[:4] == '2026' else f'{day[:4]}-02-15',
        'items': [{'description': 'Consulting', 'quantity': quantity, 'unit': 'h',
                   'unit_price': unit_price, 'vat_rate': vat_rate}],
    }


def setup_company(runner, sandbox, *, vat_payer=False):
    root = make_company(runner, sandbox)
    doc = read_yaml(root / 'company.yaml')
    doc['company']['identifiers']['company_id'] = '12345678'
    # '12345678' is a syntactically valid test fixture only if checksum is valid;
    # choose a known valid generated checksum instead of skipping validators.
    from firmander.core.identifiers import validate_ico
    for digit in range(10):
        probe = '1234567' + str(digit)
        try:
            validate_ico(probe, 'SK')
        except FirmanderError:
            continue
        doc['company']['identifiers']['company_id'] = probe
        break
    else:
        raise AssertionError('No checksum for IČO prefix')
    doc['company']['address'] = {'street': 'Hlavná 1', 'city': 'Trnava',
                                 'postal_code': '91701', 'country': 'SK'}
    doc['company']['tax']['vat_payer'] = vat_payer
    if vat_payer:
        doc['company']['identifiers']['vat_id'] = 'SK1234567890'
    write_yaml(root / 'company.yaml', doc)
    save_customer(root, {'schema_version': 1, 'id': 'partner', 'name': 'Customer s.r.o.',
                         'address': {'street': 'Ulica 3', 'city': 'Trnava',
                                     'postal_code': '91701', 'country': 'SK'},
                         'identifiers': {}})
    return root


def set_series(root, *, year, fmt, first=1, reset=None):
    company = read_yaml(root / 'company.yaml')
    company['invoicing']['numbering'].setdefault('years', {})[str(year)] = {
        'format': fmt, 'first_number': first,
    }
    if reset is not None:
        company['invoicing']['numbering']['reset'] = reset
    write_yaml(root / 'company.yaml', company)


def assert_code(exc_info, code):
    assert exc_info.value.code == code


def test_legacy_number_then_new_year_format(runner, sandbox):
    root = setup_company(runner, sandbox)
    set_series(root, year=2026, fmt='2026/{NNNN}', first=43)
    set_series(root, year=2027, fmt='FV-{YYYY}-{NNNN}', first=1)
    created = new_draft(root, invoice_payload())
    assert created['invoice_number'] == '2026/0043'
    assert (root / 'drafts' / '2026_0043.draft.yaml').exists()
    issued = issue_draft(root)
    assert issued['invoice_number'] == '2026/0043'
    assert issued['notice'].startswith('LOCAL YAML ONLY')
    assert list_issued(root)[0]['invoice_number'] == '2026/0043'
    assert next_number(root, company_doc(root), 2026)[0] == '2026/0044'
    draft = new_draft(root, invoice_payload(day='2027-01-12'))
    assert draft['invoice_number'] == 'FV-2027-0001'
    issued = issue_draft(root)
    assert 'FV-2027-0001' in issued['issued_yaml']
    assert next_number(root, company_doc(root), 2027)[0] == 'FV-2027-0002'


def test_cancel_releases_number(runner, sandbox):
    root = setup_company(runner, sandbox)
    assert new_draft(root, invoice_payload())['invoice_number'] == 'FV-2026-0001'
    with pytest.raises(FirmanderError) as exc:
        new_draft(root, invoice_payload())
    assert_code(exc, 'DRAFT_EXISTS')
    assert cancel_draft(root) == 'FV-2026-0001'
    assert new_draft(root, invoice_payload())['invoice_number'] == 'FV-2026-0001'


def test_change_format_after_issuing_locked(runner, sandbox):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    issue_draft(root)
    set_series(root, year=2026, fmt='Z-{YYYY}-{NNN}')
    with pytest.raises(FirmanderError) as exc:
        next_number(root, company_doc(root), 2026)
    assert_code(exc, 'NUMBER_FORMAT_LOCKED')


def test_change_format_with_active_draft_locked(runner, sandbox):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    set_series(root, year=2026, fmt='NEW-{YYYY}-{NNN}')
    with pytest.raises(FirmanderError) as exc:
        issue_draft(root)
    assert_code(exc, 'NUMBER_STATE_CHANGED')


def test_decimal_and_vat_group_rounding():
    doc = invoice_payload(quantity='3', unit_price='0.3350', vat_rate='23')
    doc['items'].append({'description': 'other', 'quantity': '1', 'unit': 'h',
                         'unit_price': '0.3350', 'vat_rate': '23'})
    amount = calculate(InvoiceInput.model_validate(doc))
    assert [i['net'] for i in amount['items']] == ['1.01', '0.34']
    assert amount['net_total'] == '1.35'
    assert amount['vat_total'] == '0.31'
    assert amount['total'] == '1.66'


@pytest.mark.parametrize('bad', ['NaN', 'Infinity', '2e3', '-5', '1.12345', 0.23, True])
def test_float_or_untrusted_decimal_rejected(bad):
    payload = invoice_payload()
    payload['items'][0]['unit_price'] = bad
    with pytest.raises(ValueError):
        InvoiceInput.model_validate(payload)


def test_vat_payer_mismatch(runner, sandbox):
    root = setup_company(runner, sandbox)
    with pytest.raises(FirmanderError) as exc:
        new_draft(root, invoice_payload(vat_rate='23'))
    assert_code(exc, 'VAT_STATUS_CONFLICT')


def test_issuer_snapshot_is_immutable(runner, sandbox):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    result = issue_draft(root)
    issued_doc = read_yaml(Path(result['issued_yaml']))
    assert issued_doc['issuer_snapshot']['name'] == 'Example s.r.o.'
    assert issued_doc['delivery'] == 'not_sent'
    assert issued_doc['artifact_status'] == 'local_yaml_only'
    company = read_yaml(root / 'company.yaml')
    company['company']['name'] = 'New name s.r.o.'
    write_yaml(root / 'company.yaml', company)
    assert read_yaml(Path(result['issued_yaml']))['issuer_snapshot']['name'] == 'Example s.r.o.'


def test_existing_external_numbers_must_be_declared(runner, sandbox):
    root = setup_company(runner, sandbox)
    set_series(root, year=2026, fmt='old/{NNN}', first=84)
    assert next_number(root, company_doc(root), 2026)[0] == 'old/084'


def test_never_reset_continues_across_years(runner, sandbox):
    root = setup_company(runner, sandbox)
    set_series(root, year=2026, fmt='OLD-{YYYY}-{NN}', first=29, reset='never')
    new_draft(root, invoice_payload())
    issue_draft(root)
    set_series(root, year=2027, fmt='FV-{YYYY}-{NNNN}', first=1)
    assert next_number(root, company_doc(root), 2027)[0] == 'FV-2027-0030'


def test_crash_recovery_cleanup_of_stale_draft(runner, sandbox):
    root = setup_company(runner, sandbox)
    draft = new_draft(root, invoice_payload())
    issued = issue_draft(root)
    # Simulate crash after issued YAML persisted, before state and draft cleanup.
    state_path = root / 'numbering' / 'issued.yaml'
    state_path.unlink()
    write_yaml(root / 'drafts' / 'FV-2026-0001.draft.yaml', draft)
    result = issue_draft(root)
    assert result['recovered'] is True
    assert len(list_issued(root)) == 1
    assert not list((root / 'drafts').glob('*.draft.yaml'))
    assert state_path.exists()
    assert next_number(root, company_doc(root), 2026)[0] == 'FV-2026-0002'


def test_invalid_number_format_rejected():
    for fmt in ('FV-{YYYY}', '../../{NN}', 'FV-{NN}-{NN}', 'FV-{YYYY}-{S}', 'X' * 81):
        with pytest.raises(ValueError):
            validate_number_format(fmt)
    assert render_number('FV-{YYYY}-{NNNN}', 2027, 2) == 'FV-2027-0002'
    assert safe_number('2026/0002') == '2026_0002'


def test_update_draft_number_protected(runner, sandbox):
    root = setup_company(runner, sandbox)
    doc = new_draft(root, invoice_payload())
    updated = invoice_payload()
    updated['items'][0]['quantity'] = '3'
    assert update_draft(root, updated)['invoice_number'] == doc['invoice_number']
    assert inspect_draft(root)['amounts']['net_total'] == '37.04'
    updated['invoice_number'] = 'evil'
    with pytest.raises(FirmanderError) as exc:
        update_draft(root, updated)
    assert_code(exc, 'INVOICE_FIELD_LOCKED')


def test_invoicing_cli_json(runner, sandbox, tmp_path):
    setup_company(runner, sandbox)
    path = tmp_path / 'draft.json'
    path.write_text(json.dumps(invoice_payload()), encoding='utf8')
    number = runner.invoke(app, ['--company', 'sro', 'invoice', 'numbering', '--year', '2026', '--format', 'json'])
    assert number.exit_code == 0
    assert json.loads(number.output)['next_invoice_number'] == 'FV-2026-0001'
    created = runner.invoke(app, ['--company', 'sro', 'invoice', 'new', '--from', str(path)])
    assert created.exit_code == 0, created.output
    checked = runner.invoke(app, ['--company', 'sro', 'invoice', 'check', '--format', 'json'])
    assert checked.exit_code == 0, checked.output
    assert json.loads(checked.output)['amounts']['net_total'] == '24.69'
    issued = runner.invoke(app, ['--company', 'sro', 'invoice', 'issue', '--yes'])
    assert issued.exit_code == 0, issued.output
    assert 'no PDF, UBL XML or Peppol' in issued.output
    listed = runner.invoke(app, ['--company', 'sro', 'invoice', 'list', '--format', 'json'])
    assert len(json.loads(listed.output)) == 1


def test_duplicate_in_manual_invoice_directory_rejected(runner, sandbox):
    root = setup_company(runner, sandbox)
    draft = new_draft(root, invoice_payload())
    folder = root / 'documents' / 'issued' / 'legacy'
    folder.mkdir(parents=True)
    write_yaml(folder / 'legacy.yaml', {**draft, 'status':'issued',
                                       'amounts': {'total': '0.00'},
                                       'issuer_snapshot': {}, 'customer_snapshot': {},
                                       'artifact_status': 'local_yaml_only'})
    with pytest.raises(FirmanderError) as exc:
        issue_draft(root)
    assert_code(exc, 'NUMBER_COLLISION')


def test_missing_customer_rejected(runner, sandbox):
    root = setup_company(runner, sandbox)
    doc = invoice_payload()
    doc['customer_id'] = 'unknown'
    with pytest.raises(FirmanderError) as exc:
        new_draft(root, doc)
    assert_code(exc, 'FILE_NOT_FOUND')


def test_date_checks():
    doc = invoice_payload(day='2027-01-10')
    doc['due_date'] = '2027-01-01'
    with pytest.raises(ValueError):
        InvoiceInput.model_validate(doc)


def test_issue_writes_checksum_and_detects_modification(runner, sandbox):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    result = issue_draft(root)
    path = Path(result['issued_yaml'])
    checksum = path.with_suffix('.sha256')
    assert checksum.is_file()
    digest, filename = checksum.read_text().split()
    import hashlib
    assert digest == hashlib.sha256(path.read_bytes()).hexdigest()
    assert filename == path.name
    path.write_text(path.read_text().replace('Customer s.r.o.', 'Modified Customer'))
    from firmander.core.invoices import ensure_checksum
    with pytest.raises(FirmanderError) as exc:
        ensure_checksum(path)
    assert_code(exc, 'DOCUMENT_HASH_MISMATCH')


def test_interactive_invoice_invalid_date_retry(runner, sandbox):
    setup_company(runner, sandbox)
    input_data = ('partner\n'
                  'invalid-date\n2026-11-08\n'
                  '\n\n'  # supply date and due date default
                  'Consulting\n\n\n24.50\n\n'
                  'n\n')
    res = runner.invoke(app, ['--company','sro','invoice','new'], input=input_data)
    assert res.exit_code == 0, res.output
    assert 'ERROR [INVOICE_INVALID]' in res.output
    assert 'FV-2026-0001' in res.output


def test_issued_state_corruption_is_domain_error(runner, sandbox):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    issue_draft(root)
    state_path = root / 'numbering' / 'issued.yaml'
    state = read_yaml(state_path)
    state['years']['2026']['last_issued'] = 'not an integer'
    write_yaml(state_path, state)
    with pytest.raises(FirmanderError) as exc:
        next_number(root, company_doc(root), 2026)
    assert_code(exc, 'NUMBER_STATE_INVALID')


def test_cancel_stale_already_issued_draft_is_blocked(runner, sandbox):
    root = setup_company(runner, sandbox)
    draft = new_draft(root, invoice_payload())
    issue_draft(root)
    write_yaml(root / 'drafts' / 'FV-2026-0001.draft.yaml', draft)
    with pytest.raises(FirmanderError) as exc:
        cancel_draft(root)
    assert_code(exc, 'DRAFT_ALREADY_ISSUED')


def test_parallel_draft_creation_only_one_succeeds(runner, sandbox):
    from concurrent.futures import ThreadPoolExecutor
    root = setup_company(runner, sandbox)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(new_draft, root, invoice_payload()) for _ in range(2)]
    results = []
    for future in futures:
        try:
            results.append(('ok', future.result()['invoice_number']))
        except FirmanderError as exc:
            results.append(('error', exc.code))
    assert sorted(results) == [('error', 'DRAFT_EXISTS'), ('ok', 'FV-2026-0001')]


def test_first_number_cannot_be_changed_after_first_issue(runner, sandbox):
    root = setup_company(runner, sandbox)
    set_series(root, year=2026, fmt='OLD-{YYYY}-{NNNN}', first=43)
    new_draft(root, invoice_payload())
    issue_draft(root)
    set_series(root, year=2026, fmt='OLD-{YYYY}-{NNNN}', first=1000)
    with pytest.raises(FirmanderError) as exc:
        next_number(root, company_doc(root), 2026)
    assert_code(exc, 'NUMBER_SERIES_LOCKED')
