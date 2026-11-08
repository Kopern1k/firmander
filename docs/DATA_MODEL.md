# YAML data model — initial version

All YAML documents have `schema_version: 1`. String identifiers are never interpreted as integers. Stable machine-readable keys are English, regardless of UI translation.

## User registry — `~/.config/firmander/config.yaml`

```yaml
schema_version: 1
default_company: null
companies:
  moja-sro:
    data_dir: /data/business/sro
  zivnost:
    data_dir: /mnt/documents/zivnost
```

This file contains only aliases and paths. The optional default is *not* set by `init`. `company use` changes it explicitly.

## Company data — `<root>/company.yaml`

```yaml
schema_version: 1
company:
  id: moja-sro
  name: Example s.r.o.
  country: SK
  legal_form: sro
  identifiers:
    company_id: '12345678'
    tax_id: '1234567890'
    vat_id: SK1234567890
  tax:
    vat_payer: true
  address:
    street: Hlavná 15
    city: Trnava
    postal_code: '91701'
    country: SK
  bank_accounts:
    - id: primary
      currency: EUR
      iban: SK0000000000000000000000
      bic: EXAMSKBX
  contact:
    phone: '+421903123456'
    email: info@example.sk
  registration:
    register_name: Obchodný register
    authority: Mestský súd Bratislava III
    section: Sro
    entry_number: 92619/B
    representatives: []
invoicing:
  display_contact: true
  display_registration: true
  currency: EUR
  language: sk
  due_days: 14
  numbering:
    format: FV-{YYYY}-{NNNN}
    reset: yearly
```

These are metadata/configuration values, not automatically proof of legal or VAT status. IDs are local alphanumeric slugs (2–64 chars, lowercase ASCII, digits and `_-`). Company `id` cannot be changed by `company edit`; a company can be moved to another path without changing it.

## Customer data — `<root>/customers/<id>.yaml`

```yaml
schema_version: 1
id: yttro
name: Example GmbH
address:
  street: Hauptstraße 10
  city: Berlin
  postal_code: '10115'
  country: DE
identifiers:
  company_id: null
  vat_id: DE123456789
contact:
  phone: '+49301234567'
  email: support@example.de
defaults:
  currency: EUR
  language: de
  due_days: 30
```

Customer IDs are stable human-friendly names. The file basename and `id` must match. Reserved for invoices: on issue the customer/supplier details are copied as a snapshot rather than referenced dynamically.

## Contact details and business registration (v0.1.0a8)

`company.contact` and `customer.contact` are optional mappings with `phone` and
`email`. A phone **must** start with `+` and have 7–15 digits after removing
spaces, parentheses and hyphens; it is stored in E.164-like compact form
(e.g. `+421903123456`). National or local formats such as `0903 123 456` are
rejected. This is an **offline structural check**, not proof that a number is
assigned or valid under each country's full numbering plan. Email checks are
syntactic, without verifying a mailbox or DNS records.

`company.registration` uses one portable schema rather than SK-only keys:

| Country | `register_name` | `authority` | `section` | `entry_number` |
| --- | --- | --- | --- | --- |
| SK | Obchodný register | Mestský súd Bratislava III | Sro | 92619/B |
| CZ | Obchodní rejstřík | Rejstříkový soud | C | 12345 |
| DE | Handelsregister | Amtsgericht Berlin | HRB | 123456 B |
| AT | Firmenbuch | Handelsgericht Wien | (optional) | FN 123456a |

These are illustrative entries, **not verified real companies**. Field labels
vary during interactive setup; registration entries themselves are not yet
checked against public registers. `registration.representatives` can optionally
hold names where national rules require them on business correspondence. Older
files without contact/registration remain valid (schema version stays `1`).

The company-wide `invoicing.display_contact` and
`invoicing.display_registration` flags default to `true`. They declare the
intended *future* PDF presentation; the invoice/PDF renderer and immutable
issued-invoice snapshots are **not implemented yet**. Supplier contact and
registration details will be frozen into the issued document snapshot when
that module is built. Customer contacts are not displayed by default.

## Lifecycle — `<root>/lifecycle.yaml`

```yaml
schema_version: 1
operational:
  status: paused
suspensions:
  - from: '2026-09-01'
    until: '2027-09-01'
    note: Example pause
    resumed_on: null
reminders:
  before_resume_days: [90, 30, 7]
  tasks: []
```

The status is internal application metadata. There is no automatic legal-status change or background reminder. A future jurisdiction-aware compliance module will provide a checked reminder checklist.

## Future invoice documents

A **proposal, not an implementation contract**:

- One active draft per company/numbering series in MVP; queue items have human-readable filenames and **no final invoice number**.
- Draft shows the next provisional number; it may be reused if draft is canceled before issue.
- On issue: validate, lock, allocate final number, freeze all party/price/tax data, produce validated XML, commit immutable bundle.
- Final filenames contain `invoice_number + issue_date` and can be identified even if folders are lost:

```text
documents/issued/FV-2027-0003_2027-02-15/
  FV-2027-0003_2027-02-15.yaml
  FV-2027-0003_2027-02-15.xml
  FV-2027-0003_2027-02-15.sha256
```

No PDF persistence is required. Preview will generate disposable PDF from the same normalized model (issued PDF from final XML).

All issuing rules and legal validation will be implemented and regression-tested *before* any real invoice may be created.

## VAT flag, BIC/SWIFT and duplicate company protection (v0.1.0a2)

Company setup supports `--vat-payer` / `--no-vat-payer` and `--bic` alongside `--iban`.
In interactive mode, VAT-payer status is explicitly confirmed. `tax.vat_payer`
represents the user's declaration, not an online registry verification.

A BIC (ISO 9362) must contain 8 or 11 uppercase alphanumeric characters with six
leading letters. The program checks format only, not whether the BIC is assigned
or matches the bank account. BIC is optional, and is recorded under the bank account.

Reinitialization detects collisions by alias, directory and same-country legal
identity. `company remove ID` archives the **entire** data root as `<root>.del`
and removes the active registry alias; it does not delete documents. The global
registry contains an optional `archived_companies` alias → absolute `.del` path
mapping. This allows restoration by alias even when the original root was
customized. Older registries without `archived_companies` are still readable.

When `init` sees a matching archived root, it offers to restore the exact old
contents (attach), create a new company, or cancel. Creating new leaves `.del`
untouched. Removing the new company again replaces `.del` **only with separate
confirmation** (or `company remove ID --yes --replace-archive`), permanently
deleting the previous archive. Neither a mismatching company ID nor a live
existing target path may be silently overwritten. `company attach` works for
unregistered live roots; archived `.del` roots use `company restore`.

## External input formats (v0.1.0a3)

`firmander init --company <alias> --from <path>` and
`firmander --company <alias> customer add --from <path>` accept JSON, YAML or
`--from -` for stdin. The file extension determines the parser; stdin can use
`--input-format yaml|json`. The schemas are **identical**, and the canonical
local files are always YAML. Top-level objects/mappings are required.

Company input requires `schema_version: 1` and a `company` mapping; if
`company.id` is absent the `--company` alias is inserted. If both are supplied
they must match. Customer input requires `schema_version: 1`, `name` and
`address.country`; the `id` can be generated from a name or provided via `--id`.
Conflict between `--id` and the file is an error.

The Pydantic v2 models require strict types for identifiers and VAT booleans
and reject unsupported fields. `true` is valid, `"true"` is not. Identifiers
with leading zeroes **must** be quoted in YAML and strings in JSON. Financial,
legal, ISO, IBAN and foreign-registration validation is not complete yet.

The YAML/JSON input parser rejects duplicate mapping keys, invalid non-finite
JSON values, and arbitrary Python objects embedded in YAML. This is a
structural check, not a blanket guarantee that an untrusted file is safe.

Existing v0.1.0a2 YAML files remain readable; Pydantic validation can expose
previously tolerated extra/incorrect fields, so adjust such fields manually
if necessary. No automatic migration is performed.
