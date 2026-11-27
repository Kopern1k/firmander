"""Local A4 invoice visualisation from immutable snapshots or a draft.

This is *not* EN 16931 / Peppol validation. The PDF is never the canonical
financial record; amounts come from the shared Decimal calculation engine.
"""
from __future__ import annotations

from decimal import Decimal
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from .errors import FirmanderError
from .invoice_locale import country_name, invoice_date
from .payment import invoice_variable_symbol


def _fonts() -> tuple[str, str]:
    """Load a matching Unicode regular/bold font pair for Slovak text."""
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
    except ImportError as exc:
        raise FirmanderError('PDF_DEPENDENCY_MISSING', 'Install PDF dependency: pip install -e ".[pdf]"', 5) from exc

    regular, bold = 'FirmanderSans', 'FirmanderSansBold'
    candidates = (
        ('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
         '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'),
        ('/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf',
         '/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf'),
        ('/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf',
         '/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf'),
        ('/usr/local/share/fonts/DejaVuSans.ttf',
         '/usr/local/share/fonts/DejaVuSans-Bold.ttf'),
    )
    for regular_path, bold_path in candidates:
        if Path(regular_path).is_file() and Path(bold_path).is_file():
            registered = pdfmetrics.getRegisteredFontNames()
            if regular not in registered:
                pdfmetrics.registerFont(TTFont(regular, regular_path))
            if bold not in registered:
                pdfmetrics.registerFont(TTFont(bold, bold_path))
            return regular, bold
    raise FirmanderError('PDF_FONT_MISSING', 'Unicode TTF font pair (DejaVu/Noto/Liberation) not found', 5)


def _money(value: object) -> str:
    """Format validated decimal amounts in a readable Slovak invoice style."""
    return format(Decimal(str(value)), ',.2f').replace(',', ' ').replace('.', ',')


def render_invoice_pdf(record: dict, *, draft: bool = False,
                       display_contact: bool = True, display_registration: bool = True) -> bytes:
    """Generate preview/issued PDF in memory from the very same amounts."""
    try:
        from reportlab.lib import colors
        from reportlab.lib.enums import TA_RIGHT
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer,
                                        Table, TableStyle, KeepTogether)
    except ImportError as exc:
        raise FirmanderError('PDF_DEPENDENCY_MISSING', 'Install PDF dependency: pip install -e ".[pdf]"', 5) from exc

    font, bold_font = _fonts()
    navy = colors.HexColor('#1B3F50')
    rule = colors.HexColor('#B4C7D0')
    pale = colors.HexColor('#E9F2F6')
    currency = record.get('currency') or record['amounts'].get('currency', 'EUR')
    amounts = record['amounts']
    issuer = record.get('issuer_snapshot') or {}
    issuer_country = issuer.get('country') or (issuer.get('address') or {}).get('country', 'SK')
    # Whether the issuer is registered for VAT is not inferred from a 0 % line:
    # a taxable zero-rate/exempt supply and a non-VAT-registered issuer are
    # different situations. Use the explicit immutable issuer snapshot.
    vat_payer = (issuer.get('tax') or {}).get('vat_payer')
    non_vat_payer = vat_payer is False
    if non_vat_payer:
        if Decimal(str(amounts['vat_total'])) != 0 or any(
            Decimal(str(item['vat_rate'])) != 0 for item in amounts['items']
        ):
            raise FirmanderError(
                'VAT_STATUS_CONFLICT',
                'Issuer is not a VAT payer, but invoice contains a nonzero VAT rate or amount',
                3,
            )

    def clean(value: object) -> str:
        return escape(str(value if value is not None else ''))

    styles = getSampleStyleSheet()
    base = ParagraphStyle('BodyF', parent=styles['Normal'], fontName=font, fontSize=9, leading=13)
    small = ParagraphStyle('SmallF', parent=base, fontSize=8, leading=11)
    title = ParagraphStyle('TitleF', parent=base, fontSize=19, leading=24)
    numeric = ParagraphStyle('NumericF', parent=small, alignment=TA_RIGHT)
    table_heading = ParagraphStyle('TableHeadingF', parent=small, fontName=bold_font,
                                   textColor=navy)
    table_heading_numeric = ParagraphStyle('TableHeadingNumericF', parent=table_heading,
                                           alignment=TA_RIGHT)
    vat_heading = ParagraphStyle('VatHeadingF', parent=base, fontName=bold_font,
                                 textColor=navy, fontSize=10, leading=14)
    vat_total = ParagraphStyle('VatTotalF', parent=numeric, fontName=bold_font,
                               textColor=navy)
    # Match the VAT recap heading; keep emphasis in the number's border instead
    # of oversized text or a frame spanning the entire payment line.
    pay_label = ParagraphStyle('PayLabelF', parent=vat_heading, alignment=TA_RIGHT)
    pay_amount = ParagraphStyle('PayAmountF', parent=base, fontName=bold_font,
                                alignment=TA_RIGHT, fontSize=11, leading=15, textColor=navy)

    def p(value: object, style=base):
        return Paragraph(clean(value), style)

    def party_lines(party: dict, *, is_issuer: bool) -> list[str]:
        addr = party.get('address') or {}
        ids = party.get('identifiers') or {}
        lines = [str(party.get('name', ''))]
        lines.extend(str(v) for v in (addr.get('street'), f"{addr.get('postal_code', '')} {addr.get('city', '')}".strip(), country_name(addr.get('country')) if addr.get('country') else None) if v)
        for label, key in (('IČO', 'company_id'), ('DIČ', 'tax_id'), ('IČ DPH', 'vat_id')):
            if ids.get(key):
                lines.append(f"{label}: {ids[key]}")
        if is_issuer:
            if display_contact:
                contact = party.get('contact') or {}
                if contact.get('email'):
                    lines.append(f"E-mail: {contact['email']}")
                if contact.get('phone'):
                    lines.append(f"Tel.: {contact['phone']}")
            if display_registration:
                reg = party.get('registration') or {}
                detail = ', '.join(str(reg[k]) for k in ('register_name', 'authority', 'section', 'entry_number') if reg.get(k))
                if detail:
                    lines.append(detail)
        return lines

    output = BytesIO()
    doc = SimpleDocTemplate(output, pagesize=A4, rightMargin=18*mm, leftMargin=18*mm,
                            topMargin=19*mm, bottomMargin=18*mm,
                            title=f"Faktúra {record['invoice_number']}")
    flow = [p('FAKTÚRA — NÁHĽAD' if draft else 'FAKTÚRA', title), Spacer(1, 5*mm),
            p(f"Číslo faktúry: {record['invoice_number']}"), Spacer(1, 5*mm)]
    customer = record.get('customer_snapshot') or {}

    def cell(lines):
        return [p(line, small) for line in lines]

    parties = Table([[cell(['DODÁVATEĽ'] + party_lines(issuer, is_issuer=True)),
                      cell(['ODBERATEĽ'] + party_lines(customer, is_issuer=False))]],
                    colWidths=[85*mm, 85*mm], hAlign='LEFT')
    parties.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'),
                                 ('LEFTPADDING', (0, 0), (-1, -1), 0),
                                 ('RIGHTPADDING', (0, 0), (-1, -1), 5)]))
    flow += [parties, Spacer(1, 7*mm)]
    dates = [('Dátum vystavenia', invoice_date(record['issue_date'], issuer_country)),
             ('Dátum dodania', invoice_date(record['supply_date'], issuer_country)),
             ('Dátum splatnosti', invoice_date(record['due_date'], issuer_country))]
    flow += [p(f'{label}: {value}') for label, value in dates]
    payment_method = record.get('payment_method', 'bank_transfer')
    payment_labels = {'bank_transfer': 'Bankový prevod', 'cash': 'Hotovosť'}
    flow.append(p(f"Forma úhrady: {payment_labels.get(payment_method, payment_method)}"))
    if payment_method == 'bank_transfer':
        if issuer_country == 'SK':
            symbol = invoice_variable_symbol(record['invoice_number'], record.get('variable_symbol'))
            if symbol is not None:
                flow.append(p(f"Variabilný symbol: {symbol}"))
            else:
                # A non-numeric or >10-digit invoice identifier is still a
                # usable free-text reference, but is not a valid Slovak VS.
                flow.append(p(f"Referencia platby: {record['invoice_number']}"))
        else:
            flow.append(p(f"Referencia platby: {record['invoice_number']}"))
    for account in issuer.get('bank_accounts', []) if payment_method == 'bank_transfer' else []:
        if account.get('iban'):
            flow.append(p(f"IBAN: {account['iban']}   BIC: {account.get('bic') or '—'}"))
            break
    flow.append(Spacer(1, 8*mm))

    # Two deliberately different layouts, not just the same VAT table at 0 %.
    # Non-VAT-registered companies/sole traders must not suggest that their
    # invoices contain zero-rated VAT. A VAT payer can, however, genuinely
    # have a 0 % line, so the classification comes from the company snapshot.
    if non_vat_payer:
        headers = ('Položka', 'Množstvo', 'Cena / j.', 'Cena celkom')
        item_widths = [76*mm, 29*mm, 31*mm, 34*mm]
    else:
        headers = ('Položka', 'Množstvo', 'Cena / j.', 'DPH', 'Bez DPH')
        item_widths = [62*mm, 25*mm, 31*mm, 17*mm, 35*mm]
    # Text columns are left-aligned; numeric headings must use exactly the
    # same right edge as their corresponding numeric values.
    rows = [[p(text, table_heading if index == 0 else table_heading_numeric)
             for index, text in enumerate(headers)]]
    for item in amounts['items']:
        row = [p(item['description'], small),
               p(f"{item['quantity']} {item['unit']}", numeric),
               p(f"{_money(item['unit_price'])} {currency}", numeric)]
        if not non_vat_payer:
            row.append(p(f"{item['vat_rate']} %", numeric))
        row.append(p(f"{_money(item['net'])} {currency}", numeric))
        rows.append(row)
    items_table = Table(rows, colWidths=item_widths, repeatRows=1, hAlign='LEFT')
    items_table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('BACKGROUND', (0, 0), (-1, 0), pale),
        ('LINEBELOW', (0, 0), (-1, 0), .7, navy),
        ('LINEBELOW', (0, 1), (-1, -1), .25, rule),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
        ('LEFTPADDING', (0, 0), (-1, -1), 6),
        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
    ]))
    flow += [items_table, Spacer(1, 9*mm)]

    if non_vat_payer:
        # A single clear statement is more accurate than an artificial 0 %
        # VAT breakdown. The total payable box below remains identical.
        flow.append(p('Dodávateľ nie je platiteľom DPH.', vat_heading))
        flow.append(Spacer(1, 7*mm))
    else:
        # Use the tax groups calculated by the shared Decimal engine; the
        # fourth column is for presentation only (net + tax per rate).
        vat_rows = [[p(text, table_heading if index == 0 else table_heading_numeric)
                     for index, text in enumerate(
                         ('Sadzba DPH', 'Základ dane', 'Výška DPH', 'Vrátane DPH'))]]
        for vat in amounts['tax_breakdown']:
            gross = Decimal(vat['net']) + Decimal(vat['vat'])
            vat_rows.append([p(f"{vat['vat_rate']} %", small),
                             p(f"{_money(vat['net'])} {currency}", numeric),
                             p(f"{_money(vat['vat'])} {currency}", numeric),
                             p(f"{_money(gross)} {currency}", numeric)])
        vat_rows.append([p('Spolu', table_heading),
                         p(f"{_money(amounts['net_total'])} {currency}", vat_total),
                         p(f"{_money(amounts['vat_total'])} {currency}", vat_total),
                         p(f"{_money(amounts['total'])} {currency}", vat_total)])
        # The old fixed 133 mm recap left too much blank space between
        # headings and amounts. Keep a compact 106 mm footprint for normal
        # invoices (roughly half the original unused horizontal space) while
        # expanding individual columns if unusually large totals need it.
        # Right alignment keeps the totals flush with the item table.
        from reportlab.pdfbase import pdfmetrics

        vat_columns = [
            ['Sadzba DPH', *(f"{vat['vat_rate']} %" for vat in amounts['tax_breakdown']), 'Spolu'],
            ['Základ dane', *(f"{_money(vat['net'])} {currency}" for vat in amounts['tax_breakdown']),
             f"{_money(amounts['net_total'])} {currency}"],
            ['Výška DPH', *(f"{_money(vat['vat'])} {currency}" for vat in amounts['tax_breakdown']),
             f"{_money(amounts['vat_total'])} {currency}"],
            ['Vrátane DPH', *(f"{_money(Decimal(vat['net']) + Decimal(vat['vat']))} {currency}"
                             for vat in amounts['tax_breakdown']),
             f"{_money(amounts['total'])} {currency}"],
        ]
        # Four points of padding at each side leaves room for the text but
        # avoids excessive gaps between columns.
        vat_padding = 4
        min_vat_widths = [24*mm, 28*mm, 25*mm, 29*mm]
        vat_widths = [
            max(minimum, max(pdfmetrics.stringWidth(text, bold_font if row == 0 or row == len(col) - 1
                                                    else font, 8)
                             for row, text in enumerate(col)) + 2*vat_padding + 2)
            for minimum, col in zip(min_vat_widths, vat_columns)
        ]
        vat_table = Table(vat_rows, colWidths=vat_widths,
                          hAlign='RIGHT', repeatRows=1)
        vat_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('BACKGROUND', (0, 0), (-1, 0), pale),
            ('LINEBELOW', (0, 0), (-1, 0), .7, navy),
            ('LINEBELOW', (0, 1), (-1, -2), .25, rule),
            ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#F0F5F7')),
            ('LINEABOVE', (0, -1), (-1, -1), .7, navy),
            ('BOX', (0, 0), (-1, -1), .45, rule),
            ('LEFTPADDING', (0, 0), (-1, -1), vat_padding),
            ('RIGHTPADDING', (0, 0), (-1, -1), vat_padding),
            ('TOPPADDING', (0, 0), (-1, -1), 7),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 7),
        ]))
        flow.append(KeepTogether([p('Rekapitulácia DPH', vat_heading),
                                  Spacer(1, 3*mm), vat_table]))
        flow.append(Spacer(1, 7*mm))

    # Align the payment box visually with the VAT recap: a single, subtle
    # border, barely taller than a VAT row (~25 pt). Keep the label in title
    # case and outside the box; only the amount is outlined.
    pay_box = Table([[p('Celkom k úhrade', pay_label),
                      p(f"{_money(amounts['total'])} {currency}", pay_amount)]],
                    colWidths=[118*mm, 52*mm], hAlign='RIGHT', rowHeights=[10.5*mm])
    pay_box.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BACKGROUND', (1, 0), (1, 0), colors.HexColor('#F0F5F7')),
        ('BOX', (1, 0), (1, 0), .45, rule),
        ('RIGHTPADDING', (0, 0), (0, 0), 5*mm),
        ('LEFTPADDING', (1, 0), (1, 0), 4*mm),
        ('RIGHTPADDING', (1, 0), (1, 0), 4*mm),
    ]))
    flow.append(pay_box)
    if record.get('note'):
        flow += [Spacer(1, 5*mm), p(record['note'])]
    if record.get('issued_by'):
        # A human attribution, not a signature nor a substitute for the
        # Seller/Buyer identifiers used by the Peppol XML exporter.
        flow += [Spacer(1, 8*mm), p(f"Vystavil: {record['issued_by']}", small)]

    def footer(canvas, _doc):
        canvas.saveState()
        canvas.setFont(font, 7)
        footer_text = ('NÁHĽAD — NEVYSTAVENÁ FAKTÚRA' if draft
                       else 'Lokálne vytvorený PDF doklad — bez overenia UBL/Peppol')
        canvas.drawString(18*mm, 10*mm, footer_text)
        canvas.restoreState()

    doc.build(flow, onFirstPage=footer, onLaterPages=footer)
    return output.getvalue()
