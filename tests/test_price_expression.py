"""Only a deliberately small arithmetic language is supported for invoice prices."""

import pytest

from firmander.core.price_expression import price_from_input
from firmander.core.invoice_models import InvoiceLine


@pytest.mark.parametrize(('raw', 'expected'), [
    ('40', '40'),
    ('40.20', '40.20'),
    ('3000*1.006', '3018'),
    ('=3000*1.006', '3018'),
    ('=3000*0.5%', '15'),
    ('=3000*(1+0.5%)', '3015'),
    ('=round(100/3,2)', '33.33'),
    ('=round(2.005,2)', '2.01'),
    ('=round(2.004,2)', '2'),
    ('=round(2.5,0)', '3'),
    ('=3*(10-2)/4', '6'),
    ('=0', '0'),
    ('=2/3', '0.6667'),
    ('=0.12345', '0.1235'),
])
def test_formula_examples(raw, expected):
    result = price_from_input(raw)
    assert result.value == expected
    assert InvoiceLine.model_validate({
        'description': 'Služba', 'quantity': '1', 'unit': 'h',
        'unit_price': result.value, 'vat_rate': '0',
    }).unit_price == expected


def test_formula_feedback_rounding_flags():
    assert price_from_input('3000*1.006').formula
    assert not price_from_input('3000*1.006').rounded
    assert price_from_input('=2/3').rounded
    assert not price_from_input('40.20').formula


@pytest.mark.parametrize('formula', [
    '=__import__("os").system("touch /tmp/pwned")',
    '=os.system(1)',
    '=open(1)',
    '=1**100000',
    '=1//2',
    '=2/0',
    '=1/(-0)',
    '=round(1,6)',
    '=round(1,-1)',
    '=round(2, 1+1)',
    '=1e5',
    '=nan',
    '=Infinity',
    '=100-200',
    '=-1',
    '=1000000000',
    '=100*',
    '=1%2',
    '=(2+3)%',
    '=(1+2,3)',
    '=' + '9'*170,
    '=2[0]',
    '=True',
    '=2;3',
    '=2^3',
])
def test_unsafe_or_unsupported_expressions_fail(formula):
    with pytest.raises(ValueError):
        price_from_input(formula)


def test_imported_invoice_schema_still_rejects_formulas():
    with pytest.raises(ValueError):
        InvoiceLine.model_validate({
            'description': 'Služba', 'quantity': '1', 'unit': 'h',
            'unit_price': '=3000*1.006', 'vat_rate': '0',
        })
