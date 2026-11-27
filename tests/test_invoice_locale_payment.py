"""Country-aware PDF presentation and Slovak bank transfer identifiers."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pytest
from pydantic import ValidationError
from pypdf import PdfReader

from firmander.core.invoice_locale import invoice_date, country_name
from firmander.core.invoice_models import InvoiceInput
from firmander.core.payment import invoice_variable_symbol
from firmander.core.invoice_pdf import render_invoice_pdf
from firmander.core.invoices import issue_draft, new_draft, preview_draft_pdf
from firmander.core.storage import read_yaml, write_yaml
from test_invoices import setup_company, invoice_payload


def pdf_text(data: bytes) -> str:
    return '\n'.join(page.extract_text() or '' for page in PdfReader(BytesIO(data)).pages)


def test_date_format_and_country_are_view_only():
    assert invoice_date('2026-11-27', 'SK') == '27.11.2026'
    assert invoice_date('2026-11-27', 'DE') == '27.11.2026'
    assert invoice_date('2026-11-27', 'US') == '11/27/2026'
    assert invoice_date('2026-11-27', 'FR') == '27/11/2026'
    assert invoice_date('2026-11-27', 'XX') == '2026-11-27'
    assert country_name('SK') == 'Slovenská republika'
    assert country_name('DE') == 'Nemecko'
    assert country_name('XX') == 'XX'
    with pytest.raises(ValueError):
        invoice_date('27.11.2026', 'SK')


@pytest.mark.parametrize('invoice_number,expected', [
    ('202609', '202609'), ('FA-202609', '202609'),
    ('2026/0043', '20260043'), ('FA-2026-0001', '20260001'),
    ('FA-2026-00000001', '202600000001'),
])
def test_variable_symbol_derivation(invoice_number: str, expected: str):
    assert invoice_variable_symbol(invoice_number) == (expected if len(expected) <= 10 else None)


def test_unusable_invoice_number_is_not_truncated():
    assert invoice_variable_symbol('INV-ABC') is None
    assert invoice_variable_symbol('INV-2026-123456789') is None
    assert invoice_variable_symbol('FA-2026/0043', '0000000088') == '0000000088'
    with pytest.raises(ValueError):
        invoice_variable_symbol('FA-2026/0043', '12345678901')


def test_invoice_payment_fields_are_validated():
    payload = invoice_payload()
    payload['variable_symbol'] = '00001234'
    payload['payment_method'] = 'bank_transfer'
    parsed = InvoiceInput.model_validate(payload)
    assert parsed.variable_symbol == '00001234'
    assert parsed.payment_method == 'bank_transfer'
    for invalid in ('0A1', '12345678901', 123, '12 34'):
        payload['variable_symbol'] = invalid
        with pytest.raises(ValidationError):
            InvoiceInput.model_validate(payload)
    payload['variable_symbol'] = None
    payload['payment_method'] = 'wire_transfer'
    with pytest.raises(ValidationError):
        InvoiceInput.model_validate(payload)


def test_invoice_pdf_dates_countries_and_variable_symbol(runner, sandbox):
    root = setup_company(runner, sandbox, vat_payer=True)
    new_draft(root, invoice_payload(vat_rate='23', unit_price='40'))
    preview = root / 'drafts' / 'preview.pdf'
    preview_draft_pdf(root, preview)
    text = pdf_text(preview.read_bytes())
    assert '27.11.2026' not in text  # this fixture's issue_date is 08 Nov
    assert '08.11.2026' in text
    assert '20.12.2026' in text
    assert text.count('Slovenská republika') >= 2
    assert 'Forma úhrady: Bankový prevod' in text
    assert 'Variabilný symbol: 20260001' in text
    assert 'Referencia platby:' not in text
    issued = issue_draft(root)
    final = read_yaml(Path(issued['issued_yaml']))
    assert final['issue_date'] == '2026-11-08'   # ISO remains on disk
    assert final['variable_symbol'] is None    # derived from immutable invoice no
    assert final['payment_method'] == 'bank_transfer'
    assert '08.11.2026' in pdf_text(Path(issued['issued_pdf']).read_bytes())


def test_custom_variable_symbol_and_cash(runner, sandbox):
    root = setup_company(runner, sandbox)
    info = invoice_payload()
    info['variable_symbol'] = '00001234'
    new_draft(root, info)
    text = pdf_text(render_invoice_pdf({**read_yaml(next((root/'drafts').glob('*.draft.yaml'))),
        'issuer_snapshot': read_yaml(root/'company.yaml')['company'],
        'customer_snapshot': {'name': 'Company s.r.o.', 'address': {'country': 'SK'}},
        'amounts': {'items':[{'description':'Service','quantity':'1','unit':'h',
                              'unit_price':'40','vat_rate':'0','net':'40.00'}],
                    'tax_breakdown':[{'vat_rate':'0','net':'40.00','vat':'0.00'}],
                    'vat_total':'0.00','net_total':'40.00','total':'40.00',
                    'currency':'EUR'}}))
    assert 'Variabilný symbol: 00001234' in text
    info['payment_method'] = 'cash'
    info['variable_symbol'] = None
    from firmander.core.invoices import update_draft
    update_draft(root, info)
    preview_draft_pdf(root, root/'drafts'/'cash-preview.pdf')
    text = pdf_text((root/'drafts'/'cash-preview.pdf').read_bytes())
    assert 'Forma úhrady: Hotovosť' in text
    assert 'Variabilný symbol:' not in text
    assert 'IBAN:' not in text


def test_invalid_vs_nonconversion_to_numeric_when_too_long():
    assert invoice_variable_symbol('FA-2026-123456789') is None
