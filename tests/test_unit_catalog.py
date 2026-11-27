"""End-to-end interaction: unit discovery, persistence and arithmetic previews."""

from firmander.cli.main import app
from firmander.core.invoices import current_draft, inspect_draft
from firmander.core.storage import read_yaml
from firmander.core.units import add_unit, list_units
from firmander.core.errors import FirmanderError
from test_invoices import setup_company
import pytest


def test_invoice_new_custom_unit_and_formula_with_preview(runner, sandbox):
    root = setup_company(runner, sandbox, vat_payer=True)
    user_input = '\n'.join([
        'partner', '2026-11-08', '', '',
        'Vývoj', '?', '160', 'bal', 'y',
        '2', '=3000*1.006', '', '23', 'f',
    ]) + '\n'
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'], input=user_input)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'Unit number not found.' in result.output
    assert 'Unit is not in the list: bal' in result.output
    assert 'Unit saved to company list: bal' in result.output
    assert 'Calculated unit price: 3018.00 EUR (=3000*1.006)' in result.output
    invoice = current_draft(root)
    assert invoice['items'][0]['unit'] == 'bal'
    assert invoice['items'][0]['unit_price'] == '3018'
    assert inspect_draft(root)['amounts']['total'] == '7424.28'
    assert read_yaml(root / 'units.yaml')['units']['bal'] == 'bal'
    listed = runner.invoke(app, ['--company', 'sro', 'unit', 'list'])
    assert listed.exit_code == 0
    assert 'bal' in listed.output


def test_unknown_unit_declined_still_usable_for_single_invoice(runner, sandbox):
    root = setup_company(runner, sandbox)
    source = '\n'.join([
        'partner', '2026-11-08', '', '',
        'Zákazka', 'projekt', 'n',
        '1', '100', '0', 'f',
    ]) + '\n'
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'], input=source)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'Unit used only for this item.' in result.output
    assert current_draft(root)['items'][0]['unit'] == 'projekt'
    assert not (root / 'units.yaml').exists()


def test_percent_and_round_function_preview_and_rejection_retry(runner, sandbox):
    root = setup_company(runner, sandbox, vat_payer=True)
    user_input = '\n'.join([
        'partner', '2026-11-08', '', '',
        'Poradenstvo', 'h', '1',
        '=3000*0.5%', 'n', '=3000*(1+0.5%)', '',
        '23', 'f',
    ]) + '\n'
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'], input=user_input)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'Calculated unit price: 15.00 EUR (=3000*0.5%)' in result.output
    assert 'Calculated unit price: 3015.00 EUR (=3000*(1+0.5%))' in result.output
    assert current_draft(root)['items'][0]['unit_price'] == '3015'


def test_price_formula_invalid_reprompts_before_saving(runner, sandbox):
    root = setup_company(runner, sandbox)
    user_input = '\n'.join([
        'partner', '2026-11-08', '', '',
        'Programovanie', 'h', '1', '=1/0', '=round(100/3,2)', '', '0', 'f',
    ]) + '\n'
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'], input=user_input)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'ERROR [PRICE_INVALID]: Division by zero' in result.output
    assert 'Calculated unit price: 33.33 EUR' in result.output
    assert current_draft(root)['items'][0]['unit_price'] == '33.33'


def test_known_units_numbered_selection_and_custom_unit_catalog(runner, sandbox):
    root = setup_company(runner, sandbox)
    assert 'hr' in dict(list_units(root))
    add_unit(root, 'balenie', 'Balenie')
    assert ('balenie', 'Balenie') in list_units(root)
    with pytest.raises(FirmanderError) as exc:
        add_unit(root, 'balenie')
    assert exc.value.code == 'UNIT_EXISTS'
    user_input = '\n'.join([
        'partner', '2026-11-08', '', '',
        'Konzultácia', '?', '2', '1', '45', '0', 'f',
    ]) + '\n'
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'], input=user_input)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert current_draft(root)['items'][0]['unit'] == 'hr'


def test_slovak_custom_unit_and_calculator(runner, sandbox):
    root = setup_company(runner, sandbox)
    user_input = '\n'.join([
        'partner', '2026-11-08', '', '',
        'Podpora', 'mes', 'y', '1', '=round(100/3,2)', '', '0', 'f',
    ]) + '\n'
    result = runner.invoke(app, ['--lang', 'sk', '--company', 'sro', 'invoice', 'new'], input=user_input)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'Jednotka nie je v zozname:' in result.output
    assert 'Pridať túto jednotku do zoznamu firmy?' in result.output
    assert 'Vypočítaná jednotková cena: 33.33 EUR' in result.output
