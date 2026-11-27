"""PDF payment emphasis and safe default MIME viewer integration."""
from __future__ import annotations

from pathlib import Path

import pytest

from firmander.cli import main as cli
from firmander.cli.main import app
from firmander.core.invoice_pdf import render_invoice_pdf
from firmander.core.invoices import new_draft
from test_invoices import invoice_payload, setup_company
from test_pdf_vat_status import _record

fitz = pytest.importorskip('fitz')


@pytest.mark.parametrize('vat_payer,rate', [(True, '23'), (False, '0')])
def test_only_payable_amount_is_boxed_and_font_is_not_oversized(vat_payer, rate):
    doc = fitz.open(stream=render_invoice_pdf(_record(vat_payer=vat_payer, vat_rate=rate)), filetype='pdf')
    page = doc[0]
    label = page.search_for('Celkom k úhrade')
    assert len(label) == 1
    price_candidates = page.search_for('246,00 EUR' if vat_payer else '200,00 EUR')
    price = max(price_candidates, key=lambda rect: rect.y0)
    assert abs(label[0].y0 - price.y0) < 3

    # A closed rectangle filled behind the amount (not the label) and no
    # full-width boxed bar around both. These are PDF coordinates, not pixels.
    containing = [d['rect'] for d in page.get_drawings()
                  if d['type'] in ('f', 'fs') and d['items']
                  and d['items'][0][0] == 're'
                  and d['rect'].contains(price.tl) and d['rect'].contains(price.br)]
    assert containing
    assert all(box.x0 > label[0].x1 for box in containing)
    # The amount border uses the same lightweight stroke as the VAT recap.
    amount_box = containing[0]
    # ReportLab emits BOX as four separate straight line segments, not as
    # a rectangle stroke, so compare the line edges to the filled box.
    border_paths = [d for d in page.get_drawings()
                    if d['type'] in ('s', 'fs')
                    and d.get('width') is not None
                    and abs(d['width'] - .45) < .05
                    and (abs(d['rect'].y0 - amount_box.y0) < .5
                         or abs(d['rect'].y0 - amount_box.y1) < .5)
                    and abs(d['rect'].x0 - amount_box.x0) < .5
                    and abs(d['rect'].x1 - amount_box.x1) < .5]
    assert len(border_paths) >= 2
    assert 27 < containing[0].height < 33  # just taller than a VAT row

    spans = [span for block in page.get_text('dict')['blocks'] if block['type'] == 0
             for line in block['lines'] for span in line['spans']]
    label_font = next(span['size'] for span in spans if span['text'] == 'Celkom k úhrade')
    price_font = next(span['size'] for span in spans if span['text'].strip() in ('246,00 EUR', '200,00 EUR')
                      and span['bbox'][1] > label[0].y0 - 1)
    assert label_font == 10
    assert all(span['text'] != 'CELKOM K ÚHRADE' for span in spans)
    assert 9 <= price_font <= 12


def test_explicit_open_uses_system_mime_handler_without_shell(runner, sandbox, monkeypatch):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    calls = []

    def fake_popen(args, **kwargs):
        calls.append((args, kwargs))
        return object()

    monkeypatch.setattr(cli.subprocess, 'Popen', fake_popen)
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'preview', '--open'])
    assert result.exit_code == 0, result.output
    path = root / 'drafts' / 'preview.pdf'
    assert path.is_file()
    assert len(calls) == 1
    assert calls[0][0] == ['xdg-open', str(path.resolve())]
    assert calls[0][1]['start_new_session'] is True
    assert calls[0][1]['stdin'] == cli.subprocess.DEVNULL
    assert calls[0][1]['stdout'] == cli.subprocess.DEVNULL
    assert calls[0][1]['stderr'] == cli.subprocess.DEVNULL


def test_no_open_never_launches_desktop_app(runner, sandbox, monkeypatch):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    monkeypatch.setattr(cli, '_should_open_pdf_viewer', lambda setting: bool(setting))
    monkeypatch.setattr(cli.subprocess, 'Popen', lambda *_args, **_kwargs: pytest.fail('Viewer launched'))
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'preview', '--no-open'])
    assert result.exit_code == 0, result.output
    assert (root / 'drafts' / 'preview.pdf').exists()


def test_unavailable_viewer_does_not_discard_generated_pdf(runner, sandbox, monkeypatch):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())

    def missing(_args, **_kwargs):
        raise FileNotFoundError('xdg-open is missing')

    monkeypatch.setattr(cli.subprocess, 'Popen', missing)
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'preview', '--open'])
    assert result.exit_code == 0, result.output
    assert 'PDF_VIEWER_UNAVAILABLE' in result.output
    assert (root / 'drafts' / 'preview.pdf').is_file()


def test_auto_open_is_off_in_noninteractive_sessions(monkeypatch):
    class NoTTY:
        def isatty(self):
            return False

    monkeypatch.setenv('DISPLAY', ':1')
    monkeypatch.setattr(cli.sys, 'stdin', NoTTY())
    monkeypatch.setattr(cli.sys, 'stdout', NoTTY())
    assert cli._should_open_pdf_viewer(None) is False
    assert cli._should_open_pdf_viewer(True) is True
    assert cli._should_open_pdf_viewer(False) is False


def test_auto_open_is_on_for_graphical_interactive_linux(monkeypatch):
    class TTY:
        def isatty(self):
            return True

    monkeypatch.setenv('WAYLAND_DISPLAY', 'wayland-0')
    monkeypatch.delenv('DISPLAY', raising=False)
    monkeypatch.setattr(cli.sys, 'stdin', TTY())
    monkeypatch.setattr(cli.sys, 'stdout', TTY())
    assert cli._should_open_pdf_viewer(None) is True
