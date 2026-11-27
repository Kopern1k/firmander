"""Service order is stored in individual YAML files, not a fragile index."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from firmander.cli.main import app
from firmander.core.errors import FirmanderError
from firmander.core.services_catalog import add_service, list_services
from firmander.core.storage import read_yaml, write_yaml
from conftest import make_company
from test_invoices import setup_company


def sample(service_id: str) -> dict:
    return {
        'schema_version': 1,
        'id': service_id,
        'description': 'Company service ' + service_id,
        'unit': 'h',
        'unit_price': '40',
        'vat_rate': '23',
    }


def ids(root: Path, sort: str | None = None) -> list[str]:
    return [service['id'] for service in list_services(root, sort=sort)]


def test_new_service_is_appended_and_metadata_self_contained(runner, sandbox):
    root = make_company(runner, sandbox)
    add_service(root, sample('sw_services'))
    add_service(root, sample('design_services'))
    assert ids(root) == ['sw_services', 'design_services']
    assert not (root / '.firmander' / 'service-order.yaml').exists()
    records = [read_yaml(root / 'services' / (sid + '.yaml')) for sid in ids(root)]
    assert [record['created_seq'] for record in records] == [1, 2]
    assert all(record['created_at'].endswith('Z') for record in records)

    result = runner.invoke(app, ['service', 'list', '--format', 'json'])
    assert result.exit_code == 0, result.output
    assert [item['id'] for item in json.loads(result.output)] == ['sw_services', 'design_services']


def test_legacy_catalog_is_migrated_on_first_list_and_edit_stays_stable(runner, sandbox):
    root = make_company(runner, sandbox)
    earlier = root / 'services' / 'sw_services.yaml'
    later = root / 'services' / 'design_services.yaml'
    write_yaml(earlier, sample('sw_services'))
    write_yaml(later, sample('design_services'))
    os.utime(earlier, ns=(1_700_000_000_000_000_000,) * 2)
    os.utime(later, ns=(1_700_000_001_000_000_000,) * 2)
    assert ids(root) == ['sw_services', 'design_services']
    assert read_yaml(earlier)['created_seq'] == 1
    assert read_yaml(later)['created_seq'] == 2
    add_service(root, sample('a_new_service'))
    assert ids(root) == ['sw_services', 'design_services', 'a_new_service']

    edited = read_yaml(earlier)
    edited['unit_price'] = '55'
    write_yaml(earlier, edited)
    assert ids(root) == ['sw_services', 'design_services', 'a_new_service']


def test_a28_index_is_used_once_then_removed(runner, sandbox):
    root = make_company(runner, sandbox)
    write_yaml(root / 'services' / 'sw_services.yaml', sample('sw_services'))
    write_yaml(root / 'services' / 'design_services.yaml', sample('design_services'))
    index = root / '.firmander' / 'service-order.yaml'
    write_yaml(index, {'schema_version': 1, 'service_ids': ['sw_services', 'design_services', 'deleted']})
    assert ids(root) == ['sw_services', 'design_services']
    assert not index.exists()
    assert read_yaml(root / 'services' / 'design_services.yaml')['created_seq'] == 2
    # Deleted services do not remain referenced after migration.
    (root / 'services' / 'sw_services.yaml').unlink()
    assert ids(root) == ['design_services']


def test_manual_added_service_follows_existing_and_works_after_deletion(runner, sandbox):
    root = make_company(runner, sandbox)
    add_service(root, sample('sw_services'))
    add_service(root, sample('design_services'))
    write_yaml(root / 'services' / 'aaa_manual.yaml', sample('aaa_manual'))
    assert ids(root) == ['sw_services', 'design_services', 'aaa_manual']
    add_service(root, sample('another'))
    assert ids(root) == ['sw_services', 'design_services', 'aaa_manual', 'another']
    (root / 'services' / 'design_services.yaml').unlink()
    assert ids(root) == ['sw_services', 'aaa_manual', 'another']


def test_duplicate_add_keeps_catalog_unchanged(runner, sandbox):
    root = make_company(runner, sandbox)
    add_service(root, sample('sw_services'))
    with pytest.raises(FirmanderError) as exc:
        add_service(root, sample('sw_services'))
    assert exc.value.code == 'ALREADY_EXISTS'
    assert ids(root) == ['sw_services']


def test_sort_preference_is_persistent_and_also_controls_invoice_picker(runner, sandbox):
    root = setup_company(runner, sandbox, vat_payer=True)
    add_service(root, sample('sw_services'))
    add_service(root, sample('design_services'))
    assert ids(root) == ['sw_services', 'design_services']

    result = runner.invoke(app, ['service', 'sort'], input='2\n')
    assert result.exit_code == 0, f'{result.output}\n{result.exception}'
    assert read_yaml(root / 'company.yaml')['services']['sort'] == 'name'
    assert ids(root) == ['design_services', 'sw_services']
    assert ids(root, sort='created') == ['sw_services', 'design_services']
    out = runner.invoke(app, ['service', 'list', '--format', 'json'])
    assert [item['id'] for item in json.loads(out.output)] == ['design_services', 'sw_services']

    data = '\n'.join([
        'partner', '2026-11-08', '', '',
        '?', '2',  # browse sorted catalog, choose second item
        '', '1', '', '', 'f',
    ]) + '\n'
    invoice = runner.invoke(app, ['invoice', 'new'], input=data)
    assert invoice.exit_code == 0, f'{invoice.output}\n{invoice.exception}'
    assert invoice.output.index('1. design_services') < invoice.output.index('2. sw_services')
    from firmander.core.invoices import current_draft
    assert current_draft(root)['items'][0]['description'] == 'Company service sw_services'


def test_service_sort_supports_explicit_and_ephemeral_selection(runner, sandbox):
    root = make_company(runner, sandbox)
    add_service(root, sample('sw_services'))
    add_service(root, sample('design_services'))
    result = runner.invoke(app, ['service', 'sort', '--by', 'name'])
    assert result.exit_code == 0
    assert ids(root) == ['design_services', 'sw_services']
    result = runner.invoke(app, ['service', 'list', '--sort', 'created', '--format', 'json'])
    assert result.exit_code == 0
    assert [item['id'] for item in json.loads(result.output)] == ['sw_services', 'design_services']
    assert read_yaml(root / 'company.yaml')['services']['sort'] == 'name'
    invalid = runner.invoke(app, ['service', 'sort', '--by', 'banana'])
    assert invalid.exit_code != 0
    assert read_yaml(root / 'company.yaml')['services']['sort'] == 'name'


def test_manual_edits_keep_name_sort_dynamic_without_changing_created_order(runner, sandbox):
    root = make_company(runner, sandbox)
    add_service(root, sample('sw_services'))
    add_service(root, sample('design_services'))
    record = read_yaml(root / 'services' / 'sw_services.yaml')
    record['description'] = 'Aardvark service'
    write_yaml(root / 'services' / 'sw_services.yaml', record)
    assert ids(root) == ['sw_services', 'design_services']
    assert ids(root, sort='name') == ['sw_services', 'design_services']
    record['description'] = 'Zebra service'
    write_yaml(root / 'services' / 'sw_services.yaml', record)
    assert ids(root, sort='name') == ['design_services', 'sw_services']


def test_copying_a_service_file_does_not_duplicate_its_catalog_position(runner, sandbox):
    root = make_company(runner, sandbox)
    add_service(root, sample('sw_services'))
    add_service(root, sample('design_services'))
    copy = read_yaml(root / 'services' / 'sw_services.yaml')
    copy['id'] = 'copied_service'
    write_yaml(root / 'services' / 'copied_service.yaml', copy)
    assert ids(root) == ['sw_services', 'design_services', 'copied_service']
    assert read_yaml(root / 'services' / 'copied_service.yaml')['created_seq'] == 3
    assert not (root / '.firmander' / 'service-order.yaml').exists()
