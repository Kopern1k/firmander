"""PDF presentation must follow issuer's VAT registration, not infer it from rates."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PdfReader

from firmander.core.errors import FirmanderError
from firmander.core.invoice_models import InvoiceInput, calculate
from firmander.core.invoice_pdf import render_invoice_pdf
from firmander.core.invoices import issue_draft, new_draft, preview_draft_pdf
from test_invoices import invoice_payload, setup_company


def _record(*, vat_payer: bool, vat_rate: str) -> dict:
    data = invoice_payload(vat_rate=vat_rate, quantity='2', unit_price='100')
    invoice = InvoiceInput.model_validate(data)
    return {
        **data,
        'invoice_number': 'FV-2026-0001',
        'issuer_snapshot': {
            'name': 'Company s.r.o.' if vat_payer else 'Testový živnostník',
            'tax': {'vat_payer': vat_payer},
            'identifiers': {'company_id': '12345678'},
            'address': {'street': 'Príkladná 1', 'postal_code': '81108', 'city': 'Bratislava', 'country': 'SK'},
        },
        'customer_snapshot': {
            'name': 'Customer s.r.o.',
            'address': {'street': 'Ulica 4', 'postal_code': '91701', 'city': 'Trnava', 'country': 'SK'},
            'identifiers': {},
        },
        'amounts': calculate(invoice),
    }


def _text(pdf: bytes) -> str:
    return '\n'.join(page.extract_text() or '' for page in PdfReader(BytesIO(pdf)).pages)


def test_vat_payer_pdf_includes_breakdown_and_gross_payment():
    text = _text(render_invoice_pdf(_record(vat_payer=True, vat_rate='23'), draft=True))
    assert 'Rekapitulácia DPH' in text
    for heading in ('Sadzba DPH', 'Základ dane', 'Výška DPH', 'Vrátane DPH'):
        assert heading in text
    assert 'Celkom k úhrade' in text
    assert '246,00 EUR' in text
    assert 'Dodávateľ nie je platiteľom DPH' not in text


def test_non_vat_payer_pdf_has_no_fake_zero_rate_tax_breakdown():
    text = _text(render_invoice_pdf(_record(vat_payer=False, vat_rate='0'), draft=True))
    assert 'Dodávateľ nie je platiteľom DPH' in text
    assert 'Cena celkom' in text
    assert 'Celkom k úhrade' in text
    assert '200,00 EUR' in text
    assert 'Rekapitulácia DPH' not in text
    assert 'Sadzba DPH' not in text
    assert 'Základ dane' not in text
    assert 'Výška DPH' not in text
    assert '0 %' not in text
    assert 'Bez DPH' not in text


def test_vat_payer_zero_rate_is_not_mislabelled_as_non_payer():
    text = _text(render_invoice_pdf(_record(vat_payer=True, vat_rate='0')))
    assert 'Rekapitulácia DPH' in text
    assert '0 %' in text
    assert 'Dodávateľ nie je platiteľom DPH' not in text


def test_pdf_rejects_inconsistent_non_vat_payer_data():
    with pytest.raises(FirmanderError, match='nonzero VAT rate') as caught:
        render_invoice_pdf(_record(vat_payer=False, vat_rate='23'))
    assert caught.value.code == 'VAT_STATUS_CONFLICT'


@pytest.mark.parametrize('vat_payer,vat_rate,expected,not_expected', [
    (False, '0', 'Dodávateľ nie je platiteľom DPH', 'Rekapitulácia DPH'),
    (True, '23', 'Rekapitulácia DPH', 'Dodávateľ nie je platiteľom DPH'),
])
def test_real_preview_and_issued_use_same_vat_layout(
        runner, sandbox, vat_payer, vat_rate, expected, not_expected):
    root = setup_company(runner, sandbox, vat_payer=vat_payer)
    new_draft(root, invoice_payload(vat_rate=vat_rate, quantity='2', unit_price='100'))
    target = root / 'drafts' / 'preview.pdf'
    preview_draft_pdf(root, target)
    assert expected in _text(target.read_bytes())
    assert not_expected not in _text(target.read_bytes())
    result = issue_draft(root)
    issued = Path(result['issued_pdf'])
    assert expected in _text(issued.read_bytes())
    assert not_expected not in _text(issued.read_bytes())
    assert 'Celkom k úhrade' in _text(issued.read_bytes())
