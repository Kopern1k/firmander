"""Keep the VAT recap compact without sacrificing alignment or larger amounts."""
from __future__ import annotations

from reportlab.lib.units import mm
import pytest

from firmander.core.invoice_models import InvoiceInput, calculate
from firmander.core.invoice_pdf import render_invoice_pdf
from test_invoices import invoice_payload
from test_pdf_vat_status import _record

fitz = pytest.importorskip('fitz')


def _vat_header_rect(page):
    text = page.search_for('Sadzba DPH')
    assert len(text) == 1
    heading = text[0]
    rectangles = [draw['rect'] for draw in page.get_drawings()
                  if draw.get('fill') is not None
                  and draw['rect'].contains(heading.tl)
                  and draw['rect'].contains(heading.br)
                  and draw['rect'].width > 100]
    assert len(rectangles) == 1
    return rectangles[0]


def test_standard_invoice_has_compact_right_aligned_vat_recap():
    document = fitz.open(stream=render_invoice_pdf(_record(vat_payer=True, vat_rate='23')), filetype='pdf')
    page = document[0]
    vat_rectangle = _vat_header_rect(page)
    # 133 mm in a35: reduce the empty space by roughly half, retaining the
    # full text and aligned rightmost edge (now 106 mm for ordinary sums).
    assert abs(vat_rectangle.width - 106 * mm) < 1
    item_heading = page.search_for('Bez DPH')[0]
    assert abs(vat_rectangle.x1 - (item_heading.x1 + 6)) < 1.5
    assert page.search_for('Celkom k úhrade')
    assert not page.search_for('CELKOM K ÚHRADE')
    for label in ('Sadzba DPH', 'Základ dane', 'Výška DPH', 'Vrátane DPH'):
        assert page.search_for(label)


def test_large_totals_expand_vat_columns_instead_of_wrapping():
    data = invoice_payload(vat_rate='23', quantity='2', unit_price='123456789')
    record = _record(vat_payer=True, vat_rate='23')
    record.update(data)
    record['amounts'] = calculate(InvoiceInput.model_validate(data))
    document = fitz.open(stream=render_invoice_pdf(record), filetype='pdf')
    page = document[0]
    vat_rectangle = _vat_header_rect(page)
    assert 106*mm < vat_rectangle.width < 170*mm
    assert len(document) == 1
    total = page.search_for('303 703 700,94 EUR')
    assert total  # Big monetary figures must remain searchable as a single line.


def test_non_vat_invoice_keeps_no_recap():
    document = fitz.open(stream=render_invoice_pdf(_record(vat_payer=False, vat_rate='0')), filetype='pdf')
    page = document[0]
    assert not page.search_for('Sadzba DPH')
    assert not page.search_for('Rekapitulácia DPH')
    assert page.search_for('Celkom k úhrade')
