"""End-to-end customer selection by business name, not by technical ID."""
from __future__ import annotations

from firmander.cli.main import app
from firmander.core.customers import save_customer
from firmander.core.invoices import current_draft
from test_invoices import setup_company
from firmander.core.storage import read_yaml
from conftest import make_company


def complete_invoice_with(selection: str) -> str:
    return '\n'.join([
        selection, '2026-11-08', '', '',
        'Konzultácia', 'h', '2', '50', '0', 'f',
    ]) + '\n'


def create_named_customer(root, id: str, name: str):
    save_customer(root, {
        'schema_version': 1, 'id': id, 'name': name,
        'address': {'country': 'SK'}, 'identifiers': {},
    })


def test_customer_question_shows_name_only_and_selection_by_number(runner, sandbox):
    root = setup_company(runner, sandbox)
    create_named_customer(root, 'company', 'Company s.r.o.')
    # Sorted by stable internal ID: company, partner.
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'],
                           input=complete_invoice_with('?\n1'))
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert '1. Company s.r.o.' in result.output
    assert 'company  Company s.r.o.' not in result.output
    assert 'Selected customer: Company s.r.o.' in result.output
    assert current_draft(root)['customer_id'] == 'company'


def test_customer_selected_by_legal_name_case_insensitive(runner, sandbox):
    root = setup_company(runner, sandbox)
    create_named_customer(root, 'client_15', 'Company s.r.o.')
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'],
                           input=complete_invoice_with('company S.R.O.'))
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert current_draft(root)['customer_id'] == 'client_15'
    assert 'Customer ID normalized' not in result.output


def test_duplicate_company_names_require_disambiguation(runner, sandbox):
    root = setup_company(runner, sandbox)
    create_named_customer(root, 'company_a', 'Company s.r.o.')
    create_named_customer(root, 'company_b', 'Company s.r.o.')
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'],
                           input=complete_invoice_with('Company s.r.o.\n2'))
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'Ambiguous customer name' in result.output
    assert 'Company s.r.o. (ID: company_a)' in result.output
    assert 'Company s.r.o. (ID: company_b)' in result.output
    assert current_draft(root)['customer_id'] == 'company_b'


def test_customer_out_of_range_retries_without_losing_invoice_data(runner, sandbox):
    root = setup_company(runner, sandbox)
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'],
                           input=complete_invoice_with('99\n1'))
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'Customer selection out of range.' in result.output
    assert current_draft(root)['customer_id'] == 'partner'


def test_entering_new_legal_name_creates_clean_customer_id(runner, sandbox):
    root = make_company(runner, sandbox)
    inputs = '\n'.join([
        'Company s.r.o.', '',  # confirm creation: default yes
        'SK',  # country (name auto-filled from input)
        '', '', '',  # ICO, DIC, VAT ID
        '', '', '',  # street, city, postal code
        '', '',  # phone, email
        '2026-11-08', '', '',
        'Poradenstvo', 'h', '1', '25', '0', 'f',
    ]) + '\n'
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'], input=inputs)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert read_yaml(root / 'customers' / 'company-s-r-o.yaml')['name'] == 'Company s.r.o.'
    assert current_draft(root)['customer_id'] == 'company-s-r-o'
    assert 'Customer created. Company s.r.o. (ID: company-s-r-o)' in result.output


def test_slovak_customer_selection_translation(runner, sandbox):
    root = setup_company(runner, sandbox)
    result = runner.invoke(app, ['--lang', 'sk', '--company', 'sro', 'invoice', 'new'],
                           input=complete_invoice_with('?\n1'))
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'Zákazník (? = zoznam; číslo, názov alebo ID)' in result.output
    assert 'Vybraný zákazník: Customer s.r.o.' in result.output


def test_name_slug_collision_does_not_select_other_company(runner, sandbox):
    root = setup_company(runner, sandbox)
    create_named_customer(root, 'company-s-r-o', 'Different Company GmbH')
    # Enter legal name whose generated slug clashes with another customer.
    # Application must not silently use the other customer as invoice buyer.
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'],
                           input=complete_invoice_with('Company s.r.o.\npartner'))
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'CUSTOMER_NAME_COLLISION' in result.output
    assert current_draft(root)['customer_id'] == 'partner'


def test_customer_name_equals_other_customer_id_is_ambiguous(runner, sandbox):
    root = setup_company(runner, sandbox)
    create_named_customer(root, 'company', 'Partner')
    # 'Partner' is the legal name of company, and also ID of a different firm.
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'],
                           input=complete_invoice_with('Partner\n1'))
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'Customer name or ID is ambiguous' in result.output
    assert current_draft(root)['customer_id'] == 'company'
