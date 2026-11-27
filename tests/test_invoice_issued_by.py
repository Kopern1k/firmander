"""A person who prepared the invoice is archived as a human-readable field.

Peppol does not require a signature or the creator's name, so this field is
independent of legal identities and electronic endpoint IDs.
"""
from pathlib import Path

import pytest
from pydantic import ValidationError
from pypdf import PdfReader

from firmander.core.company import company_doc
from firmander.core.invoice_models import InvoiceInput
from firmander.core.invoices import new_draft, current_draft, issue_draft, preview_draft_pdf, issued_invoice_input
from firmander.core.storage import read_yaml, write_yaml
from test_invoices import setup_company, invoice_payload


def text_from(path: Path) -> str:
    return '\n'.join(page.extract_text() or '' for page in PdfReader(str(path)).pages)


def test_issued_by_uses_company_default_and_archives_it(runner, sandbox):
    root = setup_company(runner, sandbox, vat_payer=True)
    company = company_doc(root)
    company['invoicing']['issued_by'] = 'Ing. Test User'
    write_yaml(root / 'company.yaml', company)
    payload = invoice_payload(vat_rate='23')
    new_draft(root, payload)
    assert current_draft(root)['issued_by'] == 'Ing. Test User'

    preview = preview_draft_pdf(root, root / 'drafts' / 'preview.pdf')
    assert 'Vystavil: Ing. Test User' in text_from(Path(preview))

    issued = issue_draft(root)
    assert 'Vystavil: Ing. Test User' in text_from(Path(issued['issued_pdf']))
    stored = read_yaml(Path(issued['issued_yaml']))
    assert stored['issued_by'] == 'Ing. Test User'
    source, archived = issued_invoice_input(root, issued['invoice_number'])
    assert archived is True
    assert source['issued_by'] == 'Ing. Test User'


def test_issued_by_override_is_snapshot_even_when_default_changes(runner, sandbox):
    root = setup_company(runner, sandbox)
    company = company_doc(root)
    company['invoicing']['issued_by'] = 'Default Person'
    write_yaml(root / 'company.yaml', company)
    payload = invoice_payload()
    payload['issued_by'] = 'Other Person'
    new_draft(root, payload)
    assert current_draft(root)['issued_by'] == 'Other Person'
    issued = issue_draft(root)
    company = company_doc(root)
    company['invoicing']['issued_by'] = 'Third Person'
    write_yaml(root / 'company.yaml', company)
    assert 'Vystavil: Other Person' in text_from(Path(issued['issued_pdf']))
    assert 'Vystavil: Third Person' not in text_from(Path(issued['issued_pdf']))


def test_no_issued_by_is_valid_and_not_printed(runner, sandbox):
    root = setup_company(runner, sandbox)
    new_draft(root, invoice_payload())
    preview = preview_draft_pdf(root, root / 'drafts' / 'preview.pdf')
    assert 'Vystavil:' not in text_from(Path(preview))


def test_explicit_null_disables_company_default(runner, sandbox):
    root = setup_company(runner, sandbox)
    company = company_doc(root)
    company['invoicing']['issued_by'] = 'Default Person'
    write_yaml(root / 'company.yaml', company)
    new_draft(root, {**invoice_payload(), 'issued_by': None})
    assert current_draft(root)['issued_by'] is None


@pytest.mark.parametrize('bad_name', ['Name\nNext', 'Name\tNext', 'x' * 121])
def test_issued_by_rejects_invalid_text(bad_name):
    with pytest.raises(ValidationError):
        InvoiceInput.model_validate({**invoice_payload(), 'issued_by': bad_name})
