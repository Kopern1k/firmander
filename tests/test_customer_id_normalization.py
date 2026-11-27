"""Customer IDs may be entered naturally, but persistence is always canonical."""

from __future__ import annotations

import json

import pytest

from firmander.cli.main import app
from firmander.core.customers import get_customer, normalize_customer_id
from firmander.core.errors import FirmanderError
from firmander.core.invoices import current_draft, new_draft
from firmander.core.services.customer import create_customer
from firmander.core.storage import read_yaml
from conftest import make_company
from test_invoices import invoice_payload, setup_company


@pytest.mark.parametrize('typed, canonical', [
    ('Airvolute', 'airvolute'),
    ('Airvolute SK', 'airvolute_sk'),
    ('  ACME\t  GmbH  ', 'acme_gmbh'),
    ('B2B-service', 'b2b-service'),
    ('test_sro', 'test_sro'),
])
def test_customer_id_normalization(typed, canonical):
    assert normalize_customer_id(typed) == canonical


@pytest.mark.parametrize('invalid', [
    'A', '', '  ', '9Airvolute', 'a/b', '../file', 'Airvolute.sro',
    'électricité', 'very-long-' + 'a' * 60,
])
def test_customer_id_rejects_bad_entries(invalid):
    with pytest.raises(FirmanderError) as exc:
        normalize_customer_id(invalid)
    assert exc.value.code == 'INVALID_ID'


def test_existing_customer_typed_uppercase_is_found_before_invoice_items(runner, sandbox):
    root = setup_company(runner, sandbox)
    # 'partner' already exists; uppercase should resolve to that file.
    source = '\n'.join([
        'Partner', '2026-11-08', '', '',
        'Programovanie', 'h', '2', '40', '0', 'f',
    ]) + '\n'
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'], input=source)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'Customer ID normalized to: partner' in result.output
    assert 'Customer does not exist' not in result.output
    assert current_draft(root)['customer_id'] == 'partner'


def test_new_customer_with_spaces_saved_canonical_before_invoice_items(runner, sandbox):
    root = make_company(runner, sandbox)
    source = '\n'.join([
        'Airvolute SK', '',    # id, yes create
        'SK', 'Airvolute s.r.o.', '', '', '',
        'Ulica 1', 'Bratislava', '81108', '', '',
        '2026-11-08', '', '',
        'Počítačové služby', 'h', '1', '1000', '0', 'f',
    ]) + '\n'
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'], input=source)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'Customer ID normalized to: airvolute_sk' in result.output
    assert result.output.index('Customer does not exist') < result.output.index('Issue date')
    assert (root / 'customers' / 'airvolute_sk.yaml').exists()
    assert read_yaml(root / 'customers' / 'airvolute_sk.yaml')['id'] == 'airvolute_sk'
    assert current_draft(root)['customer_id'] == 'airvolute_sk'
    assert not (root / 'customers' / 'Airvolute SK.yaml').exists()


def test_invalid_id_reprompted_before_invoice_dates(runner, sandbox):
    root = setup_company(runner, sandbox)
    source = '\n'.join([
        'Partner/Other', 'PARTNER', '2026-11-08', '', '',
        'Coding', 'h', '2', '40', '0', 'f',
    ]) + '\n'
    result = runner.invoke(app, ['--company', 'sro', 'invoice', 'new'], input=source)
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'ERROR [INVALID_ID]' in result.output
    assert result.output.index('ERROR [INVALID_ID]') < result.output.index('Issue date')
    assert current_draft(root)['customer_id'] == 'partner'


def test_customer_import_normalizes_id_and_detects_collision(runner, sandbox, tmp_path):
    root = make_company(runner, sandbox)
    doc = {
        'schema_version': 1,
        'id': 'Airvolute SK',
        'name': 'Airvolute s.r.o.',
        'address': {'country': 'SK'},
        'identifiers': {},
    }
    path = tmp_path / 'customer.json'
    path.write_text(json.dumps(doc), encoding='utf-8')
    result = runner.invoke(app, ['--company', 'sro', 'customer', 'add', '--from', str(path)])
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'airvolute_sk' in result.output
    assert read_yaml(root / 'customers' / 'airvolute_sk.yaml')['id'] == 'airvolute_sk'
    duplicate = runner.invoke(app, ['--company', 'sro', 'customer', 'add', '--from', str(path)])
    assert duplicate.exit_code != 0
    assert getattr(duplicate.exception, 'code', None) == 'ALREADY_EXISTS'
    assert len(list((root / 'customers').glob('*.yaml'))) == 1


def test_create_customer_core_normalizes_external_payload_without_mutating_it(runner, sandbox):
    root = make_company(runner, sandbox)
    doc = {'schema_version': 1, 'id': 'Airvolute SK', 'name': 'Airvolute s.r.o.',
           'address': {'country': 'SK'}, 'identifiers': {}}
    path = create_customer(root, doc)
    assert path.name == 'airvolute_sk.yaml'
    assert doc['id'] == 'Airvolute SK'
    assert get_customer(root, 'AIRVOLUTE   SK')['id'] == 'airvolute_sk'


def test_customer_add_noninteractive_normalizes_id(runner, sandbox):
    root = make_company(runner, sandbox)
    result = runner.invoke(app, ['--company', 'sro', 'customer', 'add', '--non-interactive',
                                 '--id', 'Airvolute SK', '--name', 'Airvolute s.r.o.'])
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert 'Customer ID normalized to: airvolute_sk' in result.output
    shown = runner.invoke(app, ['--company', 'sro', 'customer', 'show', 'AIRVOLUTE SK',
                                '--format', 'json'])
    assert shown.exit_code == 0
    assert json.loads(shown.output)['id'] == 'airvolute_sk'
    assert (root / 'customers' / 'airvolute_sk.yaml').exists()


def test_invoice_import_with_uppercase_and_spaces_resolves_existing_customer(runner, sandbox):
    root = setup_company(runner, sandbox)
    doc = invoice_payload()
    doc['customer_id'] = 'PaRTner'
    draft = new_draft(root, doc)
    assert draft['customer_id'] == 'partner'
