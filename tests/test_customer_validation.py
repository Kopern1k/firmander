"""Customer national IDs, immediately validated fields and import safety."""

from __future__ import annotations

import json

import pytest

from firmander.cli.main import app
from firmander.core.errors import FirmanderError
from firmander.core.storage import read_yaml
from firmander.core.validation import check_customer
from conftest import make_company


def customer_doc(*, country='SK', ico='12345679', dic='2020123456', vat='SK2020123456'):
    return {
        'schema_version': 1,
        'id': 'odberatel',
        'name': 'Odberateľ s.r.o.',
        'address': {'country': country, 'street': 'Hlavná 1',
                    'city': 'Trnava', 'postal_code': '91701' if country == 'SK' else '10115'},
        'identifiers': {'company_id': ico, 'tax_id': dic, 'vat_id': vat},
    }


@pytest.mark.parametrize('attribute,bad_value,code', [
    ('company_id', '12345678', 'ICO_INVALID'),
    ('tax_id', 'ABC123', 'DIC_INVALID'),
    ('vat_id', 'SK0012', 'VAT_ID_INVALID'),
])
def test_customer_model_rejects_invalid_SK_ids(attribute, bad_value, code):
    doc = customer_doc()
    doc['identifiers'][attribute] = bad_value
    with pytest.raises(FirmanderError) as exc:
        check_customer(doc)
    assert exc.value.code == code


def test_customer_model_checks_country_from_customer_address_not_owner():
    doc = customer_doc(country='DE', ico='DE-Not-SK-Format', dic='DE-tax', vat='DE123456789')
    assert check_customer(doc) == []  # national DE syntax validator not yet implemented
    doc['address']['country'] = 'SK'
    with pytest.raises(FirmanderError) as exc:
        check_customer(doc)
    assert exc.value.code == 'ICO_INVALID'


def test_interactive_country_first_and_reprompts_with_Slovak_ui(runner, sandbox):
    root = make_company(runner, sandbox)
    result = runner.invoke(app, ['--lang', 'sk', '--company', 'sro', 'customer', 'add'], input='\n'.join([
        'SK', 'Odberateľ s.r.o.',
        '12345678', '12345679',
        'bad-DIC', '2020123456',
        'SK12', 'SK2020123456',
        'Hlavná 1', 'Trnava',
        'bad-psč', '91701', '', '',
    ]) + '\n')
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert result.output.index('Krajina (ISO kód)') < result.output.index('Názov zákazníka')
    for text in ('ICO_INVALID', 'DIC_INVALID', 'VAT_ID_INVALID', 'POSTAL_CODE_INVALID',
                 'IČO', 'DIČ', 'IČ DPH', 'Skúste to znova.'):
        assert text in result.output, text
    doc = read_yaml(root / 'customers' / 'odberatel-s-r-o.yaml')
    assert doc['identifiers'] == {
        'company_id': '12345679', 'tax_id': '2020123456', 'vat_id': 'SK2020123456'
    }


def test_interactive_customer_in_other_country_does_not_use_SK_ico(runner, sandbox):
    root = make_company(runner, sandbox)
    result = runner.invoke(app, ['--lang', 'sk', '--company', 'sro', 'customer', 'add'], input='\n'.join([
        '?', 'DE', 'German GmbH', 'DE999', '', 'DE123456789',
        'Hauptstraße 1', 'Berlin', '10115', '', '',
    ]) + '\n')
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    doc = read_yaml(root / 'customers' / 'german-gmbh.yaml')
    assert doc['address']['country'] == 'DE'
    assert doc['identifiers']['company_id'] == 'DE999'
    assert 'Nemecko' in result.output


def test_customer_from_json_invalid_data_is_not_saved(runner, sandbox):
    root = make_company(runner, sandbox)
    doc = customer_doc(ico='bad')
    config = sandbox / 'customer.json'
    config.write_text(json.dumps(doc), encoding='utf-8')
    result = runner.invoke(app, ['--company', 'sro', 'customer', 'add', '--from', str(config)])
    assert result.exit_code != 0
    assert 'ICO_INVALID' in str(result.exception)
    assert not list((root / 'customers').glob('*.yaml'))


def test_noninteractive_bad_SK_customer_data_is_rejected(runner, sandbox):
    root = make_company(runner, sandbox)
    result = runner.invoke(app, ['--company', 'sro', 'customer', 'add',
                                 '--name', 'Bad Customer', '--ico', '12345678',
                                 '--non-interactive'])
    assert result.exit_code != 0
    assert not list((root / 'customers').glob('*.yaml'))


def test_interactive_country_flag_does_not_silently_skip_country_prompt(runner, sandbox):
    make_company(runner, sandbox)
    result = runner.invoke(app, ['--company', 'sro', 'customer', 'add',
                                 '--name', 'Demo', '--country', 'SK'])
    assert result.exit_code != 0
    assert getattr(result.exception, 'code', None) == 'INPUT_CONFLICT'
