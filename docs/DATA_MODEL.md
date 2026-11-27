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
`invoicing.display_registration` flags default to `true`. They declare the intended *future* PDF presentation.
The invoice module now freezes issuer/customer metadata into a YAML issued
record, but the PDF/UBL renderer is **not yet implemented**. Customer contact
display in a future PDF is still undecided.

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

## Invoice numbering and first migration (v0.1.0a11)

The existing `invoicing.numbering` fields `format` and `reset` remain supported.
Add optional year overrides:

```yaml
invoicing:
  currency: EUR
  language: sk
  due_days: 14
  numbering:
    format: "FV-{YYYY}-{NNNN}"
    reset: yearly  # or never (continuous across years)
    years:
      "2026":
        format: "2026/{NNNN}"
        first_number: 43
      "2027":
        format: "FV-{YYYY}-{NNNN}"
        first_number: 1
```

`first_number` is the **first number Firmander itself should issue**, not the
last historical number. Strings `"2026"` etc. must be quoted in YAML. A
persistent per-company high-water counter is stored in
`numbering/issued.yaml`. On every allocation Firmander also scans previously
issued YAML files, allowing recovery if the process stopped before the counter
update. Editing an issued year's mask, reset policy or starting number is
blocked. Number collisions with invoices outside Firmander cannot be discovered
without migration metadata, so the user must configure the correct start.

### Invoice input — `invoice new --from example.yaml`

```yaml
schema_version: 1
customer_id: odberatel
issue_date: '2026-11-08'
supply_date: '2026-11-08'
due_date: '2026-11-22'
currency: EUR
items:
  - description: Vývoj firmvéru
    quantity: '10'
    unit: h
    unit_price: '75.00'
    vat_rate: '23'
note: 'Ďakujeme.'
```

Use quoted base-10 money/quantity values, never binary floats. The customer
must exist as `customers/odberatel.yaml`; issuer and customer must currently be
in SK. The company must be active, and its `vat_payer` setting must agree
with the line VAT values. `invoice new` creates a single provisional draft in
`drafts/<safe-number>.draft.yaml`. `invoice check` validates and calculates its
totals without issuing a final document. `invoice issue` confirms a locally
finalized record at:

```
documents/issued/<safe-number>_<issue-date>/
    <safe-number>_<issue-date>.yaml
    <safe-number>_<issue-date>.sha256
    <safe-number>_<issue-date>.input.yaml
    <safe-number>_<issue-date>.input.sha256
```

The display number (for example `2026/0043`) is preserved inside YAML; the
filesystem name uses `2026_0043` because `/` cannot occur in a filename.
The `.input.yaml` sidecar is the **user-editable input from the last saved
invoice draft immediately before issue**. It contains the customer ID, dates,
EUR currency, invoice lines (including entered quantity, unit price and VAT),
and optional note. It excludes invoice number/status, issued snapshots and
calculated totals, and is directly valid for `invoice new --from` after the
user changes dates/prices/quantities as needed. It has its own SHA-256 file and
must remain immutable alongside the issued document. This is a convenient
reusable source, **not** a separate invoice or an official UBL document.
Formulas typed at the price prompt are not stored: only their validated numeric
result is present in both the draft and archived input.

Old invoices issued before this feature remain valid without `.input.yaml`;
`invoice source NUMBER` reconstructs editable values from their issued YAML and
explicitly indicates that the original source was not archived.

The issued YAML includes `issuer_snapshot`, `customer_snapshot`, totals,
`delivery: not_sent`, and `artifact_status: local_yaml_only`. The SHA256
checksum detects accidental modification but is not a signature or backup.
A crash between writing the issued document and removing the draft is handled
by an idempotent recovery path. This early phase does **not** produce a
legally compliant electronic invoice, PDF or tax-declaration evidence.

## Reusable service catalog (v0.1.0a14)

Each company owns optional files in `<root>/services/<id>.yaml`:

```yaml
schema_version: 1
id: firmware-development
description: Vývoj firmvéru
unit: h
unit_price: '75.00'
vat_rate: '23'
```

Sort mode is configured per company in `company.yaml`:

```yaml
services:
  sort: created  # or name
```

`created` (the default) means insertion order, recorded in each service YAML
as `created_seq` together with a UTC `created_at` timestamp. `name` sorts by
service description (Unicode casefold; not locale-specific collation).
Service YAML files are the catalog's source of truth; deletion and edits don't
need a secondary index update. Manual additions without metadata are assigned
creation-order metadata the next time the catalog is accessed. First access to
an old a28 catalog migrates any `.firmander/service-order.yaml` index into the
service files and removes the obsolete index. With no legacy index, initial
order is estimated from filesystem modification time; this is **not** a
reliable historical creation timestamp. Back up company data before migration.

Example service YAML after adding a new service:

```yaml
schema_version: 1
id: sw_services
description: Software development
unit: h
unit_price: '40'
vat_rate: '23'
created_at: '2026-11-27T18:40:00.000000Z'
created_seq: 1
```


The catalog uses a strict Pydantic model and the same decimal restrictions as
invoice lines. The currency is currently EUR, matching the initial invoice
engine. A service is an **input template**, not a reference on the invoice:
selection copies its data into an `InvoiceLine` and the resulting invoice
retains its own editable `description`, `quantity`, `unit`, `unit_price`,
`vat_rate`. This intentionally prevents later catalog changes affecting
historical invoices. VAT rate is supplied by the user/template and is **not**
legally checked for the service's tax classification.

## Local diagnostics and numbering configuration (v0.1.0a16)

`firmander info` prints the global XDG config path, default/selected company,
its company YAML path, its data directory, and counts of **local issued YAML
records** by issue year. The counts do not include prior invoices created in
other software or invoices not imported into Firmander.

`firmander invoice numbering` previews the next number using the current year;
`invoice numbering --year 2026` previews a specific year. The shorthand
`invoice numbering 2026` works with the installed CLI entrypoint.
`invoice numbering set --year YEAR --number-format FORMAT --first-number N`
updates only the chosen year's settings within `company.yaml`, with file
locking and conflict checks. `invoice numbering edit` opens `company.yaml`
in `$EDITOR` using validated, conflict-checked writes. The separate
`numbering/issued.yaml` is generated state, **not** an input configuration.

## Draft renumbering transaction (v0.1.0a18)

A generated `drafts/<human-number>.draft.yaml` has a provisional number; a
finalized issued invoice number is immutable. Numbering configuration is
stored in `company.yaml` and issued high-water marks in `numbering/issued.yaml`.
Only a user-confirmed interactive `numbering setup` / `numbering edit` can
reassign a provisional draft number when changing the series. Both the
filename and the `invoice_number`, `sequence` and `number_format` fields must
change together. A private `.firmander/numbering-change.yaml` journal contains
pre/post images and is replayed under the company lock if interrupted.
The journal is **not** an invoice record and should not be edited manually.

First-invoice onboarding recognizes year-specific configuration as an explicit
user choice. An interactive fresh invoice asks about numbering before line
items; external machine-readable `--from` inputs keep deterministic behavior.


## Company unit catalog (v0.1.0a22)

`<root>/units.yaml` is optional and stores additional unit codes:

```yaml
schema_version: 1
units:
  bal: bal
  mesiac: mesiac
```

The interactive unit selector combines common units, entries from this file,
and units used in existing service templates. CLI unit codes must start with a
letter and may contain ASCII letters, digits, `.`, `_`, `-` (1–20 characters).
This is only a company-local UI catalog, not an authoritative UNECE or UBL
code list. The invoice model continues to store each line's unit as a string.
Formula input to the interactive price prompt is calculated before validation;
`unit_price` in YAML remains a numeric decimal string, maximum four decimal
places. There is no executable expression in the stored document.
