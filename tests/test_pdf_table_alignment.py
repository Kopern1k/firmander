"""PDF header columns should line up with the values they describe.

Uses the actual rendered page geometry when PyMuPDF is available. Without
PyMuPDF this optional visual-regression test is skipped; PDF generation itself
is still tested independently through pypdf and ReportLab.
"""
from __future__ import annotations

from test_pdf_vat_status import _record
from firmander.core.invoice_pdf import render_invoice_pdf

import pytest

fitz = pytest.importorskip('fitz')


def _right_edge(page, term: str, *, y_min: float = 0, y_max: float = 10000) -> float:
    matches = [r for r in page.search_for(term) if y_min < r.y0 < y_max]
    assert len(matches) == 1, f'Expected one {term!r} in Y={y_min}..{y_max}, got {matches}'
    return matches[0].x1


@pytest.mark.parametrize('vat_payer,rate', [(True, '23'), (False, '0')])
def test_item_numeric_headers_align_with_values(vat_payer, rate):
    page = fitz.open(stream=render_invoice_pdf(_record(vat_payer=vat_payer, vat_rate=rate)), filetype='pdf')[0]
    # Extract the row position from the quantity value, without assuming a
    # fixed page offset (supplier details can vary in length).
    first_value = page.search_for('2 h')
    assert first_value
    y = first_value[0].y0
    for heading, value in [('Množstvo', '2 h'), ('Cena / j.', '100,00 EUR'),
                           ('Cena celkom' if not vat_payer else 'Bez DPH', '200,00 EUR')]:
        h_x = _right_edge(page, heading, y_max=y)
        v_x = _right_edge(page, value, y_min=y - 0.4, y_max=y + 1.0)
        assert abs(h_x - v_x) < 1.5, (heading, h_x, value, v_x)
    if vat_payer:
        # The VAT column in the item table must match its right-aligned data.
        headings = [r for r in page.search_for('DPH') if r.y0 < y and 390 < r.x1 < 450]
        assert headings
        values = [r for r in page.search_for('23 %') if abs(r.y0 - y) < 1]
        assert values
        assert abs(headings[-1].x1 - values[0].x1) < 1.5


def test_vat_recap_numeric_headers_align_with_values():
    page = fitz.open(stream=render_invoice_pdf(_record(vat_payer=True, vat_rate='23')), filetype='pdf')[0]
    header = page.search_for('Základ dane')
    assert len(header) == 1
    y = header[0].y0
    # Right edges are identical for the numeric header and the first data row.
    for heading, value in [('Základ dane', '200,00 EUR'),
                           ('Výška DPH', '46,00 EUR'),
                           ('Vrátane DPH', '246,00 EUR')]:
        header_right = _right_edge(page, heading, y_min=y - 1, y_max=y + 1)
        values = [r for r in page.search_for(value) if r.y0 > y and r.y0 < y + 60]
        assert values, (heading, value)
        assert abs(header_right - values[0].x1) < 1.5, (heading, header_right, values[0])
