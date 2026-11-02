"""Offline country-aware validation is consistent in CLI and serialized inputs."""

from __future__ import annotations

import pytest

from firmander.cli.main import app
from firmander.core.errors import FirmanderError
from firmander.core.identifiers import (
    validate_bic, validate_dic, validate_iban, validate_ico,
    validate_postal_code, validate_vat_id,
)
from firmander.core.validation import check_company
from firmander.core.storage import read_yaml


@pytest.mark.parametrize('value,code', [
    ('123212313', 'ICO_INVALID'),       # too long
    ('12345678', 'ICO_INVALID'),        # checksum fails
    ('A1234567', 'ICO_INVALID'),
])
def test_ico_rejects_typos(value, code):
    with pytest.raises(FirmanderError) as exc:
        validate_ico(value, 'SK')
    assert exc.value.code == code


def test_ico_checksum_and_country_scope():
    assert validate_ico('12345679', 'SK') == '12345679'
    assert validate_ico('00123455', 'SK') == '00123455'
    assert validate_ico('12345678', 'DE') == '12345678'  # not a German validator


def test_dic_and_vat_format_only():
    assert validate_dic('2020123456', 'SK') == '2020123456'
    assert validate_vat_id('sk2020123456', 'SK') == 'SK2020123456'
    for check, value, code in [
        (validate_dic, 'dadad', 'DIC_INVALID'),
        (validate_vat_id, '0021331', 'VAT_ID_INVALID'),
        (validate_vat_id, 'SK123456789', 'VAT_ID_INVALID'),
    ]:
        with pytest.raises(FirmanderError) as exc:
            check(value, 'SK')
        assert exc.value.code == code


def test_iban_bic_checks():
    assert validate_iban('sk68 0720 0002 8919 8742 6353') == 'SK6807200002891987426353'
    assert validate_bic('tatrskbx') == 'TATRSKBX'
    assert validate_bic('tatrskbxxxx') == 'TATRSKBXXXX'
    for bad in ['SK6807200002891987426354', 'SK0000000000000000000000', 'sdasdd', 'SK68ABCD0002891987426353']:
        with pytest.raises(FirmanderError) as exc:
            validate_iban(bad)
        assert exc.value.code == 'IBAN_INVALID'
    with pytest.raises(FirmanderError) as exc:
        validate_bic('dsada')
    assert exc.value.code == 'BIC_INVALID'


def test_postcode_SK_only():
    assert validate_postal_code('81108', 'SK') == '81108'
    assert validate_postal_code('811 08', 'SK') == '811 08'
    with pytest.raises(FirmanderError):
        validate_postal_code('8X108', 'SK')
    assert validate_postal_code('AB-123', 'DE') == 'AB-123'


def test_interactive_reprompts_immediately_and_sk_localization(runner, sandbox):
    # Country, name, bad+valid ICO, bad+valid DIC, bad+valid VAT ID,
    # street, city, bad+valid post, bad+valid IBAN, bad+valid BIC, VAT payer.
    inputs = '\n'.join([
        'SK', 'Example s.r.o.',
        '123212313', '12345679',
        'dadad', '2020123456',
        '0021331', 'SK2020123456',
        'Hlavná 1', 'Bratislava',
        'abcd', '81108',
        'sdasdd', 'SK6807200002891987426353',
        'dsada', 'TATRSKBX',
        'y',
    ]) + '\n'
    result = runner.invoke(app, ['--lang', 'sk', 'init', '--company', 'test_sro'], input=inputs)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    for expected in [
        'Krajina (ISO kód)', 'Názov firmy', 'IČO', 'DIČ', 'IČ DPH',
        'Je firma platiteľom DPH?', 'Skúste to znova.',
        'ICO_INVALID', 'DIC_INVALID', 'VAT_ID_INVALID',
        'POSTAL_CODE_INVALID', 'IBAN_INVALID', 'BIC_INVALID',
    ]:
        assert expected in result.output, expected
    doc = read_yaml(sandbox / 'xdg-data' / 'firmander' / 'test_sro' / 'company.yaml')
    assert doc['company']['country'] == 'SK'
    assert doc['company']['identifiers']['company_id'] == '12345679'
    assert doc['company']['bank_accounts'][0]['iban'] == 'SK6807200002891987426353'
    assert doc['company']['tax']['vat_payer'] is True


def test_explicit_country_skips_country_prompt(runner, sandbox):
    result = runner.invoke(app, [
        '--lang', 'en', 'init', '--company', 'demo', '--country', 'DE',
    ], input='Example GmbH\n\n\n\nStreet 1\nBerlin\n10115\n\nn\n')
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'Country (ISO code)' not in result.output
    assert 'Company ID' in result.output
    assert 'IČO' not in result.output


def test_noninteractive_bad_data_rejected_before_write(runner, sandbox):
    result = runner.invoke(app, ['init', '--company', 'bad', '--name', 'Bad s.r.o.',
                                 '--country', 'SK', '--ico', '12345678', '--non-interactive'])
    assert result.exit_code != 0
    assert not (sandbox / 'xdg-data' / 'firmander' / 'bad' / 'company.yaml').exists()


def test_model_rejects_bad_identifiers_as_well():
    doc = {
        'schema_version': 1,
        'company': {
            'id': 'demo', 'name': 'Demo', 'country': 'SK',
            'tax': {'vat_payer': True},
            'identifiers': {'company_id': '12345678'},
            'address': {'country': 'SK'},
        },
    }
    with pytest.raises(FirmanderError) as exc:
        check_company(doc)
    assert exc.value.code == 'ICO_INVALID'
