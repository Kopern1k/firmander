"""Regressions for user-friendly invoice onboarding, line editing and service catalog."""

from __future__ import annotations

from datetime import date
import json

import pytest

from firmander.cli.main import app, last_day_previous_month
from firmander.core.invoices import current_draft, inspect_draft
from firmander.core.services_catalog import add_service, list_services
from firmander.core.storage import read_yaml
from firmander.core.errors import FirmanderError
from test_invoices import setup_company
from conftest import make_company


@pytest.mark.parametrize('issued, expected', [
    (date(2026, 11, 8), date(2026, 10, 31)),
    (date(2027, 1, 1), date(2026, 12, 31)),
    (date(2024, 3, 9), date(2024, 2, 29)),
    (date(2025, 3, 9), date(2025, 2, 28)),
    (date(2026, 12, 31), date(2026, 11, 30)),
])
def test_last_day_previous_month(issued, expected):
    assert last_day_previous_month(issued) == expected


def test_invoice_new_offers_to_create_first_customer_before_items(runner, sandbox):
    root = make_company(runner, sandbox)
    # Country is first customer detail, after the requested customer ID and confirmation.
    inputs = '\n'.join([
        'company', '',        # customer ID, yes create
        'SK', 'Company s.r.o.', '', '', '',  # country, name, IČO, DIČ, IČ DPH
        'Ulica 1', 'Bratislava', '81108', '', '',  # address and optional contacts
        '2026-11-08', '', '2026-11-30',
        'Počítačové služby', '?', 'h', '1', '1000', '0',
        'f',
    ]) + '\n'
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'], input=inputs)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert result.output.index('Customer does not exist') < result.output.index('Issue date')
    assert 'No customers registered' in result.output
    assert 'Available units' in result.output
    assert '2026-10-31' in result.output
    assert 'Subtotal without VAT: 1000.00 EUR' in result.output
    assert 'FV-2026-0001' in result.output
    assert (root / 'customers' / 'company.yaml').exists()
    assert read_yaml(root / 'customers' / 'company.yaml')['name'] == 'Company s.r.o.'
    draft = current_draft(root)
    assert draft['customer_id'] == 'company'
    assert draft['supply_date'] == '2026-10-31'
    assert draft['due_date'] == '2026-11-30'
    assert draft['items'][0]['unit'] == 'h'


def test_existing_customer_uses_previous_month_from_chosen_issue_date(runner, sandbox):
    root = setup_company(runner, sandbox)
    data = '\n'.join([
        'partner', '2027-01-03', '', '',
        'Konzultácia', 'h', '4', '70', '0', 'f',
    ]) + '\n'
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'], input=data)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    doc = current_draft(root)
    assert doc['supply_date'] == '2026-12-31'
    assert doc['issue_date'] == '2027-01-03'
    assert doc['due_date'] == '2027-01-17'
    assert doc['items'][0]['unit'] == 'h'
    assert inspect_draft(root)['amounts']['total'] == '280.00'


def test_service_catalog_lists_and_prefills_but_allows_override(runner, sandbox, tmp_path):
    root = setup_company(runner, sandbox, vat_payer=True)
    file = tmp_path / 'service.yaml'
    file.write_text('''schema_version: 1
id: firmware
\ndescription: Vývoj firmvéru
unit: h
unit_price: "75.00"
vat_rate: "23"
''', encoding='utf-8')
    added = runner.invoke(app, ['--company', 'sro', 'service', 'add', '--from', str(file)])
    assert added.exit_code == 0, added.output
    listing = runner.invoke(app, ['--company', 'sro', 'service', 'list', '--format', 'json'])
    assert json.loads(listing.output)[0]['id'] == 'firmware'
    data = '\n'.join([
        'partner', '2026-11-08', '', '',
        '?', '1',       # show catalog, choose service by its list index
        '',            # unit h
        '10',          # quantity
        '80',          # override default price 75
        '',            # use 23% template rate
        'f',
    ]) + '\n'
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'], input=data)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    draft = current_draft(root)
    assert draft['items'][0] == {
        'description': 'Vývoj firmvéru', 'quantity': '10', 'unit': 'h',
        'unit_price': '80', 'vat_rate': '23',
    }
    assert inspect_draft(root)['amounts']['total'] == '984.00'
    assert 'Predefined services:' in result.output
    assert 'VAT total: 184.00 EUR' in result.output


def test_line_review_edit_delete_add_before_save(runner, sandbox):
    root = setup_company(runner, sandbox)
    inputs = '\n'.join([
        'partner', '2026-11-08', '', '',
        'Prvé práce', 'h', '2', '50', '0',
        'a',  # next item
        'Druhé práce', 'pcs', '1', '40', '0',
        'e', '1',  # edit first item
        '', '', '3', '', '',  # keep description, unit, price, VAT; new quantity
        'd', '2',  # delete second item
        'f',
    ]) + '\n'
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'], input=inputs)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    doc = current_draft(root)
    assert len(doc['items']) == 1
    assert doc['items'][0]['description'] == 'Prvé práce'
    assert doc['items'][0]['quantity'] == '3'
    assert inspect_draft(root)['amounts']['total'] == '150.00'


def test_invalid_due_date_retry_before_items(runner, sandbox):
    root = setup_company(runner, sandbox)
    inputs = '\n'.join([
        'partner', '2026-11-08', '',
        '2026-11-01', '2026-11-22',
        'Konzultácie', 'h', '1', '40', '0', 'f',
    ]) + '\n'
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'], input=inputs)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'Due date must not precede issue date' in result.output
    assert current_draft(root)['due_date'] == '2026-11-22'


def test_bad_service_schema_and_duplicate_never_overwrite(runner, sandbox):
    root = setup_company(runner, sandbox)
    doc = {'schema_version': 1, 'id': 'programming', 'description': 'Vývoj',
           'unit': 'h', 'unit_price': '50.00', 'vat_rate': '23'}
    add_service(root, doc)
    with pytest.raises(FirmanderError) as exc:
        add_service(root, doc)
    assert exc.value.code == 'ALREADY_EXISTS'
    doc['vat_rate'] = 'NaN'
    with pytest.raises(FirmanderError) as exc:
        add_service(root, doc)
    assert exc.value.code == 'SERVICE_INVALID'
    assert list_services(root)[0]['vat_rate'] == '23'


def test_cannot_skip_missing_customer_and_save_draft(runner, sandbox):
    root = setup_company(runner, sandbox)
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'],
                           input='unknown\nn\n\x03')
    assert result.exit_code != 0
    assert 'Customer does not exist' in result.output
    assert not list((root / 'drafts').glob('*.draft.yaml'))


def test_service_interactive_creation_with_slovak_translation(runner, sandbox):
    root = setup_company(runner, sandbox)
    source = '\n'.join([
        'graficky-navrh', 'Grafický návrh', '?', 'h', '42.50', '23',
    ]) + '\n'
    added = runner.invoke(app, ['--lang', 'sk', '--company', 'sro', 'service', 'add'], input=source)
    assert added.exit_code == 0, f'{added.output}\n{added.exception}'
    assert 'ID služby:' in added.output
    assert 'Popis služby:' in added.output
    assert 'Jednotka (? = zoznam)' in added.output
    assert 'Dostupné jednotky' in added.output
    catalog = list_services(root)
    assert catalog[0]['id'] == 'graficky-navrh'
    assert catalog[0]['unit_price'] == '42.50'
    assert catalog[0]['vat_rate'] == '23'


def test_catalog_vat_ignored_for_nonvat_payer_and_entered_rate_checked(runner, sandbox):
    root = setup_company(runner, sandbox, vat_payer=False)
    add_service(root, {'schema_version': 1, 'id': 'design', 'description': 'Dizajn',
                       'unit': 'h', 'unit_price': '100.00', 'vat_rate': '23'})
    source = '\n'.join([
        'partner', '2026-11-08', '', '',
        'design', '', '2', '',
        '23', '0',  # invalid positive VAT for non-payer, then valid zero
        'f',
    ]) + '\n'
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'], input=source)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'This company is not a VAT payer' in result.output
    assert 'Non-VAT payer cannot invoice VAT' in result.output
    assert current_draft(root)['items'][0]['vat_rate'] == '0'


def test_slovak_invoice_ui_translation(runner, sandbox):
    root = setup_company(runner, sandbox)
    source = '\n'.join([
        'partner', '2026-11-08', '', '',
        'Programovanie', 'h', '2', '50', '', 'f',
    ]) + '\n'
    result = runner.invoke(app, ['--lang', 'sk', '--company', 'sro', 'invoice', 'new'], input=source)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    for label in ('Zákazník (? = zoznam; číslo, názov alebo ID)', 'Dátum dodania',
                  'Popis / ID služby', 'Jednotka (? = zoznam)',
                  'Položky faktúry:', 'Spolu bez DPH: 100.00 EUR'):
        assert label in result.output, label


def test_json_service_import_with_invalid_float_fails(runner, sandbox, tmp_path):
    root = setup_company(runner, sandbox)
    input_path = tmp_path / 'service.json'
    data = {'schema_version': 1, 'id': 'microsoft', 'description': 'IT support',
            'unit': 'h', 'unit_price': 10.25, 'vat_rate': '0'}
    input_path.write_text(json.dumps(data), encoding='utf-8')
    bad = runner.invoke(app, ['--company', 'sro', 'service', 'add', '--from', str(input_path)])
    assert bad.exit_code != 0
    assert not list((root / 'services').glob('*.yaml'))
    data['unit_price'] = '10.25'
    input_path.write_text(json.dumps(data), encoding='utf-8')
    good = runner.invoke(app, ['--company', 'sro', 'service', 'add', '--from', str(input_path)])
    assert good.exit_code == 0
    assert len(list_services(root)) == 1


def test_two_manual_items_match_reported_example(runner, sandbox):
    root = setup_company(runner, sandbox, vat_payer=True)
    # 1 × 1000 EUR + 40 × 40 EUR; both taxed 23%, as in the user's report.
    values = '\n'.join([
        'partner', '2026-11-08', '2026-10-31', '2026-11-30',
        'pocitacove sluzby', 'hr', '1', '1000', '23',
        'a',
        'design', 'hr', '40', '40', '23',
        'f',
    ]) + '\n'
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'], input=values)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'Subtotal without VAT: 2600.00 EUR' in result.output
    assert 'VAT total: 598.00 EUR' in result.output
    assert 'Total with VAT: 3198.00 EUR' in result.output
    document = current_draft(root)
    assert document['items'][1]['quantity'] == '40'
    assert document['items'][1]['unit'] == 'hr'
    assert document['supply_date'] == '2026-10-31'
